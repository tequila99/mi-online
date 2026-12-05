import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from mockint.domain.events import (
    SessionEndedEvent,
    SessionEvent,
    SessionStartedEvent,
    TelemetryEvent,
    UnknownEvent,
    parse_event,
)
from mockint.domain.session import SessionConfig

FIXTURE = Path(__file__).parent / "fixtures" / "session_events.jsonl"


def _raw_events() -> list[dict[str, Any]]:
    return [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]


def _raw(event_type: str) -> dict[str, Any]:
    return next(e for e in _raw_events() if e["type"] == event_type)


def test_fixture_parses_fully_and_keeps_order() -> None:
    events = [parse_event(raw) for raw in _raw_events()]
    assert [e.seq for e in events] == list(range(len(events)))
    assert sum(isinstance(e, UnknownEvent) for e in events) == 1


def test_parse_accepts_json_text() -> None:
    raw = _raw("session_ended")
    assert parse_event(json.dumps(raw)) == parse_event(raw)


def test_every_known_type_round_trips() -> None:
    adapter: TypeAdapter[SessionEvent] = TypeAdapter(SessionEvent)
    known = [
        e
        for e in map(parse_event, _raw_events())
        if not isinstance(e, (UnknownEvent, TelemetryEvent))
    ]
    assert len({e.type for e in known}) == 8
    for event in known:
        assert adapter.validate_json(adapter.dump_json(event)) == event


def test_unknown_type_is_kept_raw() -> None:
    event = parse_event(_raw("emotion_detected"))
    assert isinstance(event, UnknownEvent)
    assert event.payload == {"label": "nervous"}


def test_extra_fields_are_ignored() -> None:
    event = parse_event(_raw("session_ended"))
    assert isinstance(event, SessionEndedEvent)
    assert event.payload.reason == "timer"


def test_newer_nested_fields_and_values_are_tolerated() -> None:
    """A reader must not fail on what newer code adds inside nested objects (R6)."""
    started = _raw("session_started")
    started["payload"]["config"].update(duration_min=60, tech_level="principal", voice="calm")
    turn = _raw("user_turn")
    turn["payload"]["words"][0]["speaker"] = "candidate"

    event = parse_event(started)
    assert isinstance(event, SessionStartedEvent)
    assert event.payload.config.duration_min == 60
    parse_event(turn)


def test_snapshot_matches_strict_config() -> None:
    event = parse_event(_raw("session_started"))
    assert isinstance(event, SessionStartedEvent)
    config = SessionConfig.model_validate(event.payload.config.model_dump())
    assert config.snapshot() == event.payload.config


@pytest.mark.parametrize(
    ("event_type", "mutate"),
    [
        pytest.param("user_turn", lambda p: p.update(started_ms=-1), id="negative-start"),
        pytest.param("user_turn", lambda p: p.update(ended_ms=100), id="end-before-start"),
        pytest.param(
            "user_turn", lambda p: p["words"][0].update(start_ms=0), id="word-outside-turn"
        ),
        pytest.param("session_ended", lambda p: p.update(reason="boom"), id="bad-literal"),
    ],
)
def test_known_type_with_bad_payload_is_an_error(event_type: str, mutate: Any) -> None:
    raw = _raw(event_type)
    mutate(raw["payload"])
    with pytest.raises(ValidationError):
        parse_event(raw)


def test_corrupt_records_raise_value_error() -> None:
    no_type = _raw("session_ended")
    del no_type["type"]
    with pytest.raises(ValueError, match="type"):
        parse_event(no_type)
    with pytest.raises(ValueError, match="Expecting"):
        parse_event("{not json")


def test_naive_datetime_is_rejected() -> None:
    raw = _raw("session_started")
    raw["ts"] = "2026-11-16T10:00:00"
    with pytest.raises(ValidationError):
        parse_event(raw)


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("interview_closing", {"trigger": "reply_interrupted"}),
        (
            "client_ready",
            {"waited_ms": 25, "outcome": "ready", "audio": "running", "mic": "denied"},
        ),
    ],
)
async def test_internal_telemetry_round_trip_and_old_reader(
    tmp_path: Path, kind: str, payload: dict[str, Any]
) -> None:
    from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
    from mockint.domain.events import RecordedEvent

    raw = _raw("session_ended")
    raw.update(type=kind, payload=payload)
    event = parse_event(raw)
    assert isinstance(event, TelemetryEvent)
    adapter: TypeAdapter[RecordedEvent] = TypeAdapter(RecordedEvent)
    assert parse_event(adapter.dump_json(event)) == event
    assert UnknownEvent.model_validate(raw).payload == raw["payload"]
    with pytest.raises(ValidationError, match="union_tag_invalid"):
        TypeAdapter(SessionEvent).validate_python(raw)
    log = JsonlSessionEventLog(tmp_path)
    await log.append(event)
    assert await log.read(event.session_id) == [event]


def test_invalid_telemetry_is_not_silently_unknown() -> None:
    raw = _raw("session_ended")
    raw.update(type="interview_closing", payload={"trigger": "anything"})
    with pytest.raises(ValidationError):
        parse_event(raw)


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("interview_closing", {"trigger": "farewell_reply"}),
        ("client_ready", {"waited_ms": 25, "outcome": "ready"}),
    ],
)
async def test_telemetry_stays_out_of_public_events_and_diagnostic_timeline(
    kind: str, payload: dict[str, Any]
) -> None:
    from types import SimpleNamespace

    from mockint.api.routes.sessions import list_session_events
    from mockint.application.diagnostics import build_diagnostics
    from mockint.domain.records import SessionRecord, SessionStatus

    raw = _raw("session_ended")
    public = parse_event(raw)
    raw.update(type=kind, payload=payload)
    telemetry = parse_event(raw)
    stored = [public, telemetry]

    async def events(_user_id: object, _session_id: object) -> object:
        return stored

    services: Any = SimpleNamespace(session_service=SimpleNamespace(events=events))
    assert await list_session_events(public.session_id, services, public.id) == [public]
    started = parse_event(_raw("session_started"))
    assert isinstance(started, SessionStartedEvent)
    record = SessionRecord(
        id=public.session_id,
        user_id=started.payload.user_id,
        config=started.payload.config,
        status=SessionStatus.COMPLETED,
        created_at=started.ts,
    )
    diagnostics = build_diagnostics(record, stored, None, include_transcript=False)
    assert [event.type for event in diagnostics.events] == ["session_ended"]
