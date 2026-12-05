"""Interview diagnostics export for administrators.

The document is built from an explicit allowlist of fields. Free-form strings that may carry
user data or secrets (error messages, unknown event payloads, words, audio keys, the
interview topics, the CV) never reach it; spoken text is added only on request. Of the config
only enumerated fields and the number of topics are exported.
"""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from mockint.domain.common import StrictModel
from mockint.domain.events import (
    AgentTurnEvent,
    ConnectionEvent,
    ContinuationKind,
    ErrorEvent,
    MetricsEvent,
    SessionEndedEvent,
    SessionStartedEvent,
    StageChangedEvent,
    StoredEvent,
    TelemetryEvent,
    UnknownEvent,
    UserRequestEvent,
    UserTurnEvent,
)
from mockint.domain.records import ReportStatus, SessionRecord
from mockint.ports import ReportRepository, SessionEventLog

DIAGNOSTICS_VERSION = 1

LogStatus = Literal["complete", "incomplete", "empty", "unreadable"]


class Latency(StrictModel):
    """Milliseconds as recorded; ``None`` where the measurement is missing."""

    end_of_turn_ms: float | None = None
    stt_ms: float | None = None
    llm_ttft_ms: float | None = None
    tts_ttfb_ms: float | None = None
    total_ms: float | None = None


class DiagnosticEvent(StrictModel):
    seq: int
    offset_ms: int
    type: str
    from_stage: str | None = None
    to_stage: str | None = None
    stage_reason: str | None = None
    connection_state: str | None = None
    request_kind: str | None = None
    interrupted: bool | None = None
    started_ms: int | None = None
    ended_ms: int | None = None
    speech_started_ms: int | None = None
    speech_ended_ms: int | None = None
    spoken_chars: int | None = None
    continuation: ContinuationKind | None = None
    eou_probability: float | None = None
    eou_reason: Literal["pending", "model"] | None = None
    end_reason: str | None = None
    error_component: str | None = None
    error_code: str | None = None
    turn_seq: int | None = None
    latency: Latency | None = None


class DiagnosticTurn(StrictModel):
    seq: int
    role: Literal["user", "agent"]
    text: str


class DiagnosticConfig(StrictModel):
    duration_min: int
    language_level: str
    tech_level: str
    mode: str
    scope_size: int


class SessionDiagnostics(StrictModel):
    version: int = DIAGNOSTICS_VERSION
    session_id: UUID
    exported_at: AwareDatetime
    status: str
    end_reason: str | None
    report_status: str | None
    log_status: LogStatus
    config: DiagnosticConfig | None = None
    events: list[DiagnosticEvent]
    transcript: list[DiagnosticTurn] | None = None


def _event(event: StoredEvent) -> DiagnosticEvent:
    base = {"seq": event.seq, "offset_ms": event.offset_ms}
    match event:
        case StageChangedEvent(payload=p):
            return DiagnosticEvent(
                type=event.type,
                from_stage=p.from_stage.value if p.from_stage else None,
                to_stage=p.to_stage.value,
                stage_reason=p.reason,
                **base,
            )
        case ConnectionEvent(payload=p):
            return DiagnosticEvent(type=event.type, connection_state=p.state, **base)
        case UserRequestEvent(payload=p):
            return DiagnosticEvent(type=event.type, request_kind=p.kind, **base)
        case AgentTurnEvent(payload=p):
            return DiagnosticEvent(
                type=event.type,
                interrupted=p.interrupted,
                started_ms=p.started_ms,
                spoken_chars=len(p.text),
                **base,
            )
        case UserTurnEvent(payload=p):
            return DiagnosticEvent(
                type=event.type,
                started_ms=p.started_ms,
                ended_ms=p.ended_ms,
                speech_started_ms=p.speech_started_ms,
                speech_ended_ms=p.speech_ended_ms,
                **base,
            )
        case SessionEndedEvent(payload=p):
            return DiagnosticEvent(type=event.type, end_reason=p.reason, **base)
        case ErrorEvent(payload=p):
            return DiagnosticEvent(
                type=event.type, error_component=p.component, error_code=p.code, **base
            )
        case MetricsEvent(payload=p):
            return DiagnosticEvent(
                type=event.type,
                turn_seq=p.turn_seq,
                continuation=p.continuation,
                eou_probability=p.eou_probability,
                eou_reason=p.eou_reason,
                latency=Latency(
                    end_of_turn_ms=p.end_of_turn_ms,
                    stt_ms=p.stt_ms,
                    llm_ttft_ms=p.llm_ttft_ms,
                    tts_ttfb_ms=p.tts_ttfb_ms,
                    total_ms=p.total_ms,
                ),
                **base,
            )
        case UnknownEvent():
            return DiagnosticEvent(type="unknown", **base)
        case _:
            return DiagnosticEvent(type=event.type, **base)


def build_diagnostics(
    session: SessionRecord,
    events: list[StoredEvent] | None,
    report_status: ReportStatus | None,
    *,
    include_transcript: bool,
) -> SessionDiagnostics:
    """``events is None`` means the log could not be read."""
    ordered = sorted(events or [], key=lambda e: e.seq)
    if events is None:
        log_status: LogStatus = "unreadable"
    elif not ordered:
        log_status = "empty"
    elif any(isinstance(e, SessionEndedEvent) for e in ordered):
        log_status = "complete"
    else:
        log_status = "incomplete"
    transcript = (
        [
            DiagnosticTurn(
                seq=e.seq,
                role="user" if isinstance(e, UserTurnEvent) else "agent",
                text=e.payload.text,
            )
            for e in ordered
            if isinstance(e, (UserTurnEvent, AgentTurnEvent)) and e.payload.text.strip()
        ]
        if include_transcript
        else None
    )
    config = next((e.payload.config for e in ordered if isinstance(e, SessionStartedEvent)), None)
    return SessionDiagnostics(
        session_id=session.id,
        exported_at=datetime.now(UTC),
        status=session.status.value,
        end_reason=session.end_reason,
        report_status=report_status.value if report_status else None,
        log_status=log_status,
        config=DiagnosticConfig(
            duration_min=config.duration_min,
            language_level=config.language_level,
            tech_level=config.tech_level,
            mode=config.mode,
            scope_size=len(config.scope),
        )
        if config is not None
        else None,
        events=[_event(e) for e in ordered if not isinstance(e, TelemetryEvent)],
        transcript=transcript,
    )


async def load_diagnostics(
    session: SessionRecord,
    events: SessionEventLog,
    reports: ReportRepository,
    *,
    include_transcript: bool,
) -> SessionDiagnostics:
    """Read the log and report status of any user's session; an unreadable log is reported."""
    try:
        stored: list[StoredEvent] | None = await events.read(session.id)
    except (OSError, ValueError):
        stored = None
    report = await reports.get(session.user_id, session.id)
    return build_diagnostics(
        session, stored, report.status if report else None, include_transcript=include_transcript
    )
