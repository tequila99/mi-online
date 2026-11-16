import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.domain.events import SessionEndedEvent, SessionEndedPayload, UnknownEvent
from mockint.ports import SessionEventLog

SESSION = UUID("5f1d2c3b-0000-4000-8000-0000000000aa")


def _event(seq: int) -> SessionEndedEvent:
    return SessionEndedEvent(
        id=uuid4(),
        session_id=SESSION,
        seq=seq,
        ts=datetime(2026, 11, 16, tzinfo=UTC),
        offset_ms=seq,
        payload=SessionEndedPayload(reason="timer"),
    )


async def test_append_read_and_max_seq(tmp_path: Path) -> None:
    log: SessionEventLog = JsonlSessionEventLog(tmp_path)
    assert await log.max_seq(SESSION) is None
    assert await log.read(SESSION) == []
    await log.append(_event(0))
    await log.append(_event(1))
    assert [e.seq for e in await log.read(SESSION)] == [0, 1]
    assert await log.max_seq(SESSION) == 1
    # a fresh instance recovers max_seq from disk
    assert await JsonlSessionEventLog(tmp_path).max_seq(SESSION) == 1


async def test_seq_must_grow(tmp_path: Path) -> None:
    log = JsonlSessionEventLog(tmp_path)
    await log.append(_event(3))
    with pytest.raises(ValueError, match="not after"):
        await log.append(_event(3))


async def test_torn_last_line_is_skipped(tmp_path: Path) -> None:
    log = JsonlSessionEventLog(tmp_path)
    await log.append(_event(0))
    with log.path(SESSION).open("ab") as fh:
        fh.write(b'{"id": "trunc')
    assert [e.seq for e in await JsonlSessionEventLog(tmp_path).read(SESSION)] == [0]


async def test_append_after_torn_line_keeps_log_readable(tmp_path: Path) -> None:
    log = JsonlSessionEventLog(tmp_path)
    await log.append(_event(0))
    with log.path(SESSION).open("ab") as fh:
        fh.write(b'{"id": "trunc')
    resumed = JsonlSessionEventLog(tmp_path)
    await resumed.append(_event(1))
    assert [e.seq for e in await JsonlSessionEventLog(tmp_path).read(SESSION)] == [0, 1]


async def test_corrupt_middle_line_raises(tmp_path: Path) -> None:
    log = JsonlSessionEventLog(tmp_path)
    path = log.path(SESSION)
    path.parent.mkdir(parents=True)
    good = _event(1).model_dump_json()
    path.write_text(f'{{"broken": \n{good}\n')
    with pytest.raises(ValueError, match=r"Invalid JSON|Expecting"):
        await log.read(SESSION)


async def test_unknown_events_survive(tmp_path: Path) -> None:
    log = JsonlSessionEventLog(tmp_path)
    raw = json.loads(_event(0).model_dump_json()) | {"type": "future_event", "payload": {"x": 1}}
    log.path(SESSION).parent.mkdir(parents=True)
    log.path(SESSION).write_text(json.dumps(raw) + "\n")
    (event,) = await log.read(SESSION)
    assert isinstance(event, UnknownEvent)
