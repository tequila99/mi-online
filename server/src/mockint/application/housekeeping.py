from datetime import UTC, datetime, timedelta

from mockint.ports.housekeeping import HousekeepingRepository


class Housekeeper:
    def __init__(self, repository: HousekeepingRepository) -> None:
        self.repository = repository

    async def run_once(self, *, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        await self.repository.purge_tickets(now - timedelta(days=1))
        await self.repository.purge_auth_sessions(now)
        await self.repository.purge_personal_tokens(now - timedelta(days=90))
