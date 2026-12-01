from datetime import datetime
from typing import Protocol


class HousekeepingRepository(Protocol):
    async def purge_tickets(self, before: datetime) -> None: ...
    async def purge_auth_sessions(self, now: datetime) -> None: ...
