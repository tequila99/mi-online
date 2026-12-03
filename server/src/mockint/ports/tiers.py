from typing import Protocol

from mockint.domain.admin import TierUsage


class TierRepository(Protocol):
    async def list_usage(self) -> list[TierUsage]:
        """Every tier with its number of users, ordered by code."""
        ...
