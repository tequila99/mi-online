from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from mockint.adapters.postgres import tables as t
from mockint.adapters.postgres.repositories import Factory, tier_limit
from mockint.domain.admin import (
    AdminMutationError,
    TierState,
    TierUpdate,
    TierUsage,
    UserTiers,
    patched_tier,
)
from mockint.domain.admin_commands import UpdateTier
from mockint.domain.common import utc_now
from mockint.ports.admin_audit import AdminAuditEntry


class PostgresTiers:
    def __init__(self, factory: Factory, clock: Callable[[], datetime] = utc_now) -> None:
        self._factory, self._clock = factory, clock

    async def list_usage(self) -> list[TierUsage]:
        users = (
            select(func.count())
            .where(t.UserRow.tier_id == t.TierRow.id)
            .correlate(t.TierRow)
            .scalar_subquery()
        )
        async with self._factory() as db:
            rows = await db.execute(select(t.TierRow, users).order_by(t.TierRow.code))
            return [TierUsage(tier=tier_limit(tier), users=count) for tier, count in rows]

    async def get(self, code: str) -> TierState | None:
        async with self._factory() as db:
            row = await db.scalar(select(t.TierRow).where(t.TierRow.code == code))
            return _state(row) if row else None

    async def user_tiers(self, user_id: UUID, tier_code: str) -> UserTiers:
        old, new = aliased(t.TierRow), aliased(t.TierRow)
        async with self._factory() as db:
            row = (
                await db.execute(
                    select(old, new)
                    .select_from(t.UserRow)
                    .join(old, old.id == t.UserRow.tier_id)
                    .join(new, new.code == tier_code)
                    .where(t.UserRow.id == user_id)
                )
            ).one_or_none()
            if row is None:
                raise AdminMutationError("User or tier not found")
            before, after = row
            if before.id == after.id:
                raise AdminMutationError("User already has this tier")
            return UserTiers(user_id=user_id, before=_state(before), after=_state(after))

    async def set_user_tier(self, expected: UserTiers, audit: AdminAuditEntry) -> UserTiers:
        async with self._factory.begin() as db:
            user = await db.scalar(
                select(t.UserRow).where(t.UserRow.id == expected.user_id).with_for_update()
            )
            if user is None:
                raise AdminMutationError("User or tier not found")
            rows = {
                row.id: row
                for row in await db.scalars(
                    select(t.TierRow)
                    .where(t.TierRow.id.in_([expected.before.id, expected.after.id]))
                    .order_by(t.TierRow.id)
                    .with_for_update(key_share=True)
                )
            }
            if (
                user.tier_id != expected.before.id
                or len(rows) != 2
                or _state(rows[expected.before.id]) != expected.before
                or _state(rows[expected.after.id]) != expected.after
            ):
                raise AdminMutationError("State changed; request a new preview")
            user.tier_id = expected.after.id
            db.add(
                t.AdminAuditRow(
                    **(
                        audit.model_dump()
                        | {
                            "at": self._clock(),
                            "target_type": "user",
                            "target_id": str(user.id),
                            "before": expected.before.model_dump(mode="json"),
                            "after": expected.after.model_dump(mode="json"),
                        }
                    )
                )
            )
        return expected

    async def count_users(self, tier_id: UUID) -> int:
        async with self._factory() as db:
            return int(
                await db.scalar(select(func.count()).where(t.UserRow.tier_id == tier_id)) or 0
            )

    async def update_tier(
        self, expected: TierState, patch: UpdateTier, audit: AdminAuditEntry
    ) -> TierUpdate:
        async with self._factory.begin() as db:
            row = await db.scalar(
                select(t.TierRow).where(t.TierRow.id == expected.id).with_for_update(key_share=True)
            )
            if row is None or _state(row) != expected or row.code != patch.code:
                raise AdminMutationError("State changed; request a new preview")
            before = _state(row)
            after = patched_tier(before, patch)
            count = int(
                await db.scalar(select(func.count()).where(t.UserRow.tier_id == row.id)) or 0
            )
            row.daily_minutes = after.tier.daily_minutes
            row.max_session_minutes = after.tier.max_session_minutes
            db.add(
                t.AdminAuditRow(
                    **(
                        audit.model_dump()
                        | {
                            "at": self._clock(),
                            "target_type": "tier",
                            "target_id": row.code,
                            "before": before.model_dump(mode="json"),
                            "after": after.model_dump(mode="json"),
                        }
                    )
                )
            )
        return TierUpdate(before=before, after=after, affected_users_at_apply=count)


def _state(row: t.TierRow) -> TierState:
    return TierState(id=row.id, tier=tier_limit(row))
