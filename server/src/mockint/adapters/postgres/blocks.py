from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, and_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mockint.adapters.postgres.tables import AdminAuditRow, UserBlockRow, UserRow
from mockint.domain.admin import AdminMutationError
from mockint.domain.blocks import AlreadyBlockedError, BlockSnapshot, UserBlock, UserBlockedError
from mockint.domain.common import utc_now
from mockint.ports.admin_audit import AdminAuditEntry
from mockint.ports.repositories import Keyset

type Factory = async_sessionmaker[AsyncSession]


def in_force(now: datetime) -> ColumnElement[bool]:
    return and_(
        UserBlockRow.lifted_at.is_(None),
        or_(UserBlockRow.expires_at.is_(None), UserBlockRow.expires_at > now),
    )


async def active_row(db: AsyncSession, user_id: UUID, now: datetime) -> UserBlockRow | None:
    return await db.scalar(
        select(UserBlockRow)
        .where(UserBlockRow.user_id == user_id, in_force(now))
        .order_by(UserBlockRow.created_at.desc(), UserBlockRow.id.desc())
        .limit(1)
    )


async def ensure_not_blocked(db: AsyncSession, user_id: UUID, now: datetime) -> None:
    row = await active_row(db, user_id, now)
    if row:
        raise UserBlockedError(row.public_reason, row.expires_at)


def audit_state(block: UserBlock) -> dict[str, object]:
    # Never copy internal comments to the general audit stream.
    return block.model_dump(mode="json", exclude={"internal_note", "lift_note"})


def audit_row(
    entry: AdminAuditEntry, now: datetime, before: UserBlock | None, after: UserBlock
) -> AdminAuditRow:
    return AdminAuditRow(
        **(
            entry.model_dump()
            | {
                "at": now,
                "target_type": "user",
                "target_id": str(after.user_id),
                "before": audit_state(before) if before else None,
                "after": audit_state(after),
            }
        )
    )


class PostgresBlocks:
    def __init__(self, factory: Factory, clock: Callable[[], datetime] = utc_now) -> None:
        self._factory, self._clock = factory, clock

    async def active(self, user_id: UUID, now: datetime) -> UserBlock | None:
        async with self._factory() as db:
            row = await active_row(db, user_id, now)
            return UserBlock.model_validate(row, from_attributes=True) if row else None

    async def block(
        self, block: UserBlock, audit: AdminAuditEntry, *, expected: BlockSnapshot | None = None
    ) -> UserBlock:
        async with self._factory.begin() as db:
            user = await db.scalar(
                select(UserRow).where(UserRow.id == block.user_id).with_for_update()
            )
            if user is None:
                raise AdminMutationError("User not found")
            now = self._clock()
            if expected is not None:
                latest = await db.scalar(
                    select(UserBlockRow.id)
                    .where(UserBlockRow.user_id == block.user_id)
                    .order_by(UserBlockRow.created_at.desc(), UserBlockRow.id.desc())
                    .limit(1)
                )
                if latest != expected.latest_block_id:
                    raise AdminMutationError("State changed; request a new preview")
            if block.expires_at is not None and block.expires_at <= now:
                raise AdminMutationError("Block expiry must be in the future")
            if await active_row(db, block.user_id, now):
                raise AlreadyBlockedError("User already blocked")
            block = block.model_copy(update={"created_at": now})
            db.add(UserBlockRow(**block.model_dump()))
            db.add(audit_row(audit, now, None, block))
        return block

    async def unblock(
        self, user_id: UUID, actor_id: UUID, note: str | None, audit: AdminAuditEntry
    ) -> UserBlock | None:
        async with self._factory.begin() as db:
            await db.scalar(select(UserRow).where(UserRow.id == user_id).with_for_update())
            now = self._clock()
            row = await active_row(db, user_id, now)
            if row is None:
                return None
            before = UserBlock.model_validate(row, from_attributes=True)
            row.lifted_at, row.lifted_by, row.lift_note = now, actor_id, note
            after = UserBlock.model_validate(row, from_attributes=True)
            db.add(audit_row(audit, now, before, after))
        return after

    async def history(
        self, user_id: UUID, *, limit: int, after: Keyset | None = None
    ) -> list[UserBlock]:
        query = (
            select(UserBlockRow)
            .where(UserBlockRow.user_id == user_id)
            .order_by(UserBlockRow.created_at.desc(), UserBlockRow.id.desc())
            .limit(limit)
        )
        if after is not None:
            query = query.where(tuple_(UserBlockRow.created_at, UserBlockRow.id) < after)
        async with self._factory() as db:
            rows = await db.scalars(query)
            return [UserBlock.model_validate(row, from_attributes=True) for row in rows]
