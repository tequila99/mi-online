"""Interview diagnostics export for administrators.

The document is built from an explicit allowlist of fields. Free-form strings that may carry
user data or secrets (error messages, unknown event payloads, words, audio keys, the
interview topics, the CV) never reach it; spoken text is added only on request. Of the config
only enumerated fields and the number of topics are exported.
"""

from datetime import UTC, datetime
from math import ceil
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from mockint.domain.common import StrictModel
from mockint.domain.events import (
    AgentTurnEvent,
    ClientReadyEvent,
    ConnectionEvent,
    ContinuationKind,
    ErrorEvent,
    InterruptionEvent,
    InterviewClosingEvent,
    MetricsEvent,
    PlaybackStatsEvent,
    SessionEndedEvent,
    SessionStartedEvent,
    StageChangedEvent,
    StoredEvent,
    TelemetryEvent,
    TTSReplyEvent,
    UnknownEvent,
    UserRequestEvent,
    UserTurnEvent,
)
from mockint.domain.records import ReportStatus, SessionRecord
from mockint.ports import ReportRepository, SessionEventLog

DIAGNOSTICS_VERSION = 2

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
    away_ms: int | None = None
    request_kind: str | None = None
    interrupted: bool | None = None
    started_ms: int | None = None
    ended_ms: int | None = None
    speech_started_ms: int | None = None
    speech_ended_ms: int | None = None
    spoken_chars: int | None = None
    truncated_chars: int | None = None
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


class PlaybackReady(StrictModel):
    waited_ms: int
    outcome: Literal["ready", "timeout", "legacy_client", "gone"]
    audio: Literal["running", "suspended", "closed", "unknown"] | None = None
    mic: Literal["enabled", "denied", "unknown"] | None = None


class PlaybackClosing(StrictModel):
    offset_ms: int
    trigger: Literal["farewell_reply", "reply_interrupted", "proactive"]


class PlaybackTTS(StrictModel):
    replies: int
    first_audio_ms_p50: float | None = None
    first_audio_ms_p95: float | None = None
    audio_ms: float
    interrupted: int


class PlaybackInterruptions(StrictModel):
    count: int
    resumed: int


class PlaybackClient(StrictModel):
    windows: int
    packet_loss_pct: float | None = None
    jitter_ms_max: float | None = None
    concealed_pct: float | None = None
    audio_context_not_running: int
    cannot_playback: int


class PlaybackWindow(StrictModel):
    offset_ms: int
    packets_received: int | None = None
    packets_lost: int | None = None
    jitter_ms: float | None = None
    jitter_buffer_ms: float | None = None
    samples_received: int | None = None
    concealed_samples: int | None = None
    concealment_events: int | None = None
    inserted_samples: int | None = None
    removed_samples: int | None = None
    rtt_ms: float | None = None
    audio_context: Literal["running", "suspended", "closed", "interrupted", "unknown"] | None = None
    can_playback: bool | None = None


class PlaybackSummary(StrictModel):
    ready: PlaybackReady | None = None
    closing: PlaybackClosing | None = None
    tts: PlaybackTTS
    interruptions: PlaybackInterruptions
    client: PlaybackClient
    windows: list[PlaybackWindow] | None = None


def _percentile(values: list[float], percentile: float) -> float | None:
    # Nearest rank: also defined for a single reply, without inventing measurements.
    return sorted(values)[ceil(len(values) * percentile) - 1] if values else None


def _playback(ordered: list[StoredEvent], include_windows: bool) -> PlaybackSummary | None:
    if not any(isinstance(e, TelemetryEvent) for e in ordered):
        return None
    ready = next((e.payload for e in ordered if isinstance(e, ClientReadyEvent)), None)
    closing = next((e for e in ordered if isinstance(e, InterviewClosingEvent)), None)
    tts = [e.payload for e in ordered if isinstance(e, TTSReplyEvent)]
    first = [p.first_audio_ms_max for p in tts if p.first_audio_ms_max is not None]
    interruptions = [e.payload for e in ordered if isinstance(e, InterruptionEvent)]
    windows = [e for e in ordered if isinstance(e, PlaybackStatsEvent)][:200]
    # Missing counters are not zero: use only windows with both numerator and denominator.
    packets = [
        e.payload
        for e in windows
        if e.payload.packets_received is not None and e.payload.packets_lost is not None
    ]
    received = sum(p.packets_received or 0 for p in packets)
    lost = sum(p.packets_lost or 0 for p in packets)
    samples = [
        e.payload
        for e in windows
        if e.payload.samples_received is not None and e.payload.concealed_samples is not None
    ]
    total_samples = sum(p.samples_received or 0 for p in samples)
    concealed = sum(p.concealed_samples or 0 for p in samples)
    jitter = [e.payload.jitter_ms for e in windows if e.payload.jitter_ms is not None]
    return PlaybackSummary(
        ready=PlaybackReady(
            waited_ms=ready.waited_ms, outcome=ready.outcome, audio=ready.audio, mic=ready.mic
        )
        if ready
        else None,
        closing=PlaybackClosing(offset_ms=closing.offset_ms, trigger=closing.payload.trigger)
        if closing
        else None,
        tts=PlaybackTTS(
            replies=len(tts),
            first_audio_ms_p50=_percentile(first, 0.5),
            first_audio_ms_p95=_percentile(first, 0.95),
            audio_ms=sum(p.audio_ms for p in tts),
            interrupted=sum(p.interrupted for p in tts),
        ),
        interruptions=PlaybackInterruptions(
            count=len(interruptions), resumed=sum(p.resumed for p in interruptions)
        ),
        client=PlaybackClient(
            windows=len(windows),
            packet_loss_pct=100 * lost / (received + lost) if received + lost else None,
            jitter_ms_max=max(jitter) if jitter else None,
            concealed_pct=100 * concealed / total_samples if total_samples else None,
            audio_context_not_running=sum(
                e.payload.audio_context is not None and e.payload.audio_context != "running"
                for e in windows
            ),
            cannot_playback=sum(e.payload.can_playback is False for e in windows),
        ),
        windows=[
            PlaybackWindow(
                offset_ms=e.offset_ms,
                packets_received=e.payload.packets_received,
                packets_lost=e.payload.packets_lost,
                jitter_ms=e.payload.jitter_ms,
                jitter_buffer_ms=e.payload.jitter_buffer_ms,
                samples_received=e.payload.samples_received,
                concealed_samples=e.payload.concealed_samples,
                concealment_events=e.payload.concealment_events,
                inserted_samples=e.payload.inserted_samples,
                removed_samples=e.payload.removed_samples,
                rtt_ms=e.payload.rtt_ms,
                audio_context=e.payload.audio_context,
                can_playback=e.payload.can_playback,
            )
            for e in windows
        ]
        if include_windows
        else None,
    )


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
    playback: PlaybackSummary | None = None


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
            return DiagnosticEvent(
                type=event.type, connection_state=p.state, away_ms=p.away_ms, **base
            )
        case UserRequestEvent(payload=p):
            return DiagnosticEvent(type=event.type, request_kind=p.kind, **base)
        case AgentTurnEvent(payload=p):
            return DiagnosticEvent(
                type=event.type,
                interrupted=p.interrupted,
                started_ms=p.started_ms,
                spoken_chars=len(p.text),
                truncated_chars=p.truncated_chars,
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
    include_playback_windows: bool = False,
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
        playback=_playback(ordered, include_playback_windows),
    )


async def load_diagnostics(
    session: SessionRecord,
    events: SessionEventLog,
    reports: ReportRepository,
    *,
    include_transcript: bool,
    include_playback_windows: bool = False,
) -> SessionDiagnostics:
    """Read the log and report status of any user's session; an unreadable log is reported."""
    try:
        stored: list[StoredEvent] | None = await events.read(session.id)
    except (OSError, ValueError):
        stored = None
    report = await reports.get(session.user_id, session.id)
    return build_diagnostics(
        session,
        stored,
        report.status if report else None,
        include_transcript=include_transcript,
        include_playback_windows=include_playback_windows,
    )
