import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DataError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.memory_cache import InMemoryTtlCache
from mockint.adapters.postgres.admin_audit import PostgresAdminAudit
from mockint.adapters.postgres.blocks import PostgresBlocks
from mockint.adapters.postgres.repositories import PostgresUserRepository
from mockint.adapters.postgres.tables import AdminAuditRow, TierRow, UserRow
from mockint.adapters.postgres.tiers import PostgresTiers
from mockint.application.admin_mutations import AdminMutations
from mockint.application.blocks import BlockService
from mockint.application.confirmations import ConfirmationError, ConfirmationService
from mockint.domain.admin import AdminMutationError
from mockint.domain.admin_commands import BlockUser, SetUserTier, UnblockUser
from tests.test_postgres_blocks import wait_for_lock_waiters

AT = datetime(2026, 12, 3, 12, tzinfo=UTC)


async def setup(engine: AsyncEngine) -> tuple[AdminMutations, list[datetime], UUID, str]:
    factory = async_sessionmaker(engine)
    now = [AT]
    users = PostgresUserRepository(factory)
    user = uuid4()
    await users.ensure(user)
    blocks = PostgresBlocks(factory, lambda: now[0])
    code = f"t{uuid4().hex[:8]}"
    async with factory.begin() as db:
        source = TierRow(
            code=f"s{uuid4().hex[:8]}", name="Source tier", daily_minutes=30, max_session_minutes=15
        )
        db.add(source)
        db.add(TierRow(code=code, name="Target tier", daily_minutes=60, max_session_minutes=30))
        await db.flush()
        await db.execute(update(UserRow).where(UserRow.id == user).values(tier_id=source.id))
    return (
        AdminMutations(
            ConfirmationService(InMemoryTtlCache(), clock=lambda: now[0]),
            BlockService(blocks, clock=lambda: now[0]),
            blocks,
            users,
            PostgresTiers(factory, lambda: now[0]),
            clock=lambda: now[0],
        ),
        now,
        user,
        code,
    )


async def test_block_preview_uses_normalized_text_and_fixed_expiry(engine: AsyncEngine) -> None:
    service, now, user, _ = await setup(engine)
    cmd = BlockUser(
        user_id=user, duration_days=2, internal_note=" private ", public_reason=" reason "
    )
    preview = await service.preview_block(user, cmd)
    now[0] += timedelta(seconds=90)
    block = await service.block(user, "prefix", cmd, preview.confirmation)
    assert block.expires_at == preview.block_expires_at == AT + timedelta(days=2)
    assert block.internal_note == preview.command.internal_note == "private"
    assert block.public_reason == "reason"
    with pytest.raises(ConfirmationError):
        await service.block(user, "prefix", cmd, preview.confirmation)
    with pytest.raises(AdminMutationError, match="already blocked"):
        await service.preview_block(user, cmd)
    await service.unblock(user, "prefix", UnblockUser(user_id=user, note=" private lift "))
    with pytest.raises(AdminMutationError, match="Active block not found"):
        await service.unblock(user, "prefix", UnblockUser(user_id=user))
    entries = await PostgresAdminAudit(async_sessionmaker(engine)).list(limit=50)
    assert len(entries) == 2
    assert "private" not in str(entries)


async def test_block_errors_after_pop_consume_confirmation(engine: AsyncEngine) -> None:
    service, now, user, _ = await setup(engine)
    cmd = BlockUser(user_id=user, until=AT + timedelta(seconds=10), internal_note="note")
    ticket = await service.preview_block(user, cmd)
    now[0] += timedelta(seconds=11)
    with pytest.raises(AdminMutationError, match="future"):
        await service.block(user, "prefix", cmd, ticket.confirmation)
    with pytest.raises(ConfirmationError):
        await service.block(user, "prefix", cmd, ticket.confirmation)
    with pytest.raises(AdminMutationError, match="future"):
        await service.preview_block(user, cmd)
    cmd = BlockUser(user_id=user, internal_note="note")
    ticket = await service.preview_block(user, cmd)
    other = await service.preview_block(user, cmd)
    await service.block(user, "prefix", cmd, other.confirmation)
    await service.unblock(user, "prefix", UnblockUser(user_id=user))
    with pytest.raises(AdminMutationError, match="State changed"):
        await service.block(user, "prefix", cmd, ticket.confirmation)
    missing = cmd.model_copy(update={"user_id": uuid4()})
    with pytest.raises(AdminMutationError, match="User not found"):
        await service.preview_block(user, missing)


async def test_set_tier_checks_both_tier_snapshots_and_audits(engine: AsyncEngine) -> None:
    service, _, user, code = await setup(engine)
    cmd = SetUserTier(user_id=user, tier_code=f" {code} ")
    preview = await service.preview_set_tier(user, cmd)
    factory = async_sessionmaker(engine)
    async with factory.begin() as db:
        await db.execute(update(TierRow).where(TierRow.code == code).values(daily_minutes=90))
    with pytest.raises(AdminMutationError, match="State changed"):
        await service.set_tier(user, "prefix", cmd, preview.confirmation)
    preview = await service.preview_set_tier(user, cmd)
    async with factory.begin() as db:
        await db.execute(
            update(TierRow).where(TierRow.id == preview.before.id).values(name="Changed")
        )
    with pytest.raises(AdminMutationError, match="State changed"):
        await service.set_tier(user, "prefix", cmd, preview.confirmation)
    preview = await service.preview_set_tier(user, cmd)
    result = await service.set_tier(user, "prefix", cmd, preview.confirmation)
    assert result.before == preview.before
    assert result.after == preview.after
    assert (await service.users.profile(user)).tier.code == code
    with pytest.raises(AdminMutationError, match="already has"):
        await service.preview_set_tier(user, cmd)
    entries = await PostgresAdminAudit(factory).list(limit=50)
    assert len(entries) == 1
    assert entries[0].action == "set_user_tier"
    assert entries[0].before == preview.before.model_dump(mode="json")
    with pytest.raises(AdminMutationError, match="not found"):
        await service.preview_set_tier(user, SetUserTier(user_id=user, tier_code="missing"))


async def test_parallel_set_tier_has_one_winner_and_failed_audit_rolls_back(
    engine: AsyncEngine,
) -> None:
    service, _, user, code = await setup(engine)
    cmd = SetUserTier(user_id=user, tier_code=code)
    preview = await service.preview_set_tier(user, cmd)
    with pytest.raises(DataError):
        await service.set_tier(user, "x" * 17, cmd, preview.confirmation)
    assert (await service.users.profile(user)).tier.code != code
    with pytest.raises(ConfirmationError):
        await service.set_tier(user, "prefix", cmd, preview.confirmation)
    previews = [await service.preview_set_tier(user, cmd) for _ in range(2)]
    results = await asyncio.gather(
        *(service.set_tier(user, "prefix", cmd, p.confirmation) for p in previews),
        return_exceptions=True,
    )
    assert sum(isinstance(result, AdminMutationError) for result in results) == 1
    async with async_sessionmaker(engine)() as db:
        assert await db.scalar(select(func.count()).select_from(AdminAuditRow)) == 1


async def test_block_expiry_is_checked_after_waiting_for_lock(engine: AsyncEngine) -> None:
    service, now, user, _ = await setup(engine)
    cmd = BlockUser(user_id=user, until=AT + timedelta(seconds=1), internal_note="note")
    preview = await service.preview_block(user, cmd)
    async with engine.connect() as lock:
        tx = await lock.begin()
        pid = await lock.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(pid, int)
        await lock.execute(text('SELECT id FROM "user" WHERE id=:id FOR UPDATE'), {"id": user})
        task = asyncio.create_task(service.block(user, "prefix", cmd, preview.confirmation))
        try:
            await wait_for_lock_waiters(engine, pid, 1)
            now[0] += timedelta(seconds=1)
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        finally:
            await tx.rollback()
    with pytest.raises(AdminMutationError, match="future"):
        await asyncio.wait_for(task, 5)
    assert await service.block_repository.active(user, now[0]) is None
    assert await PostgresAdminAudit(async_sessionmaker(engine)).list(limit=50) == []


async def test_update_tier_counts_snapshots_and_audit(engine: AsyncEngine) -> None:
    from mockint.domain.admin_commands import UpdateTier

    service, _, user, code = await setup(engine)
    command = UpdateTier(code=f" {code} ", daily_minutes=90)
    preview = await service.preview_update_tier(user, command)
    assert preview.before.tier.daily_minutes == 60
    assert preview.after.tier.daily_minutes == 90
    assert preview.after.tier.max_session_minutes == 30
    assert preview.affected_users_at_preview == 0
    assignment = SetUserTier(user_id=user, tier_code=code)
    assign_preview = await service.preview_set_tier(user, assignment)
    await service.set_tier(user, "prefix", assignment, assign_preview.confirmation)
    result = await service.update_tier(user, "prefix", command, preview.confirmation)
    assert result.before == preview.before
    assert result.after == preview.after
    assert result.affected_users_at_apply == 1
    assert (await service.users.profile(user)).tier.daily_minutes == 90
    with pytest.raises(ConfirmationError):
        await service.update_tier(user, "prefix", command, preview.confirmation)
    audit = await PostgresAdminAudit(async_sessionmaker(engine)).list(
        limit=50, target_type="tier", target_id=code
    )
    assert len(audit) == 1
    assert audit[0].action == "update_tier"
    assert audit[0].before == result.before.model_dump(mode="json")
    assert audit[0].after == result.after.model_dump(mode="json")
    with pytest.raises(AdminMutationError, match="unchanged"):
        await service.preview_update_tier(user, command)
    with pytest.raises(AdminMutationError, match="not found"):
        await service.preview_update_tier(user, UpdateTier(code="missing", daily_minutes=60))


@pytest.mark.parametrize(
    "patch",
    [
        {"daily_minutes": 4},
        {"daily_minutes": 1441},
        {"max_session_minutes": 4},
        {"max_session_minutes": 61},
        {"daily_minutes": 20},
        {"daily_minutes": 60, "max_session_minutes": 30},
    ],
)
async def test_update_tier_effective_bounds(engine: AsyncEngine, patch: dict[str, int]) -> None:
    from mockint.domain.admin_commands import UpdateTier

    service, _, user, code = await setup(engine)
    with pytest.raises(AdminMutationError):
        await service.preview_update_tier(user, UpdateTier(code=code, **patch))
    state = await service.tiers.get(code)
    assert state is not None
    assert state.tier.daily_minutes == 60


@pytest.mark.parametrize("limits", [(5, 5), (1440, 1440)])
async def test_update_tier_accepts_boundary_values(
    engine: AsyncEngine, limits: tuple[int, int]
) -> None:
    from mockint.domain.admin_commands import UpdateTier

    service, _, user, code = await setup(engine)
    cmd = UpdateTier(code=code, daily_minutes=limits[0], max_session_minutes=limits[1])
    preview = await service.preview_update_tier(user, cmd)
    result = await service.update_tier(user, "prefix", cmd, preview.confirmation)
    assert (result.after.tier.daily_minutes, result.after.tier.max_session_minutes) == limits


@pytest.mark.parametrize(
    "patch",
    [
        {},
        {"daily_minutes": None},
        {"daily_minutes": True},
        {"daily_minutes": "60"},
        {"max_session_minutes": 30.0},
    ],
)
def test_update_tier_requires_nonempty_strict_integer_patch(patch: dict[str, object]) -> None:
    from pydantic import ValidationError

    from mockint.domain.admin_commands import UpdateTier

    with pytest.raises(ValidationError):
        UpdateTier.model_validate({"code": "free", **patch})


async def test_update_tier_stale_parallel_and_audit_rollback(engine: AsyncEngine) -> None:
    from mockint.domain.admin_commands import UpdateTier

    service, _, user, code = await setup(engine)
    cmd = UpdateTier(code=code, daily_minutes=90)
    preview = await service.preview_update_tier(user, cmd)
    factory = async_sessionmaker(engine)
    async with factory.begin() as db:
        await db.execute(update(TierRow).where(TierRow.code == code).values(name="Changed"))
    with pytest.raises(AdminMutationError, match="State changed"):
        await service.update_tier(user, "prefix", cmd, preview.confirmation)
    with pytest.raises(ConfirmationError):
        await service.update_tier(user, "prefix", cmd, preview.confirmation)
    preview = await service.preview_update_tier(user, cmd)
    with pytest.raises(DataError):
        await service.update_tier(user, "x" * 17, cmd, preview.confirmation)
    state = await service.tiers.get(code)
    assert state is not None
    assert state.tier.daily_minutes == 60
    assert await PostgresAdminAudit(factory).list(limit=50) == []
    tickets = [await service.preview_update_tier(user, cmd) for _ in range(2)]
    results = await asyncio.gather(
        *(service.update_tier(user, "prefix", cmd, ticket.confirmation) for ticket in tickets),
        return_exceptions=True,
    )
    assert sum(not isinstance(result, BaseException) for result in results) == 1
    assert sum(isinstance(result, AdminMutationError) for result in results) == 1
    assert len(await PostgresAdminAudit(factory).list(limit=50)) == 1
