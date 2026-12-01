"""Background worker: evaluates finished sessions from the job queue (plan S6).

uv run --project server mockint-worker
"""

import asyncio
import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.housekeeping import PostgresHousekeepingRepository
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import (
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
)
from mockint.application.evaluation.evaluator import Evaluator
from mockint.application.evaluation.service import EVALUATE_JOB, EvaluationService
from mockint.application.housekeeping import Housekeeper
from mockint.application.jobs import JobWorker, PermanentJobError
from mockint.application.reaper import StaleSessionReaper
from mockint.bootstrap.llm import build_chat_llm
from mockint.config import Settings
from mockint.domain.records import JobRecord, ReportStatus

log = logging.getLogger("mockint.worker")


def build_reaper(settings: Settings, db: async_sessionmaker[AsyncSession]) -> StaleSessionReaper:
    return StaleSessionReaper(
        sessions=PostgresSessionRepository(db),
        events=JsonlSessionEventLog(settings.blob_root / "sessions"),
        reports=PostgresReportRepository(db),
        jobs=PostgresJobQueue(db),
        stale_after_s=settings.session_stale_s,
        # Past the last token's lifetime plus the time an agent needs to report the start.
        reservation_ttl_s=settings.livekit_token_ttl_s + settings.session_stale_s,
    )


async def reap_forever(reaper: StaleSessionReaper, *, interval_s: float) -> None:
    while True:
        try:
            await reaper.run_once()
        except Exception:  # keep the loop alive: the database may be briefly unreachable
            log.exception("reaper pass failed")
        await asyncio.sleep(interval_s)


async def housekeeping_forever(housekeeper: Housekeeper, *, interval_s: float) -> None:
    while True:
        try:
            await housekeeper.run_once()
        except Exception:
            log.exception("housekeeping pass failed")
        await asyncio.sleep(interval_s)


def build_worker(settings: Settings, db: async_sessionmaker[AsyncSession]) -> JobWorker:
    reports = PostgresReportRepository(db)
    service = EvaluationService(
        sessions=PostgresSessionRepository(db),
        events=JsonlSessionEventLog(settings.blob_root / "sessions"),
        reports=reports,
        levels=PostgresLevelHistoryRepository(db),
        evaluator=Evaluator(
            build_chat_llm(settings, reasoning_effort=settings.evaluator_language_effort),
            language_model=settings.evaluator_language_model,
            technical_model=settings.evaluator_technical_model,
            technical_llm=build_chat_llm(settings),
        ),
    )

    def _ids(job: JobRecord) -> tuple[UUID, UUID]:
        return job.user_id, UUID(job.payload["session_id"])

    async def evaluate(job: JobRecord) -> None:
        user_id, session_id = _ids(job)
        try:
            await service.run(user_id, session_id)
        except LookupError as exc:  # no such session: retrying cannot help
            raise PermanentJobError(str(exc)) from exc

    async def mark_failed(job: JobRecord) -> None:
        user_id, session_id = _ids(job)
        await reports.set_status(user_id, session_id, ReportStatus.FAILED)

    return JobWorker(
        PostgresJobQueue(db),
        {EVALUATE_JOB: evaluate},
        on_give_up={EVALUATE_JOB: mark_failed},
        lease_s=settings.job_lease_s,
        max_attempts=settings.job_max_attempts,
        backoff_s=settings.job_backoff_s,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    asyncio.run(_run(Settings()))


async def _run(settings: Settings) -> None:
    db = create_session_factory(create_engine(settings.database_url))
    log.info("worker started")
    await asyncio.gather(
        build_worker(settings, db).run_forever(poll_s=settings.job_poll_s),
        housekeeping_forever(
            Housekeeper(PostgresHousekeepingRepository(db)),
            interval_s=settings.housekeeping_interval_s,
        ),
        reap_forever(build_reaper(settings, db), interval_s=settings.reap_interval_s),
    )


if __name__ == "__main__":
    main()
