import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from mockint.adapters.memory_cache import InMemoryTtlCache
from mockint.application.confirmations import ConfirmationError, ConfirmationService, args_hash
from mockint.domain.admin_commands import BlockUser

AT = datetime(2026, 12, 3, 12, tzinfo=UTC)


def command(**kwargs: object) -> BlockUser:
    return BlockUser.model_validate({"user_id": uuid4(), "internal_note": "note"} | kwargs)


def test_normalization_is_shared_by_hash_and_command() -> None:
    user = uuid4()
    first = command(
        user_id=str(user).upper(),
        internal_note=" note ",
        public_reason="  ",
        until="2026-12-04T15:00:00+03:00",
    )
    second = command(user_id=user, until="2026-12-04T12:00:00Z")
    assert first == second
    assert args_hash(first) == args_hash(second)
    assert first.internal_note == "note"
    assert first.public_reason is None
    assert args_hash(first) != args_hash(second.model_copy(update={"internal_note": "other"}))


@pytest.mark.parametrize(
    "values",
    [
        {"internal_note": " "},
        {"internal_note": "x" * 1001},
        {"public_reason": "x" * 501},
        {"duration_days": 0},
        {"duration_days": 3651},
        {"duration_days": True},
        {"duration_days": 1.0},
        {"duration_days": 1, "until": AT},
        {"until": AT.replace(tzinfo=None)},
    ],
)
def test_block_command_rejects_invalid_values(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        command(**values)


async def test_consume_is_one_use_and_bound_to_actor_action_and_arguments() -> None:
    cache = InMemoryTtlCache()
    service = ConfirmationService(cache, clock=lambda: AT)
    actor, cmd = uuid4(), command()
    for wrong_actor, action, other in [
        (uuid4(), "block_user", cmd),
        (actor, "set_user_tier", cmd),
        (actor, "block_user", cmd.model_copy(update={"internal_note": "other"})),
    ]:
        ticket = await service.issue(actor, "block_user", cmd, {})
        with pytest.raises(ConfirmationError):
            await service.consume(ticket.confirmation, wrong_actor, action, other)  # type: ignore[arg-type]
        with pytest.raises(ConfirmationError):
            await service.consume(ticket.confirmation, actor, "block_user", cmd)
    ticket = await service.issue(
        actor, "block_user", cmd, {"id": "state"}, block_expires_at=AT + timedelta(days=2)
    )
    results = await asyncio.gather(
        *(service.consume(ticket.confirmation, actor, "block_user", cmd) for _ in range(10)),
        return_exceptions=True,
    )
    assert sum(not isinstance(result, Exception) for result in results) == 1
    assert sum(isinstance(result, ConfirmationError) for result in results) == 9


async def test_expiry_eviction_restart_and_cache_errors_fail_closed() -> None:
    now = [AT]
    ticks = [0.0]
    cache = InMemoryTtlCache(max_keys=1, clock=lambda: ticks[0])
    service = ConfirmationService(cache, ttl_s=10, clock=lambda: now[0])
    actor, cmd = uuid4(), command()
    first = await service.issue(actor, "block_user", cmd, {})
    second = await service.issue(actor, "block_user", cmd, {})
    with pytest.raises(ConfirmationError):
        await service.consume(first.confirmation, actor, "block_user", cmd)
    now[0] += timedelta(seconds=10)  # Even a cache returning expired data cannot revive it.
    with pytest.raises(ConfirmationError):
        await service.consume(second.confirmation, actor, "block_user", cmd)
    third = await service.issue(actor, "block_user", cmd, {})
    ticks[0] = 10
    with pytest.raises(ConfirmationError):
        await service.consume(third.confirmation, actor, "block_user", cmd)
    cache = AsyncMock()
    cache.set.side_effect = cache.pop.side_effect = RuntimeError("secret-token secret-note")
    broken = ConfirmationService(cache)
    with pytest.raises(ConfirmationError, match="new preview") as error:
        await broken.issue(actor, "block_user", cmd, {})
    assert "secret" not in str(error.value)
    with pytest.raises(ConfirmationError, match="new preview"):
        await broken.consume("secret-token", actor, "block_user", cmd)
