"""Session recorder core (ADR-003 R7). Free of LiveKit imports so it is testable alone.

The recorder is the only writer of a session's event log: it assigns ``seq``
synchronously and pushes writes through one queue, so order is preserved and the
audio path never waits for disk. Audio blobs are written before the event that
references them.
"""

import asyncio
import io
import logging
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from mockint.agent.segment import Segment
from mockint.application.scenario import StageChange
from mockint.domain.common import utc_now
from mockint.domain.events import (
    AgentTurnEvent,
    AgentTurnPayload,
    ClientReadyEvent,
    ClientReadyPayload,
    ConnectionEvent,
    ConnectionPayload,
    ContinuationKind,
    ErrorEvent,
    ErrorPayload,
    InterruptionEvent,
    InterruptionPayload,
    InterviewClosingEvent,
    InterviewClosingPayload,
    MetricsEvent,
    MetricsPayload,
    PlaybackStatsEvent,
    PlaybackStatsPayload,
    RecordedEvent,
    SessionEndedEvent,
    SessionEndedPayload,
    SessionStartedEvent,
    SessionStartedPayload,
    StageChangedEvent,
    StageChangedPayload,
    TTSReplyEvent,
    TTSReplyPayload,
    UserRequestEvent,
    UserRequestPayload,
    UserTurnEvent,
    UserTurnPayload,
)
from mockint.domain.session import SessionConfig
from mockint.domain.transcript import Word
from mockint.ports import BlobStore, SessionEventLog

logger = logging.getLogger(__name__)

EndReason = Literal["timer", "user", "disconnect", "error"]


@dataclass(frozen=True, slots=True)
class UserMessage:
    """Committed user turn as reported by the voice framework (times: wall clock, s)."""

    text: str
    started_speaking_at: float | None = None
    stopped_speaking_at: float | None = None
    end_of_turn_delay: float | None = None
    transcription_delay: float | None = None
    continuation: ContinuationKind | None = None
    eou_probability: float | None = None
    eou_reason: Literal["pending", "model"] | None = None


@dataclass(frozen=True, slots=True)
class AgentMessage:
    """Committed agent reply. Text of an interrupted reply is already cut to what was said."""

    text: str
    interrupted: bool = False
    e2e_latency: float | None = None
    llm_ttft: float | None = None
    tts_ttfb: float | None = None
    started_speaking_at: float | None = None
    truncated_chars: int | None = None


class SessionRecorder:
    def __init__(
        self,
        *,
        session_id: UUID,
        user_id: UUID,
        config: SessionConfig,
        log: SessionEventLog,
        blobs: BlobStore,
        wall_clock: Callable[[], float] = time.time,
        now_utc: Callable[[], datetime] = utc_now,
        new_id: Callable[[], UUID] = uuid4,
        join_slack_s: float = 0.3,
    ) -> None:
        self.session_id = session_id
        self._user_id = user_id
        self._config = config
        self._log = log
        self._blobs = blobs
        self._wall = wall_clock
        self._now_utc = now_utc
        self._new_id = new_id
        self._join_slack_s = join_slack_s

        self._t0 = wall_clock()
        self._next_seq = 0
        self._pending: list[Segment] = []
        self._last_user_seq: int | None = None
        self._last_user: UserMessage | None = None
        self._queue: asyncio.Queue[tuple[RecordedEvent, tuple[str, bytes] | None] | None] = (
            asyncio.Queue()
        )
        self._writer: asyncio.Task[None] | None = None
        self._closed = False
        self.end_reason: EndReason | None = None
        self._recent_texts: list[str] = []

    # --- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        last = await self._log.max_seq(self.session_id)
        self._next_seq = 0 if last is None else last + 1  # resume after reconnect (S7)
        self._writer = asyncio.create_task(self._write_loop(), name="session-recorder")
        self._emit(
            SessionStartedEvent(
                **self._envelope(),
                payload=SessionStartedPayload(
                    user_id=self._user_id, config=self._config.snapshot()
                ),
            )
        )

    async def close(self, reason: EndReason) -> None:
        """Flush segments that never became a committed turn, then end the session."""
        if self._closed:
            return
        self._closed = True
        self.end_reason = reason
        if self._pending:
            self._emit_user_turn(self._pending, fallback_text="")
            self._pending = []
        self._emit(
            SessionEndedEvent(**self._envelope(), payload=SessionEndedPayload(reason=reason))
        )
        self._queue.put_nowait(None)
        if self._writer is not None:
            await self._writer

    # --- inputs ---------------------------------------------------------------

    def on_segment(self, segment: Segment) -> None:
        if not self._closed:
            self._pending.append(segment)

    def refine_user_turn(self, corrected: list[Segment], cutoff: float | None) -> None:
        """Swap provisional fragment transcripts for contextual STT before recording."""
        if self._closed or not corrected:
            return
        upper = float("inf") if cutoff is None else cutoff
        starts = min(s.start_wall for s in corrected)
        ends = max(s.speech_end_wall for s in corrected)
        self._pending = [
            s
            for s in self._pending
            if not (
                starts < s.speech_end_wall
                and s.speech_end_wall <= min(upper, ends) + self._join_slack_s
            )
        ]
        self._pending.extend(corrected)

    def on_user_message(self, msg: UserMessage) -> None:
        if self._closed:
            return
        if msg.stopped_speaking_at is None:
            taken, self._pending = self._pending, []
        else:
            # speech_end_wall and stopped_speaking_at are the same instant measured by two
            # VAD instances; end_wall would also include the trailing silence.
            cutoff = msg.stopped_speaking_at + self._join_slack_s
            taken = [s for s in self._pending if s.speech_end_wall <= cutoff]
            self._pending = [s for s in self._pending if s.speech_end_wall > cutoff]
        self._last_user = msg
        self._emit_user_turn(taken, fallback_text=msg.text, committed=msg)

    def on_agent_message(self, msg: AgentMessage) -> None:
        if self._closed:
            return
        self._emit(
            AgentTurnEvent(
                **self._envelope(),
                payload=AgentTurnPayload(
                    text=msg.text,
                    started_ms=(
                        self._offset_ms(msg.started_speaking_at)
                        if msg.started_speaking_at is not None
                        else None
                    ),
                    interrupted=msg.interrupted,
                    interrupted_at_char=len(msg.text) if msg.interrupted else None,
                    truncated_chars=msg.truncated_chars,
                ),
            )
        )
        user = self._last_user
        payload = MetricsPayload(
            turn_seq=self._last_user_seq,
            continuation=user.continuation if user else None,
            eou_probability=user.eou_probability if user else None,
            eou_reason=user.eou_reason if user else None,
            end_of_turn_ms=_ms(user.end_of_turn_delay if user else None),
            stt_ms=_ms(user.transcription_delay if user else None),
            llm_ttft_ms=_ms(msg.llm_ttft),
            tts_ttfb_ms=_ms(msg.tts_ttfb),
            total_ms=_ms(msg.e2e_latency),
        )
        self._last_user = None  # metrics of a user turn belong to one reply only
        if payload.total_ms is not None or payload.llm_ttft_ms is not None:
            self._emit(MetricsEvent(**self._envelope(), payload=payload))

    def on_stage_changed(self, change: StageChange) -> None:
        if not self._closed:
            self._emit(
                StageChangedEvent(
                    **self._envelope(),
                    payload=StageChangedPayload(
                        from_stage=change.from_stage,
                        to_stage=change.to_stage,
                        reason=change.reason,
                    ),
                )
            )

    def on_user_request(self, kind: Literal["repeat"]) -> None:
        if not self._closed:
            self._emit(UserRequestEvent(**self._envelope(), payload=UserRequestPayload(kind=kind)))

    def on_playback_stats(self, stats: PlaybackStatsPayload) -> None:
        if not self._closed:
            self._emit(PlaybackStatsEvent(**self._envelope(), payload=stats))

    def on_tts_reply(self, stats: TTSReplyPayload) -> None:
        if not self._closed:
            self._emit(TTSReplyEvent(**self._envelope(), payload=stats))

    def on_interruption(self, resumed: bool) -> None:
        if not self._closed:
            self._emit(
                InterruptionEvent(**self._envelope(), payload=InterruptionPayload(resumed=resumed))
            )

    def on_client_ready(self, result: ClientReadyPayload) -> None:
        if not self._closed:
            self._emit(ClientReadyEvent(**self._envelope(), payload=result))

    def on_closing(
        self, trigger: Literal["farewell_reply", "reply_interrupted", "proactive"]
    ) -> None:
        if not self._closed:
            self._emit(
                InterviewClosingEvent(
                    **self._envelope(), payload=InterviewClosingPayload(trigger=trigger)
                )
            )

    def on_connection(
        self, state: Literal["disconnected", "reconnected"], away_ms: int | None = None
    ) -> None:
        if not self._closed:
            self._emit(
                ConnectionEvent(
                    **self._envelope(), payload=ConnectionPayload(state=state, away_ms=away_ms)
                )
            )

    def on_error(self, component: str, code: str, message: str) -> None:
        if not self._closed:
            self._emit(
                ErrorEvent(
                    **self._envelope(),
                    payload=ErrorPayload(component=component, code=code, message=message),
                )
            )

    # --- internals ------------------------------------------------------------

    def _offset_ms(self, wall: float) -> int:
        return max(0, round((wall - self._t0) * 1000))

    def _envelope(self) -> dict[str, object]:
        seq = self._next_seq
        self._next_seq += 1
        return {
            "id": self._new_id(),
            "session_id": self.session_id,
            "seq": seq,
            "ts": self._now_utc(),
            "offset_ms": self._offset_ms(self._wall()),
        }

    def _emit(self, event: RecordedEvent, blob: tuple[str, bytes] | None = None) -> None:
        self._queue.put_nowait((event, blob))

    def _emit_user_turn(
        self, segments: list[Segment], *, fallback_text: str, committed: UserMessage | None = None
    ) -> None:
        segments = sorted(segments, key=lambda s: s.start_wall)
        speech_bounds: dict[str, int] = {}
        if committed is not None:
            if committed.started_speaking_at is not None:
                speech_bounds["speech_started_ms"] = self._offset_ms(committed.started_speaking_at)
            if committed.stopped_speaking_at is not None:
                speech_bounds["speech_ended_ms"] = self._offset_ms(committed.stopped_speaking_at)
        if not segments:
            # LiveKit sometimes commits a second user message repeating the tail of the
            # previous one after its audio was already recorded; keep only new text.
            if not fallback_text or _already_recorded(fallback_text, self._recent_texts):
                return
            now = self._offset_ms(self._wall())
            payload = UserTurnPayload(
                text=fallback_text,
                language=self._config.interview_language,
                started_ms=now,
                ended_ms=now,
                **speech_bounds,
            )
            event = UserTurnEvent(**self._envelope(), payload=payload)
            self._last_user_seq = event.seq
            self._remember(fallback_text)
            self._emit(event)
            return

        started_ms = self._offset_ms(segments[0].start_wall)
        ended_ms = max(started_ms, self._offset_ms(max(s.end_wall for s in segments)))
        words = [
            _clamp_word(w, self._offset_ms(s.start_wall), started_ms, ended_ms)
            for s in segments
            for w in s.transcript.words
        ]
        envelope = self._envelope()
        audio_key = f"sessions/{self.session_id}/user-{envelope['seq']:04d}.wav"
        payload = UserTurnPayload(
            text=" ".join(s.transcript.text for s in segments if s.transcript.text),
            language=_dominant_language(segments) or self._config.interview_language,
            words=words,
            audio_key=audio_key,
            started_ms=started_ms,
            ended_ms=ended_ms,
            **speech_bounds,
        )
        event = UserTurnEvent(**envelope, payload=payload)
        self._last_user_seq = event.seq
        self._remember(payload.text)
        self._emit(event, (audio_key, segments_to_wav(segments)))

    def _remember(self, text: str) -> None:
        self._recent_texts = [*self._recent_texts, text][-3:]

    async def _write_loop(self) -> None:
        while (item := await self._queue.get()) is not None:
            event, blob = item
            try:
                if blob is not None:
                    await self._blobs.put(*blob)
                await self._log.append(event)
            except Exception:  # keep recording the rest of the session
                logger.exception("failed to persist event seq=%s", event.seq)


def segments_to_wav(segments: list[Segment]) -> bytes:
    """Concatenate segments, filling real pauses with silence, so that
    ``word time - turn start`` is the word's position in the file."""
    rate = segments[0].sample_rate
    pcm = bytearray()
    cursor = segments[0].start_wall
    for seg in segments:
        if seg.sample_rate != rate:
            logger.warning("segment sample rate %s != %s, skipped", seg.sample_rate, rate)
            continue
        gap = max(0.0, seg.start_wall - cursor)
        pcm += b"\x00\x00" * round(gap * rate)
        pcm += seg.pcm
        cursor = max(cursor, seg.start_wall) + seg.duration_s
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(pcm))
    return buf.getvalue()


def _already_recorded(text: str, recent: list[str]) -> bool:
    needle = _normalize(text)
    return bool(needle) and any(needle in _normalize(r) for r in recent)


def _normalize(text: str) -> str:
    return " ".join("".join(c for c in text.lower() if c.isalnum() or c.isspace()).split())


def _clamp_word(word: Word, segment_offset_ms: int, lo: int, hi: int) -> Word:
    start = min(max(segment_offset_ms + word.start_ms, lo), hi)
    end = min(max(segment_offset_ms + word.end_ms, start), hi)
    return word.model_copy(update={"start_ms": start, "end_ms": end})


def _dominant_language(segments: list[Segment]) -> str | None:
    weights: dict[str, int] = {}
    for s in segments:
        lang = s.transcript.language
        if lang and lang != "und":
            weights[lang] = weights.get(lang, 0) + len(s.transcript.text)
    return max(weights, key=lambda k: weights[k]) if weights else None


def _ms(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds * 1000, 1)
