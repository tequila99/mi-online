from sqlalchemy import func, select

from mockint.adapters.postgres import tables as t
from mockint.adapters.postgres.repositories import Factory, tier_limit
from mockint.domain.admin import TierUsage


class PostgresTiers:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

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
