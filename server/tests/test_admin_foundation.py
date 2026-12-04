import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from mockint.adapters.memory_cache import InMemoryTtlCache
from mockint.application.admin_access import CachedAdminAccess
from mockint.application.blocks import BlockService
from mockint.domain.blocks import UserBlock, is_active
from mockint.ports.admin import AdminDirectory
from mockint.ports.blocks import BlockRepository
from mockint.ports.cache import TtlCache
from mockint.ports.notifications import UserNotifier

NOW = datetime(2026, 12, 3, tzinfo=UTC)


def block_record() -> UserBlock:
    return UserBlock(
        id=uuid4(),
        user_id=uuid4(),
        created_at=NOW,
        created_by=uuid4(),
        expires_at=None,
        internal_note="secret",
        public_reason=None,
    )


def test_active_block_status() -> None:
    block = block_record()
    assert is_active(block, NOW)
    assert is_active(block.model_copy(update={"expires_at": NOW + timedelta(seconds=1)}), NOW)
    assert not is_active(block.model_copy(update={"expires_at": NOW}), NOW)
    assert not is_active(block.model_copy(update={"lifted_at": NOW}), NOW)


async def test_cache_ttl_lru_and_atomic_pop() -> None:
    now = [0.0]
    cache = InMemoryTtlCache(2, lambda: now[0])
    await cache.set("a", "1", 10)
    await cache.set("b", "2", 10)
    assert await cache.get("a") == "1"
    await cache.set("c", "3", 10)
    assert await cache.get("b") is None
    await cache.set("a", "updated", 20)
    await cache.set("d", "4", 10)
    assert await cache.get("c") is None
    assert list(await asyncio.gather(cache.pop("a"), cache.pop("a"))) == ["updated", None]
    now[0] = 10
    assert await cache.get("d") is None
    await cache.set("expired", "value", 0)
    assert await cache.pop("expired") is None
    await cache.delete("missing")
    with pytest.raises(ValueError, match="positive"):
        InMemoryTtlCache(0)


async def test_admin_cache_fresh_expiry_and_failure() -> None:
    now = [0.0]
    directory = AsyncMock(spec=AdminDirectory)
    directory.is_admin.return_value = True
    service = CachedAdminAccess(directory, InMemoryTtlCache(clock=lambda: now[0]), 60)
    user = uuid4()
    assert await service.is_admin(user)
    directory.is_admin.return_value = False
    assert await service.is_admin(user)
    assert not await service.is_admin(user, fresh=True)
    directory.is_admin.return_value = True
    assert not await service.is_admin(user)
    now[0] = 60
    assert await service.is_admin(user)
    directory.is_admin.side_effect = RuntimeError("database unavailable")
    now[0] = 120
    assert not await service.is_admin(user)
    directory.is_admin.side_effect = None
    assert await service.is_admin(user)  # database error was not cached
    broken = AsyncMock(spec=TtlCache)
    broken.get.side_effect = broken.set.side_effect = RuntimeError("cache unavailable")
    assert await CachedAdminAccess(directory, broken).is_admin(user)


async def test_block_notification_only_after_success_and_best_effort() -> None:
    repository = AsyncMock(spec=BlockRepository)
    repository.block.side_effect = lambda block, audit, *, expected=None: block
    notifier = AsyncMock(spec=UserNotifier)
    notifier.account_blocked.side_effect = RuntimeError("delivery failed")
    service = BlockService(repository, notifier)
    user, actor = uuid4(), uuid4()
    await service.block(
        user,
        actor_id=actor,
        token_prefix="test",
        expires_at=None,
        internal_note="secret",
        public_reason="public",
    )
    service.notifier = None  # The scheduled delivery keeps its original notifier.
    await asyncio.gather(*service._tasks)
    notifier.account_blocked.assert_awaited_once_with(user, None, "public")
    notifier.reset_mock()
    repository.block.side_effect = RuntimeError("commit failed")
    with pytest.raises(RuntimeError, match="commit failed"):
        await service.block(
            user, actor_id=actor, token_prefix="test", expires_at=None, internal_note="secret"
        )
    assert not service._tasks
    notifier.account_blocked.assert_not_awaited()
