import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from mockint.domain.blocks import BlockSnapshot, UserBlock, UserBlockedError
from mockint.domain.common import utc_now
from mockint.ports.admin_audit import AdminAuditEntry
from mockint.ports.blocks import BlockRepository
from mockint.ports.notifications import UserNotifier


class BlockService:
    def __init__(
        self,
        repository: BlockRepository,
        notifier: UserNotifier | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.repository, self.notifier, self.clock = repository, notifier, clock
        self._tasks: set[asyncio.Task[None]] = set()

    async def ensure_not_blocked(self, user_id: UUID, now: datetime) -> None:
        block = await self.repository.active(user_id, now)
        if block:
            raise UserBlockedError(block.public_reason, block.expires_at)

    async def block(
        self,
        user_id: UUID,
        *,
        actor_id: UUID,
        token_prefix: str,
        expires_at: datetime | None,
        internal_note: str,
        public_reason: str | None = None,
        expected: BlockSnapshot | None = None,
    ) -> UserBlock:
        now = self.clock()
        block = UserBlock(
            id=uuid4(),
            user_id=user_id,
            created_at=now,
            created_by=actor_id,
            expires_at=expires_at,
            internal_note=internal_note,
            public_reason=public_reason,
        )
        audit = self._audit(actor_id, token_prefix, "block_user", user_id)
        block = await self.repository.block(block, audit, expected=expected)
        # The repository returns only after commit; rolled-back operations never notify.
        # Delivery is best-effort: a failed send or a restart before the task runs loses the
        # notice, and the block itself cannot be re-applied to resend it.
        if self.notifier is not None:
            task = asyncio.create_task(self._notify(self.notifier, block))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return block

    async def _notify(self, notifier: UserNotifier, block: UserBlock) -> None:
        try:
            await notifier.account_blocked(block.user_id, block.expires_at, block.public_reason)
        except Exception:
            logging.getLogger(__name__).warning(
                "block_notification_failed user_id=%s", block.user_id
            )

    async def unblock(
        self,
        user_id: UUID,
        *,
        actor_id: UUID,
        token_prefix: str,
        note: str | None = None,
    ) -> UserBlock | None:
        return await self.repository.unblock(
            user_id, actor_id, note, self._audit(actor_id, token_prefix, "unblock_user", user_id)
        )

    def _audit(self, actor_id: UUID, prefix: str, action: str, target: UUID) -> AdminAuditEntry:
        return AdminAuditEntry(
            id=uuid4(),
            at=self.clock(),
            actor_id=actor_id,
            token_prefix=prefix,
            action=action,
            target_type="user",
            target_id=str(target),
            before=None,
            after=None,
        )
