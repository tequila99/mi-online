"""Append-only session event log (ADR-001 R6).

Every event is a subclass of the envelope with a literal ``type`` and a typed
``payload``. Readers must survive events written by newer code, so:

* models ignore unknown fields, nested ones included (no StrictModel inside events);
* an unknown ``type`` is parsed into :class:`UnknownEvent` instead of failing.

Literal/enum fields in payloads (stage, reasons, request kinds) keep the TS contract
narrow, so adding a value to them breaks older readers: bump ``schema_version`` then.

``SessionEvent`` (known types, field discriminator) is the published contract;
``parse_event`` returns ``StoredEvent`` which may also be ``UnknownEvent``.
"""

import json
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, TypeAdapter, ValidationError, model_validator

from mockint.domain.common import LanguageTag, TolerantModel
from mockint.domain.session import InterviewStage, SessionConfigSnapshot
from mockint.domain.transcript import Word

EVENT_SCHEMA_VERSION = 1


class _EventEnvelope(TolerantModel):
    id: UUID
    session_id: UUID
    seq: int = Field(ge=0, description="Monotonic within a session; the agent is the only writer")
    ts: AwareDatetime
    offset_ms: int = Field(ge=0, description="Milliseconds since the session start")
    schema_version: int = EVENT_SCHEMA_VERSION


# --- payloads ---------------------------------------------------------------


class SessionStartedPayload(TolerantModel):
    user_id: UUID
    config: SessionConfigSnapshot


class StageChangedPayload(TolerantModel):
    from_stage: InterviewStage | None
    to_stage: InterviewStage
    reason: Literal["timer", "agent", "user"]


class UserTurnPayload(TolerantModel):
    text: str = Field(description="Verbatim text, fillers and errors kept")
    language: LanguageTag
    words: list[Word] = Field(default_factory=list)
    audio_key: str | None = None
    started_ms: int = Field(ge=0, description="Offset from the session start")
    ended_ms: int = Field(ge=0)
    speech_started_ms: int | None = None
    speech_ended_ms: int | None = None

    @model_validator(mode="after")
    def _check_timing(self) -> Self:
        if self.ended_ms < self.started_ms:
            raise ValueError("ended_ms must not precede started_ms")
        for word in self.words:
            if word.start_ms < self.started_ms or word.end_ms > self.ended_ms:
                raise ValueError(f"word {word.text!r} lies outside the turn time range")
        return self


class AgentTurnPayload(TolerantModel):
    started_ms: int | None = None
    text: str
    audio_key: str | None = None
    interrupted: bool = False
    interrupted_at_char: int | None = Field(
        default=None, ge=0, description="Unicode code point offset in text"
    )
    truncated_chars: int | None = Field(
        default=None, ge=0, description="Characters of a self-answering tail cut from the reply"
    )


class UserRequestPayload(TolerantModel):
    # Retain the removed simplify value for reading historical session logs only.
    kind: Literal["repeat", "simplify", "subtitles_on", "subtitles_off"]


ContinuationKind = Literal["interrupted", "split"]
"""Why the reply got a continuation note: the interviewer was cut off, or the answer came
in several user turns."""


class MetricsPayload(TolerantModel):
    """Per-turn latency breakdown, all in milliseconds."""

    continuation: ContinuationKind | None = None
    eou_probability: float | None = None
    eou_reason: Literal["pending", "model"] | None = None
    turn_seq: int | None = None
    end_of_turn_ms: float | None = None
    stt_ms: float | None = None
    llm_ttft_ms: float | None = None
    tts_ttfb_ms: float | None = None
    total_ms: float | None = None


class ErrorPayload(TolerantModel):
    component: str
    code: str
    message: str


class ConnectionPayload(TolerantModel):
    state: Literal["disconnected", "reconnected"]
    away_ms: int | None = Field(default=None, ge=0, description="How long the candidate was away")


class SessionEndedPayload(TolerantModel):
    reason: Literal["timer", "user", "disconnect", "error"]


# --- events -----------------------------------------------------------------


class SessionStartedEvent(_EventEnvelope):
    type: Literal["session_started"] = "session_started"
    payload: SessionStartedPayload


class StageChangedEvent(_EventEnvelope):
    type: Literal["stage_changed"] = "stage_changed"
    payload: StageChangedPayload


class UserTurnEvent(_EventEnvelope):
    type: Literal["user_turn"] = "user_turn"
    payload: UserTurnPayload


class AgentTurnEvent(_EventEnvelope):
    type: Literal["agent_turn"] = "agent_turn"
    payload: AgentTurnPayload


class UserRequestEvent(_EventEnvelope):
    type: Literal["user_request"] = "user_request"
    payload: UserRequestPayload


class MetricsEvent(_EventEnvelope):
    type: Literal["metrics"] = "metrics"
    payload: MetricsPayload


class ErrorEvent(_EventEnvelope):
    type: Literal["error"] = "error"
    payload: ErrorPayload


class ConnectionEvent(_EventEnvelope):
    """The candidate dropped out of the room or came back (plan S7)."""

    type: Literal["connection"] = "connection"
    payload: ConnectionPayload


class SessionEndedEvent(_EventEnvelope):
    type: Literal["session_ended"] = "session_ended"
    payload: SessionEndedPayload


class UnknownEvent(_EventEnvelope):
    """Event of a type this code does not know; kept raw, never dropped silently."""

    type: str
    payload: dict[str, Any] = Field(default_factory=dict)


SessionEvent = Annotated[
    SessionStartedEvent
    | StageChangedEvent
    | UserTurnEvent
    | AgentTurnEvent
    | UserRequestEvent
    | MetricsEvent
    | ErrorEvent
    | ConnectionEvent
    | SessionEndedEvent,
    Field(discriminator="type"),
]
"""Public contract: known event types only, so OpenAPI gets a discriminator mapping
and TypeScript can narrow on ``type``."""


class InterviewClosingPayload(TolerantModel):
    trigger: Literal["farewell_reply", "reply_interrupted", "proactive"]


class TelemetryEvent(_EventEnvelope):
    """Internal diagnostics, deliberately outside the public SessionEvent contract."""

    type: str
    payload: TolerantModel


class InterviewClosingEvent(TelemetryEvent):
    type: Literal["interview_closing"] = "interview_closing"
    payload: InterviewClosingPayload


class ClientReadyPayload(TolerantModel):
    waited_ms: int = Field(ge=0)
    outcome: Literal["ready", "timeout", "legacy_client", "gone"]
    audio: Literal["running", "suspended", "closed", "unknown"] | None = None
    mic: Literal["enabled", "denied", "unknown"] | None = None


class ClientReadyEvent(TelemetryEvent):
    type: Literal["client_ready"] = "client_ready"
    payload: ClientReadyPayload


class TTSReplyPayload(TolerantModel):
    chunks: int = Field(ge=0)
    chars: int = Field(ge=0)
    audio_ms: float = Field(ge=0, allow_inf_nan=False)
    first_audio_ms_max: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    total_ms_max: float = Field(ge=0, allow_inf_nan=False)
    interrupted: bool = False


class TTSReplyEvent(TelemetryEvent):
    type: Literal["tts_reply"] = "tts_reply"
    payload: TTSReplyPayload


class InterruptionPayload(TolerantModel):
    resumed: bool


class InterruptionEvent(TelemetryEvent):
    type: Literal["interruption"] = "interruption"
    payload: InterruptionPayload


class PlaybackStatsPayload(TolerantModel):
    packets_received: int | None = Field(default=None, ge=0)
    packets_lost: int | None = Field(default=None, ge=0)
    jitter_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    jitter_buffer_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    samples_received: int | None = Field(default=None, ge=0)
    concealed_samples: int | None = Field(default=None, ge=0)
    concealment_events: int | None = Field(default=None, ge=0)
    inserted_samples: int | None = Field(default=None, ge=0)
    removed_samples: int | None = Field(default=None, ge=0)
    rtt_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    audio_context: Literal["running", "suspended", "closed", "interrupted", "unknown"] | None = None
    can_playback: bool | None = None


class PlaybackStatsEvent(TelemetryEvent):
    type: Literal["playback_stats"] = "playback_stats"
    payload: PlaybackStatsPayload


RecordedEvent = (
    SessionEvent
    | InterviewClosingEvent
    | ClientReadyEvent
    | TTSReplyEvent
    | InterruptionEvent
    | PlaybackStatsEvent
)
StoredEvent = RecordedEvent | UnknownEvent
"""What a storage reader may get back: a known event or a raw unknown one."""

_session_event_adapter: TypeAdapter[SessionEvent] = TypeAdapter(SessionEvent)


def parse_event(raw: str | bytes | dict[str, Any]) -> StoredEvent:
    """Parse one stored event, tolerating unknown types and extra fields.

    Only an unrecognised ``type`` falls back to :class:`UnknownEvent`. Corrupt records
    (invalid JSON, missing ``type``, a known type with an invalid payload) raise
    ``ValueError`` — ``json.JSONDecodeError`` and ``ValidationError`` are both subclasses.
    """
    data: Any = raw if isinstance(raw, dict) else json.loads(raw)
    try:
        return _session_event_adapter.validate_python(data)
    except ValidationError as exc:
        if any(err["type"] == "union_tag_invalid" for err in exc.errors()):
            if data.get("type") == "interview_closing":
                return InterviewClosingEvent.model_validate(data)
            if data.get("type") == "client_ready":
                return ClientReadyEvent.model_validate(data)
            if data.get("type") == "tts_reply":
                return TTSReplyEvent.model_validate(data)
            if data.get("type") == "interruption":
                return InterruptionEvent.model_validate(data)
            if data.get("type") == "playback_stats":
                return PlaybackStatsEvent.model_validate(data)
            return UnknownEvent.model_validate(data)
        raise
