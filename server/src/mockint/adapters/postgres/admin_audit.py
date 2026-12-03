from datetime import datetime

from sqlalchemy import select, tuple_

from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import AdminAuditRow
from mockint.ports.admin_audit import AdminAuditEntry
from mockint.ports.repositories import Keyset


class PostgresAdminAudit:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def add(self, entry: AdminAuditEntry) -> None:
        async with self._factory.begin() as db:
            db.add(AdminAuditRow(**entry.model_dump()))

    async def list(
        self,
        *,
        limit: int,
        after: Keyset | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
    ) -> list[AdminAuditEntry]:
        row = AdminAuditRow
        query = select(row).order_by(row.at.desc(), row.id.desc()).limit(limit)
        if after is not None:
            query = query.where(tuple_(row.at, row.id) < after)
        if target_type is not None:
            query = query.where(row.target_type == target_type)
        if target_id is not None:
            query = query.where(row.target_id == target_id)
        if since is not None:
            query = query.where(row.at >= since)
        async with self._factory() as db:
            return [
                AdminAuditEntry.model_validate(r, from_attributes=True)
                for r in await db.scalars(query)
            ]
