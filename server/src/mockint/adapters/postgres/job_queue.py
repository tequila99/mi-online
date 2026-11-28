import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mockint.adapters.postgres import tables as t
from mockint.domain.common import utc_now
from mockint.domain.records import JobRecord, JobStatus

type Factory = async_sessionmaker[AsyncSession]


class PostgresJobQueue:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def enqueue(
        self,
        user_id: UUID,
        kind: str,
        payload: dict[str, Any],
        *,
        dedupe_key: str | None = None,
        run_after: datetime | None = None,
    ) -> JobRecord:
        now = utc_now()
        async with self._factory.begin() as db:
            row_id = uuid.uuid4()
            inserted = await db.scalar(
                insert(t.JobRow)
                .values(
                    id=row_id,
                    user_id=user_id,
                    kind=kind,
                    payload=payload,
                    dedupe_key=dedupe_key,
                    status=JobStatus.PENDING,
                    attempts=0,
                    run_after=run_after or now,
                    created_at=now,
                )
                .on_conflict_do_nothing()
                .returning(t.JobRow.id)
            )
            if inserted is None:  # a live job with this dedupe key exists
                existing = await db.scalar(
                    select(t.JobRow).where(
                        t.JobRow.dedupe_key == dedupe_key,
                        t.JobRow.status.in_((JobStatus.PENDING, JobStatus.RUNNING)),
                    )
                )
                assert existing is not None
                return _job(existing)
            return _job(await db.get_one(t.JobRow, row_id))

    async def claim(self, kinds: Sequence[str], *, lease_s: float) -> JobRecord | None:
        now = utc_now()
        async with self._factory.begin() as db:
            row = await db.scalar(
                select(t.JobRow)
                .where(
                    t.JobRow.kind.in_(kinds),
                    t.JobRow.deleted_at.is_(None),
                    or_(
                        (t.JobRow.status == JobStatus.PENDING) & (t.JobRow.run_after <= now),
                        (t.JobRow.status == JobStatus.RUNNING) & (t.JobRow.locked_until < now),
                    ),
                )
                .order_by(t.JobRow.run_after, t.JobRow.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            row.status = JobStatus.RUNNING
            row.attempts += 1
            row.locked_until = now + timedelta(seconds=lease_s)
            await db.flush()
            return _job(row)

    async def complete(self, job_id: UUID) -> None:
        async with self._factory.begin() as db:
            row = await db.get(t.JobRow, job_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return
            row.status = JobStatus.DONE
            row.locked_until = None

    async def fail(self, job_id: UUID, error: str, *, retry_in_s: float | None) -> None:
        async with self._factory.begin() as db:
            row = await db.get(t.JobRow, job_id, with_for_update=True)
            if row is None or row.deleted_at is not None:
                return
            row.last_error = error[:2000]
            row.locked_until = None
            if retry_in_s is None:
                row.status = JobStatus.FAILED
            else:
                row.status = JobStatus.PENDING
                row.run_after = utc_now() + timedelta(seconds=retry_in_s)


def _job(r: t.JobRow) -> JobRecord:
    return JobRecord.model_validate(r, from_attributes=True)
