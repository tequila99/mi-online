from typing import Protocol
from uuid import UUID


class AdminDirectory(Protocol):
    async def is_admin(self, user_id: UUID) -> bool: ...


class AdminAccess(Protocol):
    async def is_admin(self, user_id: UUID, *, fresh: bool = False) -> bool: ...
