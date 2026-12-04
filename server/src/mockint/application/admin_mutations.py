"""Administrative previews and mutations, with confirmations consumed before SQL work."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from mockint.application.blocks import BlockService
from mockint.application.confirmations import ConfirmationService, Ticket
from mockint.domain.admin import AdminMutationError, TierState, TierUpdate, UserTiers, patched_tier
from mockint.domain.admin_commands import BlockUser, SetUserTier, UnblockUser, UpdateTier
from mockint.domain.blocks import BlockSnapshot, UserBlock
from mockint.domain.common import utc_now
from mockint.ports.admin_audit import AdminAuditEntry
from mockint.ports.blocks import BlockRepository
from mockint.ports.repositories import UserRepository
from mockint.ports.tiers import TierRepository

_LOG = logging.getLogger("mockint.admin")


class BlockPreview(Ticket):
    command: BlockUser
    block_expires_at: datetime | None


class SetTierPreview(Ticket):
    command: SetUserTier
    before: TierState
    after: TierState


class UpdateTierPreview(Ticket):
    command: UpdateTier
    before: TierState
    after: TierState
    affected_users_at_preview: int


class AdminMutations:
    def __init__(
        self,
        confirmations: ConfirmationService,
        blocks: BlockService,
        block_repository: BlockRepository,
        users: UserRepository,
        tiers: TierRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.confirmations, self.blocks, self.block_repository = (
            confirmations,
            blocks,
            block_repository,
        )
        self.users, self.tiers, self.clock = users, tiers, clock

    async def preview_block(self, actor_id: UUID, command: BlockUser) -> BlockPreview:
        if await self.users.details(command.user_id) is None:
            raise AdminMutationError("User not found")
        history = await self.block_repository.history(command.user_id, limit=1)
        now = self.clock()
        if await self.block_repository.active(command.user_id, now):
            raise AdminMutationError("User already blocked")
        expires = (
            now + timedelta(days=command.duration_days)
            if command.duration_days is not None
            else command.until
        )
        if expires is not None and expires <= now:
            raise AdminMutationError("Block expiry must be in the future")
        state = BlockSnapshot(latest_block_id=history[0].id if history else None)
        ticket = await self.confirmations.issue(
            actor_id, "block_user", command, state.model_dump(mode="json"), block_expires_at=expires
        )
        return BlockPreview(**ticket.model_dump(), command=command, block_expires_at=expires)

    async def block(self, actor_id: UUID, prefix: str, command: BlockUser, token: str) -> UserBlock:
        confirmation = await self.confirmations.consume(token, actor_id, "block_user", command)
        block = await self.blocks.block(
            command.user_id,
            actor_id=actor_id,
            token_prefix=prefix,
            expires_at=confirmation.block_expires_at,
            internal_note=command.internal_note,
            public_reason=command.public_reason,
            expected=BlockSnapshot.model_validate(confirmation.snapshot),
        )
        self._log("block_user", actor_id, command.user_id)
        return block

    async def unblock(self, actor_id: UUID, prefix: str, command: UnblockUser) -> UserBlock:
        block = await self.blocks.unblock(
            command.user_id, actor_id=actor_id, token_prefix=prefix, note=command.note
        )
        if block is None:
            raise AdminMutationError("Active block not found")
        self._log("unblock_user", actor_id, command.user_id)
        return block

    async def preview_set_tier(self, actor_id: UUID, command: SetUserTier) -> SetTierPreview:
        state = await self.tiers.user_tiers(command.user_id, command.tier_code)
        ticket = await self.confirmations.issue(
            actor_id, "set_user_tier", command, state.model_dump(mode="json")
        )
        return SetTierPreview(
            **ticket.model_dump(), command=command, before=state.before, after=state.after
        )

    async def set_tier(
        self, actor_id: UUID, prefix: str, command: SetUserTier, token: str
    ) -> UserTiers:
        confirmation = await self.confirmations.consume(token, actor_id, "set_user_tier", command)
        state = UserTiers.model_validate(confirmation.snapshot)
        result = await self.tiers.set_user_tier(
            state, self._audit(actor_id, prefix, "set_user_tier", "user", str(command.user_id))
        )
        self._log("set_user_tier", actor_id, command.user_id)
        return result

    async def preview_update_tier(self, actor_id: UUID, command: UpdateTier) -> UpdateTierPreview:
        state = await self.tiers.get(command.code)
        if state is None:
            raise AdminMutationError("Tier not found")
        after = patched_tier(state, command)
        count = await self.tiers.count_users(state.id)
        ticket = await self.confirmations.issue(
            actor_id, "update_tier", command, state.model_dump(mode="json")
        )
        return UpdateTierPreview(
            **ticket.model_dump(),
            command=command,
            before=state,
            after=after,
            affected_users_at_preview=count,
        )

    async def update_tier(
        self, actor_id: UUID, prefix: str, command: UpdateTier, token: str
    ) -> TierUpdate:
        confirmation = await self.confirmations.consume(token, actor_id, "update_tier", command)
        result = await self.tiers.update_tier(
            TierState.model_validate(confirmation.snapshot),
            command,
            self._audit(actor_id, prefix, "update_tier", "tier", command.code),
        )
        self._log("update_tier", actor_id, command.code)
        return result

    def _audit(
        self, actor_id: UUID, prefix: str, action: str, target_type: str, target_id: str
    ) -> AdminAuditEntry:
        return AdminAuditEntry(
            id=uuid4(),
            at=self.clock(),
            actor_id=actor_id,
            token_prefix=prefix,
            action=action,
            target_type=target_type,
            target_id=target_id,
            before=None,
            after=None,
        )

    @staticmethod
    def _log(action: str, actor_id: UUID, target: UUID | str) -> None:
        _LOG.info("admin_action action=%s actor=%s target=%s", action, actor_id, target)
