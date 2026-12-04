"""Explicit preview/apply pairs, with manual client approval for every write."""

from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, StrictInt, ValidationError

from mockint.application.admin_mutations import AdminMutations
from mockint.domain.admin import AdminMutationError
from mockint.domain.admin_commands import (
    BlockUser,
    Command,
    SetUserTier,
    UnblockUser,
    UpdateTier,
)
from mockint.mcp.context import note_target, require_admin
from mockint.mcp.dto_admin import AdminBlock, retype
from mockint.mcp.dto_mutations import (
    AdminBlockPreview,
    AdminSetTierPreview,
    AdminTierUpdate,
    AdminUpdateTierPreview,
    AdminUserTiers,
)
from mockint.mcp.tools.admin import admin_tool

WRITE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False
)
UNBLOCK = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)


def parse[C: Command](model: type[C], **values: object) -> C:
    """Only argument validation maps to a client error; DTO bugs stay internal."""
    try:
        return model.model_validate(values)
    except ValidationError:
        raise AdminMutationError("Invalid arguments") from None


def register_mutations(server: MCPServer[None], service: AdminMutations) -> None:
    preview = admin_tool(server)
    write = admin_tool(server, WRITE)

    @preview
    async def admin_preview_block_user(
        user_id: UUID,
        internal_note: str,
        duration_days: StrictInt | None = None,
        until: AwareDatetime | None = None,
        public_reason: str | None = None,
    ) -> AdminBlockPreview:
        """Preview a block: duration_days (1..3650), until, or indefinitely. Never apply
        unless the user explicitly requests it. Pass these arguments and confirmation
        to admin_block_user; block_expires_at is fixed by this preview."""
        actor = require_admin()
        note_target(user_id)
        command = parse(
            BlockUser,
            user_id=user_id,
            internal_note=internal_note,
            duration_days=duration_days,
            until=until,
            public_reason=public_reason,
        )
        return retype(AdminBlockPreview, await service.preview_block(actor.user_id, command))

    @write
    async def admin_block_user(
        user_id: UUID,
        internal_note: str,
        confirmation: str,
        duration_days: StrictInt | None = None,
        until: AwareDatetime | None = None,
        public_reason: str | None = None,
    ) -> AdminBlock:
        """Apply the exact block from admin_preview_block_user with its one-use confirmation.
        Requires manual client approval; never enable auto-approval. A failed application
        requires a new preview."""
        actor = require_admin()
        note_target(user_id)
        command = parse(
            BlockUser,
            user_id=user_id,
            internal_note=internal_note,
            duration_days=duration_days,
            until=until,
            public_reason=public_reason,
        )
        return retype(
            AdminBlock,
            await service.block(actor.user_id, actor.display_prefix, command, confirmation),
        )

    @admin_tool(server, UNBLOCK)
    async def admin_unblock_user(user_id: UUID, note: str | None = None) -> AdminBlock:
        """Lift an active block in one call, without confirmation. Requires manual client
        approval; never enable auto-approval. Fails if no active block exists."""
        actor = require_admin()
        note_target(user_id)
        return retype(
            AdminBlock,
            await service.unblock(
                actor.user_id, actor.display_prefix, parse(UnblockUser, user_id=user_id, note=note)
            ),
        )

    @preview
    async def admin_preview_set_user_tier(user_id: UUID, tier_code: str) -> AdminSetTierPreview:
        """Preview assigning a different tier, showing both tiers. Pass the same arguments
        and confirmation to admin_set_user_tier only on explicit user request."""
        actor = require_admin()
        note_target(user_id)
        return retype(
            AdminSetTierPreview,
            await service.preview_set_tier(
                actor.user_id, parse(SetUserTier, user_id=user_id, tier_code=tier_code)
            ),
        )

    @write
    async def admin_set_user_tier(
        user_id: UUID, tier_code: str, confirmation: str
    ) -> AdminUserTiers:
        """Apply the tier assignment from admin_preview_set_user_tier. Requires manual
        client approval; never enable auto-approval. Changed tier parameters invalidate
        the preview. A failed application requires a new preview."""
        actor = require_admin()
        note_target(user_id)
        return retype(
            AdminUserTiers,
            await service.set_tier(
                actor.user_id,
                actor.display_prefix,
                parse(SetUserTier, user_id=user_id, tier_code=tier_code),
                confirmation,
            ),
        )

    @preview
    async def admin_preview_update_tier(
        code: str,
        daily_minutes: StrictInt | None = None,
        max_session_minutes: StrictInt | None = None,
    ) -> AdminUpdateTierPreview:
        """Preview changing tier limits for all assigned users. Both limits must be at
        least the minimum interview duration, daily minutes at most 1440, session minutes
        at most daily minutes. Pass the same patch and confirmation to admin_update_tier
        only on explicit user request. Affected user count is informational."""
        actor = require_admin()
        return retype(
            AdminUpdateTierPreview,
            await service.preview_update_tier(
                actor.user_id,
                parse(
                    UpdateTier,
                    code=code,
                    daily_minutes=daily_minutes,
                    max_session_minutes=max_session_minutes,
                ),
            ),
        )

    @write
    async def admin_update_tier(
        code: str,
        confirmation: str,
        daily_minutes: StrictInt | None = None,
        max_session_minutes: StrictInt | None = None,
    ) -> AdminTierUpdate:
        """Apply the exact patch from admin_preview_update_tier with its one-use confirmation.
        Requires manual client approval; never enable auto-approval. Changed tier state
        requires a new preview. Affected user count may differ from the preview."""
        actor = require_admin()
        return retype(
            AdminTierUpdate,
            await service.update_tier(
                actor.user_id,
                actor.display_prefix,
                parse(
                    UpdateTier,
                    code=code,
                    daily_minutes=daily_minutes,
                    max_session_minutes=max_session_minutes,
                ),
                confirmation,
            ),
        )
