from datetime import datetime
from typing import Protocol
from uuid import UUID

from mockint.domain.blocks import BlockSnapshot, UserBlock
from mockint.ports.admin_audit import AdminAuditEntry
from mockint.ports.repositories import Keyset


class BlockRepository(Protocol):
    """Block mutations serialize with session create/reserve on the user row.

    Read the clock after acquiring that lock. Persist the actual before/after audit
    with the mutation, excluding internal notes; return only after successful commit.
    """

    async def active(self, user_id: UUID, now: datetime) -> UserBlock | None: ...
    async def block(
        self, block: UserBlock, audit: AdminAuditEntry, *, expected: BlockSnapshot | None = None
    ) -> UserBlock: ...
    async def unblock(
        self, user_id: UUID, actor_id: UUID, note: str | None, audit: AdminAuditEntry
    ) -> UserBlock | None: ...
    async def history(
        self, user_id: UUID, *, limit: int, after: Keyset | None = None
    ) -> list[UserBlock]:
        """Newest first by ``(created_at, id)``."""
        ...
