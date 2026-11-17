"""Evaluation over a real Postgres: service, worker retries, request endpoint (plan S6)."""

import dataclasses
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import (
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresUserRepository,
)
from mockint.api.app import build_app
from mockint.application.evaluation.evaluator import Evaluator
from mockint.application.evaluation.prompts import (
    LANGUAGE_PROMPT_VERSION,
    TECHNICAL_PROMPT_VERSION,
)
from mockint.application.evaluation.service import (
    EVALUATE_JOB,
    EvaluationService,
    request_evaluation,
)
from mockint.application.jobs import JobWorker, PermanentJobError
from mockint.bootstrap.api_app import build_services
from mockint.config import Settings
from mockint.domain.records import JobRecord, JobStatus, ReportStatus
from mockint.domain.session import SessionConfig
from tests.test_evaluation import FIXTURE, TECH, FakeLLM, _language

USER = UUID("00000000-0000-4000-8000-0000000000aa")
OLD_SESSION = "5f1d2c3b-0000-4000-8000-0000000000aa"
CONFIG = SessionConfig(
    scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
).snapshot()


@dataclasses.dataclass
class Env:
    db: async_sessionmaker[AsyncSession]
    sessions: PostgresSessionRepository
    reports: PostgresReportRepository
    levels: PostgresLevelHistoryRepository
    jobs: PostgresJobQueue
    events: JsonlSessionEventLog
    log_root: Path
    llm: FakeLLM
    service: EvaluationService

    async def new_session(self, *, with_log: bool = True) -> UUID:
        record = await self.sessions.create(USER, CONFIG)
        if with_log:
            self.write_log(record.id)
        return record.id

    def write_log(self, session_id: UUID) -> None:
        raw = FIXTURE.read_text().replace(OLD_SESSION, str(session_id))
        raw = raw.replace("00000000-0000-4000-8000-000000000001", str(USER))
        folder = self.log_root / str(session_id)
        folder.mkdir(parents=True)
        (folder / "events.jsonl").write_text(raw)


@pytest.fixture
async def env(engine: AsyncEngine, tmp_path: Path) -> Env:
    db = create_session_factory(engine)
    await PostgresUserRepository(db).ensure(USER)
    sessions = PostgresSessionRepository(db)
    reports = PostgresReportRepository(db)
    levels = PostgresLevelHistoryRepository(db)
    events = JsonlSessionEventLog(tmp_path)
    llm = FakeLLM(_language(), TECH)
    service = EvaluationService(
        sessions=sessions,
        events=events,
        reports=reports,
        levels=levels,
        evaluator=Evaluator(llm, language_model="l", technical_model="t"),
    )
    return Env(db, sessions, reports, levels, PostgresJobQueue(db), events, tmp_path, llm, service)


async def test_run_stores_a_ready_report_and_levels(env: Env) -> None:
    sid = await env.new_session()
    report = await env.service.run(USER, sid)
    assert report is not None

    record = await env.reports.get(USER, sid)
    assert record is not None
    assert record.status is ReportStatus.READY
    assert not record.partial
    version = await env.reports.latest_version(USER, sid)
    assert version is not None
    assert version.prompt_version == f"{LANGUAGE_PROMPT_VERSION}+{TECHNICAL_PROMPT_VERSION}"
    assert version.body["language"]["cefr"] == "B1"

    history = await env.levels.list_for_user(USER)
    assert {(h.kind, h.subject, h.value) for h in history} == {
        ("language", "cefr", "B1"),
        ("technical", "postgres", "7"),
    }


async def test_rerun_adds_a_version_and_replaces_levels(env: Env) -> None:
    sid = await env.new_session()
    await env.service.run(USER, sid)
    await env.service.run(USER, sid)
    assert [v.version for v in await env.reports.versions(USER, sid)] == [1, 2]
    assert len(await env.levels.list_for_user(USER)) == 2  # not 4


async def test_second_session_is_compared_with_the_first(env: Env) -> None:
    first = await env.new_session()
    await env.service.run(USER, first)
    second = await env.new_session()
    report = await env.service.run(USER, second)

    assert report is not None
    assert report.progress is not None
    assert report.progress.sessions_compared == 1
    assert report.progress.cefr_change == "same"
    assert [(t.topic, t.previous_score) for t in report.progress.topics] == [("postgres", 7)]


async def test_session_without_answers_fails_the_report(env: Env) -> None:
    sid = await env.new_session(with_log=False)
    env.write_log(sid)
    path = env.log_root / str(sid) / "events.jsonl"
    path.write_text(
        "\n".join(
            line for line in path.read_text().splitlines() if '"type":"user_turn"' not in line
        )
    )
    assert await env.service.run(USER, sid) is None
    record = await env.reports.get(USER, sid)
    assert record is not None
    assert record.status is ReportStatus.FAILED
    assert await env.reports.latest_version(USER, sid) is None
    assert env.llm.calls == []


async def test_session_without_any_log_fails_the_report_without_retries(env: Env) -> None:
    sid = await env.new_session(with_log=False)  # the agent died before logging anything
    assert await env.service.run(USER, sid) is None
    record = await env.reports.get(USER, sid)
    assert record is not None
    assert record.status is ReportStatus.FAILED
    assert record.partial
    assert env.llm.calls == []


async def test_unknown_session_is_an_error(env: Env) -> None:
    with pytest.raises(LookupError):
        await env.service.run(USER, uuid.uuid4())


async def test_request_evaluation_queues_one_job(env: Env) -> None:
    sid = await env.new_session()
    kwargs = {"jobs": env.jobs, "reports": env.reports, "sessions": env.sessions}
    first = await request_evaluation(user_id=USER, session_id=sid, **kwargs)  # type: ignore[arg-type]
    await request_evaluation(user_id=USER, session_id=sid, **kwargs)  # type: ignore[arg-type]
    assert first is not None
    assert first.status is ReportStatus.PENDING

    claimed = await env.jobs.claim([EVALUATE_JOB], lease_s=60)
    assert claimed is not None
    assert claimed.payload == {"session_id": str(sid)}
    assert await env.jobs.claim([EVALUATE_JOB], lease_s=60) is None  # only one was queued

    missing = await request_evaluation(user_id=USER, session_id=uuid.uuid4(), **kwargs)  # type: ignore[arg-type]
    assert missing is None


def _worker(
    env: Env,
    handler: object,
    hook_calls: list[UUID],
    *,
    max_attempts: int = 3,
    backoff_s: float = 0.0,
) -> JobWorker:
    async def give_up(job: JobRecord) -> None:
        hook_calls.append(job.id)

    return JobWorker(
        env.jobs,
        {EVALUATE_JOB: handler},  # type: ignore[dict-item]
        on_give_up={EVALUATE_JOB: give_up},
        max_attempts=max_attempts,
        backoff_s=backoff_s,
    )


async def test_worker_completes_a_job(env: Env) -> None:
    seen: list[UUID] = []

    async def handler(job: JobRecord) -> None:
        seen.append(job.id)

    job = await env.jobs.enqueue(USER, EVALUATE_JOB, {})
    worker = _worker(env, handler, [])
    assert await worker.run_once() is True
    assert seen == [job.id]
    assert await worker.run_once() is False  # queue is empty now


async def _status(env: Env, job_id: UUID) -> str:
    from sqlalchemy import text

    async with env.db() as db:
        row = await db.execute(text("SELECT status FROM job WHERE id = :id"), {"id": job_id})
        return str(row.scalar_one())


async def test_worker_retries_with_backoff_then_gives_up(env: Env) -> None:
    async def failing(job: JobRecord) -> None:
        raise RuntimeError("llm down")

    hook: list[UUID] = []
    job = await env.jobs.enqueue(USER, EVALUATE_JOB, {})
    worker = _worker(env, failing, hook, max_attempts=2, backoff_s=0.0)

    await worker.run_once()
    assert await _status(env, job.id) == JobStatus.PENDING  # scheduled for a retry
    assert hook == []

    await worker.run_once()
    assert await _status(env, job.id) == JobStatus.FAILED
    assert hook == [job.id]
    assert await worker.run_once() is False


async def test_permanent_error_skips_retries(env: Env) -> None:
    async def hopeless(job: JobRecord) -> None:
        raise PermanentJobError("no such session")

    hook: list[UUID] = []
    job = await env.jobs.enqueue(USER, EVALUATE_JOB, {})
    await _worker(env, hopeless, hook, max_attempts=5).run_once()
    assert await _status(env, job.id) == JobStatus.FAILED
    assert hook == [job.id]


@pytest.fixture
async def http(env: Env, migrated_url: str, tmp_path: Path) -> AsyncIterator[httpx2.AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=migrated_url,
        blob_root=tmp_path,
        livekit_api_secret=SecretStr("s" * 40),
        allow_unauthenticated=True,
    )
    app = build_app(build_services(settings), version="test")
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        yield client


async def test_evaluate_endpoint(env: Env, http: httpx2.AsyncClient) -> None:
    body = {
        "config": {
            "scope": ["postgres"],
            "tech_level": "senior",
            "language_level": "B2",
            "duration_min": 15,
        }
    }
    sid = (await http.post("/api/sessions", json=body)).json()["session_id"]

    resp = await http.post(f"/api/reports/{sid}/evaluate")
    assert resp.status_code == 202
    assert resp.json() == {"session_id": sid, "status": "pending"}
    await http.post(f"/api/reports/{sid}/evaluate")  # joins the queued job

    job = await env.jobs.claim([EVALUATE_JOB], lease_s=60)
    assert job is not None
    assert job.payload == {"session_id": sid}
    assert await env.jobs.claim([EVALUATE_JOB], lease_s=60) is None

    assert (await http.post(f"/api/reports/{uuid.uuid4()}/evaluate")).status_code == 404
