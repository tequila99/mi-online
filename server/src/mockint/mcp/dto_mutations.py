"""Marked results for administrative writes; machine confirmation stays usable."""

from mockint.application.admin_mutations import BlockPreview, SetTierPreview, UpdateTierPreview
from mockint.domain.admin import TierState, TierUpdate, UserTiers
from mockint.domain.admin_commands import BlockUser, SetUserTier, UpdateTier
from mockint.mcp.dto_admin import AdminTier
from mockint.mcp.untrusted import Code, Untrusted


class AdminBlockCommand(BlockUser):
    internal_note: Untrusted
    public_reason: Untrusted | None = None


class AdminBlockPreview(BlockPreview):
    command: AdminBlockCommand


class AdminTierState(TierState):
    tier: AdminTier


class AdminSetTierCommand(SetUserTier):
    tier_code: Code


class AdminSetTierPreview(SetTierPreview):
    command: AdminSetTierCommand
    before: AdminTierState
    after: AdminTierState


class AdminUserTiers(UserTiers):
    before: AdminTierState
    after: AdminTierState


class AdminUpdateTierCommand(UpdateTier):
    code: Code


class AdminUpdateTierPreview(UpdateTierPreview):
    command: AdminUpdateTierCommand
    before: AdminTierState
    after: AdminTierState


class AdminTierUpdate(TierUpdate):
    before: AdminTierState
    after: AdminTierState
