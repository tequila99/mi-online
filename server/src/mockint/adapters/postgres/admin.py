from uuid import UUID

from sqlalchemy import select

from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import AuthAccountRow


class PostgresAdminDirectory:
    def __init__(self, factory: Factory, admin_emails: frozenset[str]) -> None:
        self._factory = factory
        self._emails = frozenset(email.casefold() for email in admin_emails)

    async def is_admin(self, user_id: UUID) -> bool:
        if not self._emails:
            return False
        async with self._factory() as db:
            email = await db.scalar(
                select(AuthAccountRow.email).where(
                    AuthAccountRow.user_id == user_id,
                    AuthAccountRow.verification_id.is_(None),
                )
            )
            return email is not None and email.casefold() in self._emails
