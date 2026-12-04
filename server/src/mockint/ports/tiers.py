from typing import Protocol
from uuid import UUID

from mockint.domain.admin import TierState, TierUpdate, TierUsage, UserTiers
from mockint.domain.admin_commands import UpdateTier
from mockint.ports.admin_audit import AdminAuditEntry


class TierRepository(Protocol):
    async def list_usage(self) -> list[TierUsage]:
        """Every tier with its number of users, ordered by code."""
        ...

    async def get(self, code: str) -> TierState | None: ...
    async def user_tiers(self, user_id: UUID, tier_code: str) -> UserTiers: ...
    async def set_user_tier(self, expected: UserTiers, audit: AdminAuditEntry) -> UserTiers:
        """Lock user, then both tiers by UUID, check snapshot and write with audit."""
        ...

    async def count_users(self, tier_id: UUID) -> int: ...
    async def update_tier(
        self, expected: TierState, patch: UpdateTier, audit: AdminAuditEntry
    ) -> TierUpdate:
        """Lock tier, check snapshot and effective limits, then write with audit."""
        ...
