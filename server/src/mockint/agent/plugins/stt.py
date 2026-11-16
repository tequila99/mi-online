"""Streaming STT that segments speech with VAD and transcribes each segment (ADR-003 R2).

Same idea as LiveKit's ``StreamAdapter``, but segment times come from audio time
(VAD ``timestamp`` plus our own flush bases), not from the wall clock after VAD has
already waited out the trailing silence. Each segment is also handed to ``on_segment``
so the recorder gets the audio and word timings.
"""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from livekit import rtc
from livekit.agents import (
    DEFAULT_API_CONNECT_OPTIONS,
    APIConnectOptions,
    LanguageCode,
    stt,
    utils,
    vad,
)
from livekit.agents.types import NOT_GIVEN, NotGivenOr, TimedString

from mockint.agent.segment import Segment
from mockint.domain.transcript import Transcript
from mockint.ports import BatchSTT

logger = logging.getLogger(__name__)

STT_ATTEMPTS = 2


class SegmentingSTT(stt.STT[Any]):
    def __init__(
        self,
        *,
        batch: BatchSTT,
        vad: vad.VAD,
        on_segment: Callable[[Segment], None] | None = None,
        language: str | None = None,
        model: str = "unknown",
    ) -> None:
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=False))
        self._batch = batch
        self._vad = vad
        self._on_segment = on_segment
        self._language = language
        self._model = model
        self.pending = PendingSegments()

    @property
    def model(self) -> str:
        return self._model

    @property
    def provider(self) -> str:
        return "openai-compatible"

    async def _recognize_impl(
        self,
        buffer: utils.AudioBuffer,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions,
    ) -> stt.SpeechEvent:
        frame = rtc.combine_audio_frames(buffer)
        transcript = await self._batch.transcribe(
            frame.to_wav_bytes(), language=language or self._language
        )
        return stt.SpeechEvent(
            type=stt.SpeechEventType.FINAL_TRANSCRIPT,
            alternatives=[to_speech_data(transcript, offset_s=0.0)],
        )

    def stream(
        self,
        *,
        language: NotGivenOr[str] = NOT_GIVEN,
        conn_options: APIConnectOptions = DEFAULT_API_CONNECT_OPTIONS,
    ) -> "SegmentingStream":
        return SegmentingStream(
            self,
            vad=self._vad,
            batch=self._batch,
            on_segment=self._on_segment,
            pending=self.pending,
            language=language or self._language,
            conn_options=conn_options,
        )


class PendingSegments:
    """Counts segments between VAD end-of-speech and their transcript.

    The turn can be committed while a segment of it is still being transcribed;
    the recorder binding waits here so the segment lands in the right turn.
    """

    def __init__(self) -> None:
        self._count = 0
        self._idle = asyncio.Event()
        self._idle.set()

    @property
    def count(self) -> int:
        return self._count

    def begin(self) -> None:
        self._count += 1
        self._idle.clear()

    def end(self) -> None:
        self._count = max(0, self._count - 1)
        if self._count == 0:
            self._idle.set()

    async def wait_idle(self, timeout_s: float) -> bool:
        """True if no segment is pending (anymore); False on timeout."""
        try:
            await asyncio.wait_for(self._idle.wait(), timeout_s)
        except TimeoutError:
            return False
        return True


class SegmentingStream(stt.RecognizeStream):
    def __init__(
        self,
        stt_: SegmentingSTT,
        *,
        vad: vad.VAD,
        batch: BatchSTT,
        on_segment: Callable[[Segment], None] | None,
        pending: PendingSegments,
        language: str | None,
        conn_options: APIConnectOptions,
    ) -> None:
        super().__init__(stt=stt_, conn_options=conn_options)
        self._vad = vad
        self._batch = batch
        self._on_segment = on_segment
        self._pending = pending
        self._language = language
        self._timeline = AudioTimeline()

    async def _run(self) -> None:
        vad_stream = self._vad.stream()

        async def forward_input() -> None:
            async for item in self._input_ch:
                if isinstance(item, self._FlushSentinel):
                    self._timeline.flush()
                    vad_stream.flush()
                    continue
                self._timeline.push(item.samples_per_channel / item.sample_rate)
                vad_stream.push_frame(item)
            vad_stream.end_input()

        async def recognize() -> None:
            async for event in vad_stream:
                if event.type == vad.VADEventType.START_OF_SPEECH:
                    self._event_ch.send_nowait(
                        stt.SpeechEvent(type=stt.SpeechEventType.START_OF_SPEECH)
                    )
                elif event.type == vad.VADEventType.END_OF_SPEECH:
                    await self._handle_end_of_speech(event)

        tasks = [asyncio.create_task(forward_input()), asyncio.create_task(recognize())]
        try:
            await asyncio.gather(*tasks)
        finally:
            await utils.aio.cancel_and_wait(*tasks)
            await vad_stream.aclose()

    async def _transcribe(self, wav: bytes) -> Transcript | None:
        """Transcribe one segment; on failure drop only this segment.

        An exception escaping ``_run`` would end the stream for good (LiveKit restarts
        STT streams only on its own APIError), so failures are reported as recoverable
        errors and the VAD loop keeps going.
        """
        for attempt in range(1, STT_ATTEMPTS + 1):
            try:
                transcript = await self._batch.transcribe(wav, language=self._language)
            except Exception as exc:
                logger.warning("segment transcription failed (attempt %d): %r", attempt, exc)
                if attempt == STT_ATTEMPTS:
                    self._emit_error(exc, recoverable=True)
                    return None
            else:
                self._mark_provider_progress()
                return transcript
        return None

    async def _handle_end_of_speech(self, event: vad.VADEvent) -> None:
        # VAD event frames = prefix padding + speech + trailing silence; timestamp marks
        # the end of the last window, in VAD audio time (model rate, already in seconds).
        frame = utils.merge_frames(event.frames)
        duration_s = frame.samples_per_channel / frame.sample_rate
        end_s = self._timeline.resolve(event.timestamp)
        start_s = max(0.0, end_s - duration_s)
        speech_end_wall = self._timeline.wall(end_s - event.silence_duration)
        self._event_ch.send_nowait(
            stt.SpeechEvent(type=stt.SpeechEventType.END_OF_SPEECH, speech_end_time=speech_end_wall)
        )

        self._pending.begin()
        try:
            transcript = await self._transcribe(frame.to_wav_bytes())
            if transcript is None or not transcript.text:
                return
            if self._on_segment is not None:
                try:
                    self._on_segment(
                        Segment(
                            pcm=bytes(frame.data),
                            sample_rate=frame.sample_rate,
                            start_wall=self._timeline.wall(start_s),
                            end_wall=self._timeline.wall(end_s),
                            speech_end_wall=speech_end_wall,
                            transcript=transcript,
                        )
                    )
                except Exception:  # the live loop must survive a recorder bug
                    logger.exception("on_segment callback failed")
        finally:
            self._pending.end()

        # start_time_offset is set by the session after the stream is created; read it now.
        self._event_ch.send_nowait(
            stt.SpeechEvent(
                type=stt.SpeechEventType.FINAL_TRANSCRIPT,
                alternatives=[
                    to_speech_data(transcript, offset_s=self.start_time_offset + start_s)
                ],
                speech_end_time=speech_end_wall,
            )
        )


class AudioTimeline:
    """Maps VAD timestamps to stream audio time and wall clock.

    VAD timestamps restart from zero after a flush. ``flush`` queues the audio time of
    the flush; the first event whose timestamp goes backwards switches to that base.
    LiveKit flushes STT streams only for ``manual_flush`` STTs, which this one is not,
    so in practice the base stays 0.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._consumed_s = 0.0
        self._base_s = 0.0
        self._last_vad_ts = 0.0
        self._pending_bases: list[float] = []
        self._first_frame_wall: float | None = None

    def push(self, duration_s: float) -> None:
        if self._first_frame_wall is None:
            self._first_frame_wall = self._clock()
        self._consumed_s += duration_s

    def flush(self) -> None:
        self._pending_bases.append(self._consumed_s)

    def resolve(self, vad_timestamp: float) -> float:
        """Audio time (s since the first frame) of a VAD event timestamp."""
        if vad_timestamp < self._last_vad_ts and self._pending_bases:
            self._base_s = self._pending_bases.pop(0)
        self._last_vad_ts = vad_timestamp
        return self._base_s + vad_timestamp

    def wall(self, audio_s: float) -> float:
        anchor = self._first_frame_wall if self._first_frame_wall is not None else self._clock()
        return anchor + audio_s


def to_speech_data(transcript: Transcript, *, offset_s: float) -> stt.SpeechData:
    """``offset_s`` shifts clip-relative word times onto the session timeline."""
    words = [
        TimedString(
            w.text,
            start_time=offset_s + w.start_ms / 1000,
            end_time=offset_s + w.end_ms / 1000,
            confidence=w.confidence if w.confidence is not None else NOT_GIVEN,
        )
        for w in transcript.words
    ]
    return stt.SpeechData(
        language=LanguageCode(transcript.language),
        text=transcript.text,
        start_time=words[0].start_time if words else offset_s,  # type: ignore[arg-type]
        end_time=words[-1].end_time if words else offset_s,  # type: ignore[arg-type]
        words=words or None,
    )
