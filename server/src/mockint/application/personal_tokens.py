import re
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4
from zlib import crc32

from mockint.ports.personal_tokens import (
    PersonalTokenRecord,
    PersonalTokenRepository,
    TokenPrincipal,
    TokenRejected,
)

_PREFIX = "mki_pat_"
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_FORMAT = re.compile(r"mki_pat_([0-9A-Za-z]{43})([0-9A-Za-z]{6})")


def _base62(value: int, width: int) -> str:
    digits = []
    while value:
        value, digit = divmod(value, len(_ALPHABET))
        digits.append(_ALPHABET[digit])
    return "".join(reversed(digits)).rjust(width, "0")


def _checksum(body: str) -> str:
    return _base62(crc32(body.encode("ascii")), 6)


def parse_format(raw: str) -> bool:
    match = _FORMAT.fullmatch(raw)
    return match is not None and _checksum(match[1]) == match[2]


class PersonalTokenService:
    def __init__(self, repository: PersonalTokenRepository, max_active: int) -> None:
        self.repository = repository
        self.max_active = max_active

    async def issue(
        self, user_id: UUID, name: str, ttl_days: int, *, scopes: tuple[str, ...] = ("read",)
    ) -> tuple[PersonalTokenRecord, str]:
        if scopes not in {("read",), ("read", "admin")}:
            raise ValueError("Invalid token scopes")
        name = name.strip()
        if not 1 <= len(name) <= 64 or ttl_days not in {30, 90, 365}:
            raise ValueError("Invalid token name or lifetime")
        body = _base62(secrets.randbits(256), 43)
        raw = _PREFIX + body + _checksum(body)
        now = datetime.now(UTC)
        record = PersonalTokenRecord(
            uuid4(), user_id, name, raw[:16], scopes, now, now + timedelta(days=ttl_days)
        )
        await self.repository.create(record, sha256(raw.encode()).hexdigest(), self.max_active)
        return record, raw

    async def list(self, user_id: UUID) -> list[PersonalTokenRecord]:
        return await self.repository.list_active(user_id, datetime.now(UTC))

    async def count_active(self, user_id: UUID) -> int:
        return await self.repository.count_active(user_id, datetime.now(UTC))

    async def revoke(self, user_id: UUID, token_id: UUID) -> bool:
        return await self.repository.revoke(user_id, token_id, datetime.now(UTC))

    async def verify(self, raw: str) -> TokenPrincipal:
        if not parse_format(raw):
            raise TokenRejected
        now = datetime.now(UTC)
        principal = await self.repository.resolve(sha256(raw.encode()).hexdigest(), now)
        if principal is None or "read" not in principal.scopes:
            raise TokenRejected
        await self.repository.touch(principal.token_id, now, now - timedelta(minutes=5))
        return principal
