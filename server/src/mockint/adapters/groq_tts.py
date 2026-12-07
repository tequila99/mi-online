"""Orpheus HTTP synthesis, bounded text chunks and normalized PCM/WAV audio."""

import io
import logging
import re
import struct
import time
import wave
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass

import httpx2

from mockint.domain.session import InterviewerVoice

logger = logging.getLogger(__name__)


def speech_chunks(text: str, limit: int = 200) -> list[str]:
    """Preserve every character; prefer sentence/word boundaries without extra requests."""
    if limit < 1:
        raise ValueError("limit must be positive")
    remaining = text.strip()
    chunks = []
    while len(remaining) > limit:
        window = remaining[:limit]
        boundaries = list(re.finditer(r"[.!?]\s+", window))
        cut = boundaries[-1].end() if boundaries else window.rfind(" ") + 1
        if cut < limit // 3:
            cut = window.rfind(" ") + 1 or limit
        chunks.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        chunks.append(remaining)
    return chunks


FIRST_PIECE_CHARS = 16  # short enough to start speaking after the first sentence
NEXT_PIECE_CHARS = 40  # longer pieces later: fewer seams between separately synthesized parts
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*\s+")


def take_pieces(buffer: str, *, first: bool) -> tuple[list[str], str]:
    """Complete sentences of ``buffer`` grouped into pieces to synthesize, and the rest.

    Nothing is lost or reordered: ``"".join(pieces) + rest == buffer``. A piece closes at a
    sentence end once it is long enough, so the first one is spoken as early as possible.
    """
    pieces: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(buffer):
        minimum = FIRST_PIECE_CHARS if first and not pieces else NEXT_PIECE_CHARS
        if len(buffer[start : match.end()].strip()) >= minimum:
            pieces.append(buffer[start : match.end()])
            start = match.end()
    return pieces, buffer[start:]


@dataclass(frozen=True)
class SpeechAudio:
    pcm: bytes
    sample_rate: int
    channels: int
    request_id: str

    @property
    def duration_s(self) -> float:
        return len(self.pcm) / (self.sample_rate * self.channels * 2)

    def wav(self) -> bytes:
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setnchannels(self.channels)
            target.setsampwidth(2)
            target.setframerate(self.sample_rate)
            target.writeframes(self.pcm)
        return output.getvalue()


def decode_wav(data: bytes, request_id: str = "") -> SpeechAudio:
    """Streaming RIFF headers may use 0xffffffff sizes; trust actual PCM bytes only."""
    with wave.open(io.BytesIO(data)) as source:
        if source.getsampwidth() != 2 or source.getcomptype() != "NONE":
            raise ValueError("Orpheus must return uncompressed 16-bit PCM WAV")
        rate, channels = source.getframerate(), source.getnchannels()
        pcm = source.readframes(source.getnframes())
    if rate <= 0 or channels not in (1, 2) or not pcm or len(pcm) % (2 * channels):
        raise ValueError("Invalid Orpheus audio format or empty PCM")
    return SpeechAudio(pcm, rate, channels, request_id)


class WavStream:
    """Incremental reader of a streamed 16-bit PCM WAV: feed bytes, get whole PCM frames.

    A streaming response declares its length as 0xFFFFFFFF, so only the ``data`` chunk marker
    matters: everything after it is audio until the connection ends.
    """

    def __init__(self) -> None:
        self._head = bytearray()
        self._carry = b""
        self._in_data = False
        self.sample_rate = 0
        self.channels = 0

    def feed(self, data: bytes) -> bytes:
        if self._in_data:
            return self._whole_frames(data)
        self._head += data
        head = self._head
        if len(head) < 12:
            return b""
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError("Orpheus must return a RIFF/WAVE stream")
        pos = 12
        while len(head) >= pos + 8:
            chunk_id = bytes(head[pos : pos + 4])
            (size,) = struct.unpack("<I", head[pos + 4 : pos + 8])
            body = pos + 8
            if chunk_id == b"data":
                if not self.sample_rate:
                    raise ValueError("The WAV data chunk came before its format")
                self._in_data = True
                rest = bytes(head[body:])
                self._head.clear()
                return self._whole_frames(rest)
            if len(head) < body + size:
                return b""
            if chunk_id == b"fmt ":
                tag, channels, rate, _, _, bits = struct.unpack("<HHIIHH", head[body : body + 16])
                if tag != 1 or bits != 16 or channels not in (1, 2) or rate <= 0:
                    raise ValueError("Orpheus must return uncompressed 16-bit PCM WAV")
                self.sample_rate, self.channels = rate, channels
            pos = body + size + (size & 1)
        return b""

    def _whole_frames(self, data: bytes) -> bytes:
        data = self._carry + data
        whole = len(data) - len(data) % (2 * self.channels)
        self._carry = data[whole:]
        return data[:whole]


@dataclass(frozen=True)
class SpeechChunkStats:
    chars: int
    audio_ms: float
    first_audio_ms: float | None
    total_ms: float


class GroqSpeech:
    def __init__(self, client: httpx2.AsyncClient, *, model: str, voice: str) -> None:
        self.client, self.model, self.voice = client, model, voice

    async def stream_chunk(
        self,
        text: str,
        *,
        sample_rate: int = 24000,
        channels: int = 1,
        on_stats: Callable[[SpeechChunkStats], None] | None = None,
    ) -> AsyncGenerator[bytes]:
        """PCM of one chunk as it is synthesized: the first bytes arrive in ~0.3 s."""
        if not text or len(text) > 200:
            raise ValueError("Orpheus text chunk must contain 1..200 characters")
        started = time.perf_counter()
        first_ms: float | None = None
        total = 0
        wav = WavStream()
        try:
            async with self.client.stream(
                "POST",
                "audio/speech",
                json={
                    "model": self.model,
                    "voice": self.voice,
                    "input": text,
                    "response_format": "wav",
                },
                timeout=30,
            ) as response:
                response.raise_for_status()
                async for part in response.aiter_bytes():
                    pcm = wav.feed(part)
                    if not pcm:
                        continue
                    if (wav.sample_rate, wav.channels) != (sample_rate, channels):
                        raise ValueError("Unexpected Orpheus audio format")
                    if first_ms is None:
                        first_ms = (time.perf_counter() - started) * 1000
                    total += len(pcm)
                    yield pcm
            if not total:
                raise ValueError("Invalid Orpheus audio format or empty PCM")
            logger.info(
                "groq_tts model=%s chars=%d first_audio_ms=%.0f total_ms=%.0f audio_s=%.3f "
                "estimated_usd=%.6f",
                self.model,
                len(text),
                first_ms or 0,
                (time.perf_counter() - started) * 1000,
                total / (sample_rate * channels * 2),
                len(text) * 22 / 1_000_000,
            )
        finally:
            if on_stats is not None:
                on_stats(
                    SpeechChunkStats(
                        chars=len(text),
                        audio_ms=total / (sample_rate * channels * 2) * 1000,
                        first_audio_ms=first_ms,
                        total_ms=(time.perf_counter() - started) * 1000,
                    )
                )

    async def chunk(self, text: str) -> SpeechAudio:
        if not text or len(text) > 200:
            raise ValueError("Orpheus text chunk must contain 1..200 characters")
        started = time.perf_counter()
        response = await self.client.post(
            "audio/speech",
            json={
                "model": self.model,
                "voice": self.voice,
                "input": text,
                "response_format": "wav",
            },
            timeout=30,
        )
        response.raise_for_status()
        audio = decode_wav(response.content, response.headers.get("x-request-id", ""))
        logger.info(
            "groq_tts model=%s chars=%d latency_ms=%.0f audio_s=%.3f "
            "estimated_usd=%.6f remaining_requests=%s",
            self.model,
            len(text),
            (time.perf_counter() - started) * 1000,
            audio.duration_s,
            len(text) * 22 / 1_000_000,
            response.headers.get("x-ratelimit-remaining-requests", "unknown"),
        )
        return audio

    async def wav(self, text: str) -> bytes:
        chunks = speech_chunks(text)
        audio = [await self.chunk(chunk) for chunk in chunks]
        if not audio:
            raise ValueError("Cannot synthesize empty text")
        first = audio[0]
        if any(
            (part.sample_rate, part.channels) != (first.sample_rate, first.channels)
            for part in audio
        ):
            raise ValueError("Audio format changed between Orpheus chunks")
        return SpeechAudio(
            b"".join(part.pcm for part in audio),
            first.sample_rate,
            first.channels,
            first.request_id,
        ).wav()


class GroqWordingSynthesizer:
    """Playable WAV of a suggested wording in the interviewer's voice (report page)."""

    def __init__(
        self, client: httpx2.AsyncClient, *, model: str, default_voice: InterviewerVoice
    ) -> None:
        self._client, self._model, self._default = client, model, default_voice

    async def synthesize(self, text: str, voice: InterviewerVoice | None) -> bytes:
        speech = GroqSpeech(self._client, model=self._model, voice=(voice or self._default).value)
        return await speech.wav(text)
