import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update

from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import LoginTicketRow, TelegramIdentityRow
from mockint.ports.auth import TicketRejected


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class PostgresLoginTickets:
    def __init__(self, db: Factory, ttl_s: int = 60) -> None:
        self._db = db
        self._ttl_s = ttl_s

    async def issue(self, user_id: UUID, return_to: str) -> str:
        token = secrets.token_urlsafe(32)
        async with self._db.begin() as db:
            db.add(
                LoginTicketRow(
                    token_hash=_hash(token),
                    user_id=user_id,
                    return_to=return_to,
                    expires_at=datetime.now(UTC) + timedelta(seconds=self._ttl_s),
                )
            )
        return token

    async def peek(self, token: str) -> str | None:
        async with self._db() as db:
            row = (
                await db.execute(
                    select(TelegramIdentityRow.username, TelegramIdentityRow.display_name)
                    .select_from(LoginTicketRow)
                    .outerjoin(
                        TelegramIdentityRow, TelegramIdentityRow.user_id == LoginTicketRow.user_id
                    )
                    .where(
                        LoginTicketRow.token_hash == _hash(token),
                        LoginTicketRow.used_at.is_(None),
                        LoginTicketRow.expires_at > datetime.now(UTC),
                    )
                )
            ).one_or_none()
            if row is None:
                raise TicketRejected
            # None lets the client render a localized "Telegram account" placeholder.
            return f"@{row.username}" if row.username else row.display_name or None

    async def redeem(self, token: str) -> tuple[UUID, str]:
        async with self._db.begin() as db:
            row = (
                await db.execute(
                    update(LoginTicketRow)
                    .where(
                        LoginTicketRow.token_hash == _hash(token),
                        LoginTicketRow.used_at.is_(None),
                        LoginTicketRow.expires_at > datetime.now(UTC),
                    )
                    .values(used_at=datetime.now(UTC))
                    .returning(LoginTicketRow.user_id, LoginTicketRow.return_to)
                )
            ).one_or_none()
            if row is None:
                raise TicketRejected
            return row.user_id, row.return_to
