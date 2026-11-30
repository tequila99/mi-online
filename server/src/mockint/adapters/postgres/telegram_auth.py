from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from mockint.adapters.postgres.jwt_tokens import JwtCodec
from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import (
    FREE_TIER_ID,
    AuthSessionRow,
    TelegramIdentityRow,
    UserRow,
)
from mockint.ports.auth import ACCESS_TTL, TelegramLaunch, TelegramNotAllowed


class PostgresTelegramAuth:
    def __init__(self, db: Factory, secret: str, allowed: frozenset[str]) -> None:
        self._db = db
        self._codec = JwtCodec(secret)
        self._allowed = allowed

    async def login(self, launch: TelegramLaunch) -> tuple[str, UUID]:
        now = datetime.now(UTC)
        expires = now + timedelta(seconds=ACCESS_TTL)
        session_id = uuid4()
        async with self._db.begin() as db:
            identity = await db.get(TelegramIdentityRow, launch.telegram_id)
            if identity is None:
                if self._allowed and (
                    not launch.username or launch.username.casefold() not in self._allowed
                ):
                    raise TelegramNotAllowed
                candidate = uuid4()
                db.add(
                    UserRow(
                        id=candidate,
                        tier_id=FREE_TIER_ID,
                        language="ru" if (launch.language_code or "").startswith("ru") else "en",
                    )
                )
                await db.flush()
                inserted = await db.scalar(
                    insert(TelegramIdentityRow)
                    .values(
                        telegram_id=launch.telegram_id,
                        user_id=candidate,
                        username=launch.username,
                        language_code=launch.language_code,
                        last_login_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=[TelegramIdentityRow.telegram_id])
                    .returning(TelegramIdentityRow.user_id)
                )
                if inserted is None:
                    await db.execute(delete(UserRow).where(UserRow.id == candidate))
                identity = await db.scalar(
                    select(TelegramIdentityRow).where(
                        TelegramIdentityRow.telegram_id == launch.telegram_id
                    )
                )
                assert identity is not None
            identity.display_name = launch.display_name
            identity.username = launch.username
            identity.language_code = launch.language_code
            identity.last_login_at = now
            user = identity.user_id
            await db.execute(delete(AuthSessionRow).where(AuthSessionRow.expires_at <= now))
            db.add(
                AuthSessionRow(id=session_id, user_id=user, refresh_id=uuid4(), expires_at=expires)
            )
        return self._codec.encode("access", user, session_id, expires), user
