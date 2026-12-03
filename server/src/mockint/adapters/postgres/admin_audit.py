from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import aliased

from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import AdminAuditRow
from mockint.ports.admin_audit import AdminAuditEntry


class PostgresAdminAudit:
    def __init__(self, factory: Factory) -> None:
        self._factory = factory

    async def add(self, entry: AdminAuditEntry) -> None:
        async with self._factory.begin() as db:
            db.add(AdminAuditRow(**entry.model_dump()))

    async def list(self, *, limit: int, before: UUID | None = None) -> list[AdminAuditEntry]:
        query = (
            select(AdminAuditRow)
            .order_by(AdminAuditRow.at.desc(), AdminAuditRow.id.desc())
            .limit(limit)
        )
        if before is not None:
            marker = aliased(AdminAuditRow)
            query = query.where(
                tuple_(AdminAuditRow.at, AdminAuditRow.id)
                < select(marker.at, marker.id).where(marker.id == before).scalar_subquery()
            )
        async with self._factory() as db:
            return [
                AdminAuditEntry.model_validate(row, from_attributes=True)
                for row in await db.scalars(query)
            ]
