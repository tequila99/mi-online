import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import PostgresUserRepository
from mockint.domain.common import utc_now
from mockint.domain.records import JobStatus
from mockint.ports import JobQueue

_queue: type[JobQueue] = PostgresJobQueue
USER = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
KIND = "evaluate_session"


@pytest.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    factory = create_session_factory(engine)
    await PostgresUserRepository(factory).ensure(USER)
    return factory


@pytest.fixture
def queue(factory: async_sessionmaker[AsyncSession]) -> PostgresJobQueue:
    return PostgresJobQueue(factory)


async def test_enqueue_claim_complete(queue: PostgresJobQueue) -> None:
    job = await queue.enqueue(USER, KIND, {"session_id": "s1"})
    assert job.status is JobStatus.PENDING
    assert job.attempts == 0

    claimed = await queue.claim([KIND], lease_s=60)
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status is JobStatus.RUNNING
    assert claimed.attempts == 1
    assert claimed.payload == {"session_id": "s1"}

    assert await queue.claim([KIND], lease_s=60) is None  # leased, not claimable again
    await queue.complete(job.id)
    assert await queue.claim([KIND], lease_s=60) is None


async def test_claim_filters_by_kind_and_run_after(queue: PostgresJobQueue) -> None:
    await queue.enqueue(USER, "other", {})
    await queue.enqueue(USER, KIND, {}, run_after=utc_now() + timedelta(hours=1))
    assert await queue.claim([KIND], lease_s=60) is None


async def test_oldest_due_job_first(queue: PostgresJobQueue) -> None:
    now = utc_now()
    late = await queue.enqueue(USER, KIND, {"n": 2}, run_after=now - timedelta(seconds=1))
    early = await queue.enqueue(USER, KIND, {"n": 1}, run_after=now - timedelta(minutes=5))
    first = await queue.claim([KIND], lease_s=60)
    second = await queue.claim([KIND], lease_s=60)
    assert first
    assert second
    assert (first.id, second.id) == (early.id, late.id)


async def test_dedupe_key_blocks_only_live_jobs(queue: PostgresJobQueue) -> None:
    first = await queue.enqueue(USER, KIND, {}, dedupe_key="evaluate:s1")
    again = await queue.enqueue(USER, KIND, {}, dedupe_key="evaluate:s1")
    assert again.id == first.id

    await queue.claim([KIND], lease_s=60)
    assert (await queue.enqueue(USER, KIND, {}, dedupe_key="evaluate:s1")).id == first.id

    await queue.complete(first.id)
    rerun = await queue.enqueue(USER, KIND, {}, dedupe_key="evaluate:s1")
    assert rerun.id != first.id

    # Jobs without a key never collide.
    a = await queue.enqueue(USER, KIND, {})
    b = await queue.enqueue(USER, KIND, {})
    assert a.id != b.id


async def test_fail_retries_then_gives_up(queue: PostgresJobQueue) -> None:
    job = await queue.enqueue(USER, KIND, {})
    claimed = await queue.claim([KIND], lease_s=60)
    assert claimed
    await queue.fail(job.id, "boom", retry_in_s=3600)
    assert await queue.claim([KIND], lease_s=60) is None  # backing off

    retry = await queue.enqueue(USER, KIND, {})
    c = await queue.claim([KIND], lease_s=60)
    assert c is not None
    assert c.id == retry.id
    await queue.fail(retry.id, "fatal", retry_in_s=None)
    assert await queue.claim([KIND], lease_s=60) is None


async def test_expired_lease_is_reclaimed(queue: PostgresJobQueue, engine: AsyncEngine) -> None:
    job = await queue.enqueue(USER, KIND, {})
    first = await queue.claim([KIND], lease_s=60)
    assert first
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE job SET locked_until = now() - interval '1 second'"))
    again = await queue.claim([KIND], lease_s=60)
    assert again is not None
    assert (again.id, again.attempts) == (job.id, 2)


async def test_parallel_workers_never_share_a_job(queue: PostgresJobQueue) -> None:
    jobs = [await queue.enqueue(USER, KIND, {"n": i}) for i in range(8)]
    claims = await asyncio.gather(*(queue.claim([KIND], lease_s=60) for _ in range(12)))
    got = [c.id for c in claims if c is not None]
    assert sorted(got) == sorted(j.id for j in jobs)
    assert len(set(got)) == len(got) == 8
