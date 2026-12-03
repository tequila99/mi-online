from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel

from mockint.ports.repositories import Keyset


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
    async def list(
        self,
        *,
        limit: int,
        after: Keyset | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
    ) -> list[AdminAuditEntry]:
        """Newest first by ``(at, id)``; ``since`` is inclusive."""
        ...
