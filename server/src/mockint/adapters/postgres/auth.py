import logging
from datetime import UTC, datetime, timedelta
from html import escape
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx2
from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from mockint.adapters.postgres.jwt_tokens import JwtCodec
from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import (
    FREE_TIER_ID,
    AuthAccountRow,
    AuthSessionRow,
    TelegramIdentityRow,
    UserRow,
)
from mockint.ports.auth import (
    ACCESS_TTL,
    REFRESH_TTL,
    AuthRejected,
    AuthUnavailable,
    EmailNotAllowed,
    EmailUnconfirmed,
    UnknownEmail,
)

VERIFY_TTL = 24 * 60 * 60
RESET_TTL = timedelta(minutes=15)
ISSUER = "mockint"
logger = logging.getLogger(__name__)


class PostgresAuth:
    def __init__(
        self,
        db: Factory,
        secret: str,
        origin: str,
        *,
        mail_key: str,
        sender: str,
        allowed_emails: frozenset[str],
    ) -> None:
        parsed = urlsplit(origin)
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or (
                parsed.scheme != "https"
                and (
                    parsed.scheme != "http"
                    or parsed.hostname not in ("localhost", "127.0.0.1", "::1")
                )
            )
        ):
            raise ValueError("APP_URL must be an HTTPS origin or HTTP loopback origin")
        if len(secret.encode()) < 32:
            raise ValueError("AUTH_JWT_SECRET must contain at least 32 bytes")
        self.origin = origin.rstrip("/")
        self.secure_cookies = parsed.scheme == "https"
        self._db = db
        self._codec = JwtCodec(secret)
        self._mail_key = mail_key
        self._sender = sender
        self._allowed = allowed_emails
        self._hasher = PasswordHasher()
        self._hash_limit = CapacityLimiter(4)
        self._dummy_hash = self._hasher.hash(str(uuid4()))

    def _encode(self, kind: str, user: UUID, nonce: UUID, expires: datetime) -> str:
        return self._codec.encode(kind, user, nonce, expires)

    def _decode(self, token: str, kind: str) -> tuple[UUID, UUID]:
        return self._codec.decode(token, kind)

    def _check_allowed(self, email: str) -> None:
        if email.casefold() not in self._allowed:
            raise EmailNotAllowed

    async def register(self, email: str, password: str) -> None:
        self._check_allowed(email)
        if not self._mail_key or not self._sender:
            raise AuthUnavailable
        now = datetime.now(UTC)
        user_id, nonce = uuid4(), uuid4()
        password_hash = await to_thread.run_sync(
            self._hasher.hash, password, limiter=self._hash_limit
        )
        async with self._db.begin() as db:
            db.add(UserRow(id=user_id, tier_id=FREE_TIER_ID))
            await db.flush()
            new_email = await db.scalar(
                insert(AuthAccountRow)
                .values(
                    email=email,
                    user_id=user_id,
                    password_hash=password_hash,
                    verification_id=nonce,
                    verification_sent_at=now,
                )
                .on_conflict_do_nothing(index_elements=[AuthAccountRow.email])
                .returning(AuthAccountRow.email)
            )
            if new_email is None:
                await db.execute(delete(UserRow).where(UserRow.id == user_id))
                existing = await db.scalar(
                    update(AuthAccountRow)
                    .where(
                        AuthAccountRow.email == email,
                        AuthAccountRow.verification_id.is_not(None),
                        AuthAccountRow.verification_sent_at <= now - timedelta(minutes=1),
                    )
                    .values(
                        password_hash=password_hash, verification_id=nonce, verification_sent_at=now
                    )
                    .returning(AuthAccountRow.user_id)
                )
                if existing is None:
                    return
                user_id = existing
        token = self._encode("verify", user_id, nonce, now + timedelta(seconds=VERIFY_TTL))
        await self._send_confirmation(email, token)

    async def _send_confirmation(self, email: str, token: str) -> None:
        link = f"{self.origin}/#/confirm?token={token}"
        await self._send_mail(
            email,
            "Подтвердите почту в Mock Interviews",
            f'<p>Для подтверждения почты <a href="{escape(link)}">перейдите по ссылке</a>.</p>'
            "<p>Ссылка действует 24 часа.</p>",
            f"Подтвердите адрес электронной почты:\n\n{link}\n",
        )

    async def _send_mail(self, email: str, subject: str, html: str, text: str) -> None:
        try:
            async with httpx2.AsyncClient(timeout=10) as client:
                response = await client.post(
                    "https://api.notisend.ru/v1/email/messages",
                    headers={"Authorization": f"Bearer {self._mail_key}"},
                    json={
                        "from_email": self._sender,
                        "from_name": "Mock Interviews",
                        "to": email,
                        "subject": subject,
                        "html": html,
                        "text": text,
                    },
                )
                response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            logger.warning("NotiSend returned HTTP %s", exc.response.status_code)
            raise AuthUnavailable from exc
        except httpx2.HTTPError as exc:
            logger.warning("NotiSend request failed (%s)", type(exc).__name__)
            raise AuthUnavailable from exc

    async def confirm(self, token: str) -> None:
        user, nonce = self._decode(token, "verify")
        async with self._db.begin() as db:
            confirmed = await db.scalar(
                update(AuthAccountRow)
                .where(AuthAccountRow.user_id == user, AuthAccountRow.verification_id == nonce)
                .values(verification_id=None)
                .returning(AuthAccountRow.user_id)
            )
            if confirmed is None:
                raise AuthRejected

    async def request_reset(self, email: str) -> None:
        self._check_allowed(email)
        now = datetime.now(UTC)
        nonce = uuid4()
        async with self._db.begin() as db:
            account = await db.get(AuthAccountRow, email, with_for_update=True)
            if account is None:
                raise UnknownEmail
            if not self._mail_key or not self._sender:
                raise AuthUnavailable
            if account.reset_sent_at and now - account.reset_sent_at < timedelta(minutes=1):
                return
            account.reset_id = nonce
            account.reset_sent_at = now
            user_id = account.user_id
        token = self._encode("reset", user_id, nonce, now + RESET_TTL)
        link = f"{self.origin}/#/reset-password?token={token}"
        try:
            await self._send_mail(
                email,
                "Reset your Mock Interviews password",
                f'<p><a href="{escape(link)}">Reset your password</a>.</p>'
                "<p>This link expires in 15 minutes.</p>",
                f"Reset your password (expires in 15 minutes):\n\n{link}\n",
            )
        except AuthUnavailable:
            async with self._db.begin() as db:
                await db.execute(
                    update(AuthAccountRow)
                    .where(AuthAccountRow.user_id == user_id, AuthAccountRow.reset_id == nonce)
                    .values(reset_id=None, reset_sent_at=None)
                )
            raise

    async def reset_password(self, token: str, password: str) -> None:
        user_id, nonce = self._decode(token, "reset")
        password_hash = await to_thread.run_sync(
            self._hasher.hash, password, limiter=self._hash_limit
        )
        self._decode(token, "reset")
        async with self._db.begin() as db:
            changed = await db.scalar(
                update(AuthAccountRow)
                .where(AuthAccountRow.user_id == user_id, AuthAccountRow.reset_id == nonce)
                .values(password_hash=password_hash, reset_id=None, verification_id=None)
                .returning(AuthAccountRow.user_id)
            )
            if changed is None:
                raise AuthRejected
            await db.execute(delete(AuthSessionRow).where(AuthSessionRow.user_id == user_id))

    async def login(self, email: str, password: str) -> tuple[str, str]:
        self._check_allowed(email)
        async with self._db() as db:
            account = await db.get(AuthAccountRow, email)
        hashed = account.password_hash if account else self._dummy_hash
        try:
            await to_thread.run_sync(
                self._hasher.verify, hashed, password, limiter=self._hash_limit
            )
        except VerifyMismatchError as exc:
            raise AuthRejected from exc
        if account is None:
            raise AuthRejected
        if account.verification_id is not None:
            raise EmailUnconfirmed
        async with self._db.begin() as db:
            current_hash = await db.scalar(
                select(AuthAccountRow.password_hash)
                .where(AuthAccountRow.user_id == account.user_id)
                .with_for_update()
            )
            if current_hash != hashed:
                raise AuthRejected
            return await self._open_session(db, account.user_id)

    async def open_session(self, user_id: UUID) -> tuple[str, str]:
        async with self._db.begin() as db:
            return await self._open_session(db, user_id)

    async def _open_session(self, db: AsyncSession, user_id: UUID) -> tuple[str, str]:
        now = datetime.now(UTC)
        session_id, refresh_id = uuid4(), uuid4()
        expires = now + timedelta(seconds=REFRESH_TTL)
        await db.execute(delete(AuthSessionRow).where(AuthSessionRow.expires_at <= now))
        db.add(
            AuthSessionRow(
                id=session_id, user_id=user_id, refresh_id=refresh_id, expires_at=expires
            )
        )
        return self._tokens(user_id, session_id, refresh_id, now, expires)

    def _tokens(
        self,
        user: UUID,
        session: UUID,
        refresh: UUID,
        now: datetime,
        expires: datetime,
    ) -> tuple[str, str]:
        return (
            self._encode(
                "access", user, session, min(expires, now + timedelta(seconds=ACCESS_TTL))
            ),
            self._encode("refresh", user, refresh, expires),
        )

    async def refresh(self, token: str) -> tuple[str, str]:
        user, previous = self._decode(token, "refresh")
        now, refresh_id = datetime.now(UTC), uuid4()
        async with self._db.begin() as db:
            row = (
                await db.execute(
                    update(AuthSessionRow)
                    .where(
                        AuthSessionRow.user_id == user,
                        AuthSessionRow.refresh_id == previous,
                        AuthSessionRow.expires_at > now,
                        # An email removed from the list loses its session at the next refresh.
                        or_(
                            AuthSessionRow.user_id.in_(
                                select(AuthAccountRow.user_id).where(
                                    AuthAccountRow.email.in_(self._allowed)
                                )
                            ),
                            AuthSessionRow.user_id.in_(select(TelegramIdentityRow.user_id)),
                        ),
                    )
                    .values(refresh_id=refresh_id)
                    .returning(AuthSessionRow.id, AuthSessionRow.expires_at)
                )
            ).one_or_none()
            if row is None:
                raise AuthRejected
        return self._tokens(user, row.id, refresh_id, now, row.expires_at)

    async def logout(self, token: str) -> None:
        try:
            user, refresh = self._decode(token, "refresh")
        except AuthRejected:
            return
        async with self._db.begin() as db:
            await db.execute(
                delete(AuthSessionRow).where(
                    AuthSessionRow.user_id == user,
                    AuthSessionRow.refresh_id == refresh,
                )
            )

    async def authenticate(self, token: str) -> UUID:
        user, session = self._decode(token, "access")
        async with self._db() as db:
            active = await db.scalar(
                select(AuthSessionRow.id).where(
                    AuthSessionRow.id == session,
                    AuthSessionRow.user_id == user,
                    AuthSessionRow.expires_at > datetime.now(UTC),
                )
            )
        if active is None:
            raise AuthRejected
        return user

    async def confirmed_email(self, user: UUID) -> str | None:
        async with self._db() as db:
            return await db.scalar(
                select(AuthAccountRow.email).where(
                    AuthAccountRow.user_id == user, AuthAccountRow.verification_id.is_(None)
                )
            )
