"""Administrative read models (ADR-011). Transport marking lives in ``mockint.mcp``."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from mockint.domain.admin_commands import UpdateTier
from mockint.domain.blocks import UserBlock
from mockint.domain.common import StrictModel
from mockint.domain.quota import MAX_DAILY_MINUTES, QuotaSnapshot, TierLimit
from mockint.domain.session import DURATION_STEP_MIN

AccountKind = Literal["email", "telegram", "both", "none"]


class UserSummary(StrictModel):
    """A list row: no email or Telegram names, those are only in the card."""

    user_id: UUID
    created_at: AwareDatetime
    tier_code: str
    blocked: bool
    account_kind: AccountKind


class TelegramAccount(StrictModel):
    telegram_id: int
    username: str | None
    display_name: str | None


class UserDetails(StrictModel):
    user_id: UUID
    created_at: AwareDatetime
    language: Literal["ru", "en"] | None
    tier: TierLimit
    email: str | None
    email_verified: bool
    telegram: TelegramAccount | None


class UserCard(UserDetails):
    quota: QuotaSnapshot
    active_block: UserBlock | None
    blocks: list[UserBlock]
    blocks_next_cursor: str | None


class TierUsage(StrictModel):
    tier: TierLimit
    users: int


class AdminMutationError(ValueError):
    """Stable administrative failure safe for transport and logs."""


class TierState(StrictModel):
    id: UUID
    tier: TierLimit


class UserTiers(StrictModel):
    user_id: UUID
    before: TierState
    after: TierState


class TierUpdate(StrictModel):
    before: TierState
    after: TierState
    affected_users_at_apply: int


def patched_tier(before: TierState, patch: UpdateTier) -> TierState:
    values = before.tier.model_dump() | patch.model_dump(exclude={"code"}, exclude_none=True)
    tier = TierLimit.model_validate(values)
    if not DURATION_STEP_MIN <= tier.daily_minutes <= MAX_DAILY_MINUTES:
        raise AdminMutationError("Daily minutes outside allowed bounds")
    if not DURATION_STEP_MIN <= tier.max_session_minutes <= tier.daily_minutes:
        raise AdminMutationError("Session minutes outside allowed bounds")
    if tier == before.tier:
        raise AdminMutationError("Tier limits unchanged")
    return TierState(id=before.id, tier=tier)
