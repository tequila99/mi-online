from datetime import datetime

from sqlalchemy import delete, or_

from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import AuthSessionRow, LoginTicketRow, PersonalTokenRow


class PostgresHousekeepingRepository:
    def __init__(self, db: Factory) -> None:
        self._db = db

    async def purge_tickets(self, before: datetime) -> None:
        async with self._db.begin() as db:
            await db.execute(
                delete(LoginTicketRow).where(
                    or_(
                        LoginTicketRow.expires_at < before,
                        LoginTicketRow.used_at < before,
                    )
                )
            )

    async def purge_auth_sessions(self, now: datetime) -> None:
        async with self._db.begin() as db:
            await db.execute(delete(AuthSessionRow).where(AuthSessionRow.expires_at < now))

    async def purge_personal_tokens(self, before: datetime) -> None:
        async with self._db.begin() as db:
            await db.execute(
                delete(PersonalTokenRow).where(
                    or_(PersonalTokenRow.expires_at < before, PersonalTokenRow.revoked_at < before)
                )
            )
