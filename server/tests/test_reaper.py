import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import (
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresUserRepository,
)
from mockint.application.evaluation.service import EVALUATE_JOB
from mockint.application.reaper import END_REASON, StaleSessionReaper
from mockint.domain.records import ReportStatus, SessionStatus
from mockint.domain.session import SessionConfig
from tests.test_evaluation import FIXTURE, fixture_events

USER = UUID("00000000-0000-4000-8000-0000000000aa")
OLD_SESSION = "5f1d2c3b-0000-4000-8000-0000000000aa"
CONFIG = SessionConfig(
    scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
).snapshot()
STALE_S = 900.0
RESERVATION_TTL_S = 4500.0
LAST_EVENT = max(e.ts for e in fixture_events())


@dataclasses.dataclass
class Env:
    sessions: PostgresSessionRepository
    reports: PostgresReportRepository
    jobs: PostgresJobQueue
    log_root: Path
    reaper: StaleSessionReaper
    clock: list[datetime]  # one-element list holding "now"

    async def active_session(self, *, with_log: bool = True) -> UUID:
        record = await self.sessions.create(USER, CONFIG)
        await self.sessions.set_status(USER, record.id, SessionStatus.ACTIVE)
        if with_log:
            raw = FIXTURE.read_text().replace(OLD_SESSION, str(record.id))
            folder = self.log_root / str(record.id)
            folder.mkdir(parents=True)
            (folder / "events.jsonl").write_text(raw)
        return record.id

    def idle_for(self, seconds: float) -> None:
        self.clock[0] = LAST_EVENT + timedelta(seconds=seconds)


@pytest.fixture
async def env(engine: AsyncEngine, tmp_path: Path) -> Env:
    db = create_session_factory(engine)
    await PostgresUserRepository(db).ensure(USER)
    sessions = PostgresSessionRepository(db)
    reports = PostgresReportRepository(db)
    jobs = PostgresJobQueue(db)
    clock = [LAST_EVENT]
    reaper = StaleSessionReaper(
        sessions=sessions,
        events=JsonlSessionEventLog(tmp_path),
        reports=reports,
        jobs=jobs,
        stale_after_s=STALE_S,
        reservation_ttl_s=RESERVATION_TTL_S,
        now=lambda: clock[0],
    )
    return Env(sessions, reports, jobs, tmp_path, reaper, clock)


async def test_silent_active_session_is_interrupted_and_queued_for_evaluation(env: Env) -> None:
    sid = await env.active_session()
    env.idle_for(STALE_S + 1)

    assert await env.reaper.run_once() == [sid]

    record = await env.sessions.get(USER, sid)
    assert record is not None
    assert record.status is SessionStatus.INTERRUPTED
    assert record.end_reason == END_REASON
    assert record.ended_at == datetime(2026, 11, 16, 10, 0, 14, tzinfo=UTC)
    report = await env.reports.get(USER, sid)
    assert report is not None
    assert report.status is ReportStatus.PENDING
    job = await env.jobs.claim([EVALUATE_JOB], lease_s=60)
    assert job is not None
    assert job.payload == {"session_id": str(sid)}


async def test_recently_active_session_is_left_alone(env: Env) -> None:
    sid = await env.active_session()
    env.idle_for(STALE_S - 60)
    assert await env.reaper.run_once() == []
    record = await env.sessions.get(USER, sid)
    assert record is not None
    assert record.status is SessionStatus.ACTIVE
    assert await env.jobs.claim([EVALUATE_JOB], lease_s=60) is None


async def test_session_that_never_logged_is_judged_by_its_start_time(env: Env) -> None:
    sid = await env.active_session(with_log=False)
    record = await env.sessions.get(USER, sid)
    assert record is not None
    assert record.started_at is not None
    env.clock[0] = record.started_at + timedelta(seconds=STALE_S - 1)
    assert await env.reaper.run_once() == []
    env.clock[0] = record.started_at + timedelta(seconds=STALE_S + 1)
    assert await env.reaper.run_once() == [sid]


async def test_only_active_sessions_are_candidates(env: Env) -> None:
    created = await env.sessions.create(USER, CONFIG)  # never started
    done = await env.sessions.create(USER, CONFIG)
    await env.sessions.set_status(USER, done.id, SessionStatus.COMPLETED, end_reason="timer")
    env.clock[0] = LAST_EVENT + timedelta(days=1)

    assert await env.reaper.run_once() == []
    after = await env.sessions.get(USER, created.id)
    assert after is not None
    assert after.status is SessionStatus.CREATED


async def test_unused_reservation_is_released_after_its_ttl(env: Env) -> None:
    record = await env.sessions.create(USER, CONFIG)
    reserved = await env.sessions.reserve(USER, record.id, None)
    assert reserved is not None
    assert reserved.reserved_at is not None

    env.clock[0] = reserved.reserved_at + timedelta(seconds=RESERVATION_TTL_S - 60)
    await env.reaper.run_once()
    kept = await env.sessions.get(USER, record.id)
    assert kept is not None
    assert kept.reserved_at == reserved.reserved_at

    env.clock[0] = reserved.reserved_at + timedelta(seconds=RESERVATION_TTL_S + 1)
    assert await env.reaper.run_once() == []
    released = await env.sessions.get(USER, record.id)
    assert released is not None
    assert released.reserved_at is None
    assert released.status is SessionStatus.CREATED


async def test_second_pass_does_not_requeue(env: Env) -> None:
    await env.active_session()
    env.idle_for(STALE_S + 1)
    assert len(await env.reaper.run_once()) == 1
    assert await env.reaper.run_once() == []
