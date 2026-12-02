from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from mockint.adapters.postgres.tables import (
    AuthAccountRow,
    PersonalTokenRow,
    TelegramIdentityRow,
    UserRow,
)
from mockint.ports.personal_tokens import PersonalTokenRecord, TokenLimitReached, TokenPrincipal


def _active(now: datetime) -> ColumnElement[bool]:
    return and_(PersonalTokenRow.revoked_at.is_(None), PersonalTokenRow.expires_at > now)


def _count(user_id: UUID, now: datetime) -> Select[int]:
    return (
        select(func.count())
        .select_from(PersonalTokenRow)
        .where(PersonalTokenRow.user_id == user_id, _active(now))
    )


class PostgresPersonalTokens:
    def __init__(
        self,
        db: async_sessionmaker[AsyncSession],
        allowed_emails: frozenset[str],
        allowed_usernames: frozenset[str],
    ) -> None:
        self.db = db
        self.allowed_emails = allowed_emails
        self.allowed_usernames = allowed_usernames

    async def create(self, record: PersonalTokenRecord, token_hash: str, max_active: int) -> None:
        async with self.db.begin() as db:
            await db.execute(
                select(UserRow.id).where(UserRow.id == record.user_id).with_for_update()
            )
            count = await db.scalar(_count(record.user_id, record.created_at))
            if (count or 0) >= max_active:
                raise TokenLimitReached
            db.add(
                PersonalTokenRow(
                    id=record.id,
                    user_id=record.user_id,
                    name=record.name,
                    display_prefix=record.display_prefix,
                    token_hash=token_hash,
                    scopes=list(record.scopes),
                    created_at=record.created_at,
                    expires_at=record.expires_at,
                )
            )

    async def list_active(self, user_id: UUID, now: datetime) -> list[PersonalTokenRecord]:
        query = (
            select(PersonalTokenRow)
            .where(PersonalTokenRow.user_id == user_id, _active(now))
            .order_by(PersonalTokenRow.created_at.desc(), PersonalTokenRow.id)
        )
        async with self.db() as db:
            return [
                PersonalTokenRecord(
                    row.id,
                    row.user_id,
                    row.name,
                    row.display_prefix,
                    tuple(row.scopes),
                    row.created_at,
                    row.expires_at,
                    row.last_used_at,
                )
                for row in await db.scalars(query)
            ]

    async def count_active(self, user_id: UUID, now: datetime) -> int:
        async with self.db() as db:
            return (await db.scalar(_count(user_id, now))) or 0

    async def revoke(self, user_id: UUID, token_id: UUID, now: datetime) -> bool:
        query = (
            update(PersonalTokenRow)
            .where(
                PersonalTokenRow.id == token_id, PersonalTokenRow.user_id == user_id, _active(now)
            )
            .values(revoked_at=now)
            .returning(PersonalTokenRow.id)
        )
        async with self.db.begin() as db:
            return await db.scalar(query) is not None

    async def resolve(self, token_hash: str, now: datetime) -> TokenPrincipal | None:
        email = select(AuthAccountRow.user_id).where(
            AuthAccountRow.user_id == PersonalTokenRow.user_id,
            AuthAccountRow.verification_id.is_(None),
            AuthAccountRow.email.in_(self.allowed_emails),
        )
        telegram = select(TelegramIdentityRow.user_id).where(
            TelegramIdentityRow.user_id == PersonalTokenRow.user_id
        )
        if self.allowed_usernames:
            telegram = telegram.where(
                func.lower(TelegramIdentityRow.username).in_(self.allowed_usernames)
            )
        query = select(PersonalTokenRow).where(
            PersonalTokenRow.token_hash == token_hash,
            _active(now),
            or_(email.exists(), telegram.exists()),
        )
        async with self.db() as db:
            row = await db.scalar(query)
            if row is None:
                return None
            return TokenPrincipal(row.user_id, row.id, tuple(row.scopes), row.display_prefix)

    async def touch(self, token_id: UUID, now: datetime, older_than: datetime) -> None:
        query = (
            update(PersonalTokenRow)
            .where(
                PersonalTokenRow.id == token_id,
                _active(now),
                or_(
                    PersonalTokenRow.last_used_at.is_(None),
                    PersonalTokenRow.last_used_at < older_than,
                ),
            )
            .values(last_used_at=now)
        )
        async with self.db.begin() as db:
            await db.execute(query)
