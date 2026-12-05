"""LiveKit Orpheus adapter: speak a reply sentence by sentence, streaming real PCM."""

import asyncio
import logging
import wave
from collections.abc import Callable
from contextlib import aclosing
from typing import Any

import httpx2
from livekit.agents import APIConnectionError, APIError, APIStatusError, llm, tts, utils
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS, APIConnectOptions

# The task-local handle also identifies preemptive speech, unlike session.current_speech.
# Pinned SDK integration: covered by tests, as is the generation helper in interviewer_agent.
from livekit.agents.voice.agent_activity import _SpeechHandleContextVar
from livekit.agents.voice.speech_handle import SpeechHandle

from mockint.adapters.groq_tts import GroqSpeech, SpeechChunkStats, speech_chunks, take_pieces
from mockint.domain.events import TTSReplyPayload

logger = logging.getLogger(__name__)

_END_OF_REPLY = object()
_STOP = object()


class GroqTTS(tts.TTS[Any]):
    def __init__(self, client: httpx2.AsyncClient, *, model: str, voice: str) -> None:
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True), sample_rate=24000, num_channels=1
        )
        self.speech = GroqSpeech(client, model=model, voice=voice)
        self.on_reply_stats: Callable[[TTSReplyPayload], None] | None = None

    @property
    def model(self) -> str:
        return self.speech.model

    @property
    def provider(self) -> str:
        return "groq"

    def synthesize(
        self, text: str, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> tts.ChunkedStream:
        return self._synthesize_with_stream(text, conn_options=conn_options)

    def stream(
        self, *, conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS
    ) -> "OrpheusStream":
        return OrpheusStream(self, conn_options=conn_options)

    async def warm_up(self) -> None:
        """Open the connection before the first utterance (a model listing: no synthesis cost)."""
        try:
            (await self.speech.client.get("models", timeout=5)).raise_for_status()
        except httpx2.HTTPError:
            logger.warning("Groq TTS warm-up failed; the first utterance opens the connection")

    async def aclose(self) -> None:
        await self.speech.client.aclose()


class OrpheusStream(tts.SynthesizeStream):
    def __init__(self, parent: GroqTTS, *, conn_options: APIConnectOptions) -> None:
        super().__init__(tts=parent, conn_options=conn_options)
        self.parent = parent
        self._stats: list[SpeechChunkStats] = []
        self._speech_handle = _SpeechHandleContextVar.get(None)

    async def _run(self, output_emitter: tts.AudioEmitter) -> None:
        """Speak sentence by sentence while the LLM is still writing the reply.

        A reply is cut into pieces as its text arrives; each piece is synthesized and streamed
        as soon as the previous one has been received, so the first sentence is heard long
        before the reply is complete. Synthesis is ~5x faster than speech, so the next piece
        is ready before the previous one has finished playing.
        """
        pieces: asyncio.Queue[str | object] = asyncio.Queue()

        async def split() -> None:
            pending, first = "", True
            async for item in self._input_ch:
                if isinstance(item, str):
                    pending += item
                    ready, pending = take_pieces(pending, first=first)
                    for piece in ready:
                        first = False
                        pieces.put_nowait(piece)
                    continue
                if pending.strip():
                    pieces.put_nowait(pending)
                pending, first = "", True
                pieces.put_nowait(_END_OF_REPLY)
            if pending.strip():
                pieces.put_nowait(pending)
            pieces.put_nowait(_STOP)

        async def speak() -> None:
            initialized = started = False
            segment_id = ""
            while (piece := await pieces.get()) is not _STOP:
                if piece is _END_OF_REPLY:
                    if started:
                        output_emitter.end_segment()
                        started = False
                    continue
                assert isinstance(piece, str)
                if not started:
                    segment_id = utils.shortuuid()
                try:
                    for chunk in speech_chunks(piece):
                        async with aclosing(
                            self.parent.speech.stream_chunk(chunk, on_stats=self._stats.append)
                        ) as audio:
                            async for pcm in audio:
                                if not initialized:
                                    output_emitter.initialize(
                                        request_id=segment_id,
                                        sample_rate=24000,
                                        num_channels=1,
                                        mime_type="audio/pcm",
                                        stream=True,
                                    )
                                    initialized = True
                                if not started:
                                    output_emitter.start_segment(segment_id=segment_id)
                                    started = True
                                output_emitter.push(pcm)
                except httpx2.HTTPStatusError as exc:
                    # Never turn exhausted quota into a hidden voice queue/retry loop.
                    raise APIStatusError(
                        "Groq TTS request failed",
                        status_code=exc.response.status_code,
                        retryable=not initialized and exc.response.status_code >= 500,
                    ) from exc
                except httpx2.HTTPError as exc:
                    raise APIConnectionError(
                        "Groq TTS connection failed", retryable=not initialized
                    ) from exc
                except (ValueError, EOFError, wave.Error) as exc:
                    raise APIError("Invalid Orpheus WAV", retryable=False) from exc
            if started:
                output_emitter.end_segment()

        tasks = [asyncio.create_task(split()), asyncio.create_task(speak())]
        try:
            await asyncio.gather(*tasks)
        finally:
            await utils.aio.cancel_and_wait(*tasks)
            if self._stats and self.parent.on_reply_stats is not None:
                first = [s.first_audio_ms for s in self._stats if s.first_audio_ms is not None]
                stats = TTSReplyPayload(
                    chunks=len(self._stats),
                    chars=sum(s.chars for s in self._stats),
                    audio_ms=sum(s.audio_ms for s in self._stats),
                    first_audio_ms_max=max(first) if first else None,
                    total_ms_max=max(s.total_ms for s in self._stats),
                )
                callback = self.parent.on_reply_stats

                def record(handle: SpeechHandle) -> None:
                    # No committed assistant message means a discarded preemptive generation.
                    if any(
                        isinstance(item, llm.ChatMessage) and item.role == "assistant"
                        for item in handle.chat_items
                    ):
                        callback(stats.model_copy(update={"interrupted": handle.interrupted}))

                if self._speech_handle is not None:
                    if self._speech_handle.done():
                        record(self._speech_handle)
                    else:
                        self._speech_handle.add_done_callback(record)
                else:
                    callback(stats)
