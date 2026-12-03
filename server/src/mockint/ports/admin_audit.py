from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel


class AdminAuditEntry(BaseModel):
    id: UUID
    at: datetime
    actor_id: UUID | None
    token_prefix: str
    action: str
    target_type: str
    target_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class AdminAuditRepository(Protocol):
    async def add(self, entry: AdminAuditEntry) -> None: ...
    async def list(self, *, limit: int, before: UUID | None = None) -> list[AdminAuditEntry]: ...
