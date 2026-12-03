"""Administrative read models (ADR-011). Transport marking lives in ``mockint.mcp``."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from mockint.domain.blocks import UserBlock
from mockint.domain.common import StrictModel
from mockint.domain.quota import QuotaSnapshot, TierLimit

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
