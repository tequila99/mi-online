from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PersonalTokenRecord:
    id: UUID
    user_id: UUID
    name: str
    display_prefix: str
    scopes: tuple[str, ...]
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TokenPrincipal:
    user_id: UUID
    token_id: UUID
    scopes: tuple[str, ...]
    display_prefix: str


class TokenRejected(Exception):
    pass


class TokenLimitReached(Exception):
    pass


class PersonalTokenRepository(Protocol):
    async def create(
        self, record: PersonalTokenRecord, token_hash: str, max_active: int
    ) -> None: ...
    async def list_active(self, user_id: UUID, now: datetime) -> list[PersonalTokenRecord]: ...
    async def revoke(self, user_id: UUID, token_id: UUID, now: datetime) -> bool: ...
    async def resolve(self, token_hash: str, now: datetime) -> TokenPrincipal | None: ...
    async def touch(self, token_id: UUID, now: datetime, older_than: datetime) -> None: ...
    async def count_active(self, user_id: UUID, now: datetime) -> int: ...
