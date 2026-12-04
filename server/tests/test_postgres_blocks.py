import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.postgres.admin import PostgresAdminDirectory
from mockint.adapters.postgres.admin_audit import PostgresAdminAudit
from mockint.adapters.postgres.blocks import PostgresBlocks
from mockint.adapters.postgres.repositories import PostgresSessionRepository, PostgresUserRepository
from mockint.adapters.postgres.tables import AuthAccountRow, SessionRow, UserBlockRow, UserRow
from mockint.application.blocks import BlockService
from mockint.domain.blocks import AlreadyBlockedError, UserBlockedError
from mockint.domain.records import SessionStatus
from mockint.domain.session import SessionConfig
from mockint.ports.notifications import UserNotifier

NOW = datetime(2026, 12, 3, tzinfo=UTC)
CONFIG = SessionConfig(
    scope=["python"], tech_level="middle", language_level="B1", duration_min=5
).snapshot()


async def setup(
    engine: AsyncEngine,
) -> tuple[PostgresBlocks, PostgresSessionRepository, BlockService, UUID]:
    db = async_sessionmaker(engine)
    user = uuid4()
    await PostgresUserRepository(db).ensure(user)
    blocks = PostgresBlocks(db, lambda: NOW)
    return (
        blocks,
        PostgresSessionRepository(db, lambda: NOW),
        BlockService(blocks, clock=lambda: NOW),
        user,
    )


async def test_blocks_audit_history_and_rollback(engine: AsyncEngine) -> None:
    blocks, sessions, service, user = await setup(engine)
    record = await sessions.create(user, CONFIG)
    block = await service.block(
        user,
        actor_id=user,
        token_prefix="prefix",
        expires_at=None,
        internal_note="secret",
        public_reason="reason",
    )
    with pytest.raises(AlreadyBlockedError):
        await service.block(
            user, actor_id=user, token_prefix="prefix", expires_at=None, internal_note="secret"
        )
    for _ in range(2):
        with pytest.raises(UserBlockedError):
            await sessions.reserve(user, record.id, None)
    with pytest.raises(UserBlockedError):
        await sessions.create(user, CONFIG)
    assert (await sessions.get(user, record.id)).reserved_at is None  # type: ignore[union-attr]
    await sessions.set_status(user, record.id, SessionStatus.ACTIVE)
    assert await sessions.reserve(user, record.id, None)  # ongoing session may reconnect
    lifted = await service.unblock(user, actor_id=user, token_prefix="prefix", note="private lift")
    assert lifted
    assert lifted.lifted_at == NOW
    assert await service.unblock(user, actor_id=user, token_prefix="prefix") is None
    assert len(await blocks.history(user, limit=50)) == 1
    audit = PostgresAdminAudit(async_sessionmaker(engine))
    entries = await audit.list(limit=50)
    assert {e.action for e in entries} == {"block_user", "unblock_user"}
    assert all(
        e.target_type == "user" and e.target_id == str(user) and e.actor_id == user for e in entries
    )
    assert all(e.after is not None and e.after["id"] == str(block.id) for e in entries)
    assert "secret" not in str(entries)
    assert "private lift" not in str(entries)
    assert len(await audit.list(limit=50, after=(entries[0].at, entries[0].id))) == 1
    await sessions.create(user, CONFIG)
    # Failure in the audit INSERT must roll back the mutation and suppress notification.
    notifier = AsyncMock(spec=UserNotifier)
    failed = BlockService(blocks, notifier, clock=lambda: NOW)
    with pytest.raises(DataError):
        await failed.block(
            user, actor_id=user, token_prefix="x" * 17, expires_at=None, internal_note="x"
        )
    assert await blocks.active(user, NOW) is None
    assert len(await blocks.history(user, limit=50)) == 1
    notifier.account_blocked.assert_not_awaited()
    assert len(await audit.list(limit=50)) == 2


async def test_unblock_rolls_back_if_audit_fails(engine: AsyncEngine) -> None:
    blocks, _, service, user = await setup(engine)
    block = await service.block(
        user, actor_id=user, token_prefix="valid", expires_at=None, internal_note="private"
    )
    with pytest.raises(DataError):
        await service.unblock(user, actor_id=user, token_prefix="x" * 17)
    assert await blocks.active(user, NOW) == block
    assert len(await PostgresAdminAudit(async_sessionmaker(engine)).list(limit=50)) == 1


async def test_expired_blocks_and_existing_reservation(engine: AsyncEngine) -> None:
    blocks, sessions, service, user = await setup(engine)
    record = await sessions.create(user, CONFIG)
    await sessions.reserve(user, record.id, None)
    await service.block(
        user,
        actor_id=user,
        token_prefix="x",
        expires_at=NOW + timedelta(seconds=1),
        internal_note="x",
    )
    with pytest.raises(UserBlockedError):
        await sessions.reserve(user, record.id, None)
    later = PostgresSessionRepository(
        async_sessionmaker(engine), lambda: NOW + timedelta(seconds=1)
    )
    assert await later.reserve(user, record.id, None)
    assert await later.create(user, CONFIG)
    assert await blocks.active(user, NOW + timedelta(seconds=1)) is None


async def wait_for_lock_waiters(engine: AsyncEngine, blocker: int, count: int) -> None:
    async with asyncio.timeout(5):
        while True:
            async with engine.connect() as conn:
                waiting = await conn.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND datname=current_database() "
                        "AND pid <> :pid"
                    ),
                    {"pid": blocker},
                )
            if waiting == count:
                return
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("operation", ["create", "reserve"])
@pytest.mark.parametrize("block_first", [True, False])
async def test_block_session_serialization(
    engine: AsyncEngine, operation: str, block_first: bool
) -> None:
    _, sessions, service, user = await setup(engine)
    record = await sessions.create(user, CONFIG)

    async def session_operation() -> object:
        if operation == "create":
            return await sessions.create(user, CONFIG)
        return await sessions.reserve(user, record.id, None)

    async def block_operation() -> object:
        return await service.block(
            user, actor_id=user, token_prefix="x", expires_at=None, internal_note="x"
        )

    tasks = []
    async with engine.connect() as lock:
        tx = await lock.begin()
        blocker = await lock.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(blocker, int)
        await lock.execute(text('SELECT id FROM "user" WHERE id=:id FOR UPDATE'), {"id": user})
        try:
            calls = (
                (block_operation, session_operation)
                if block_first
                else (session_operation, block_operation)
            )
            for index, call in enumerate(calls):
                tasks.append(asyncio.create_task(call()))
                await wait_for_lock_waiters(engine, blocker, index + 1)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            await tx.rollback()
    outcomes = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 5)
    if block_first:
        assert isinstance(outcomes[1], UserBlockedError)
    else:
        assert all(not isinstance(outcome, BaseException) for outcome in outcomes)
    async with engine.connect() as conn:
        assert await conn.scalar(select(func.count()).select_from(SessionRow)) == (
            1 if block_first or operation == "reserve" else 2
        )


async def test_admin_directory_verified_email_only(engine: AsyncEngine) -> None:
    db = async_sessionmaker(engine)
    users = [uuid4(), uuid4()]
    for user in users:
        await PostgresUserRepository(db).ensure(user)
    async with db.begin() as conn:
        conn.add_all(
            [
                AuthAccountRow(email="Admin@Example.com", user_id=users[0], password_hash="x"),
                AuthAccountRow(
                    email="unverified@example.com",
                    user_id=users[1],
                    password_hash="x",
                    verification_id=uuid4(),
                ),
            ]
        )
    directory = PostgresAdminDirectory(
        db, frozenset({"admin@example.com", "unverified@example.com"})
    )
    assert await directory.is_admin(users[0])
    assert not await directory.is_admin(users[1])
    assert not await directory.is_admin(uuid4())
    assert not await PostgresAdminDirectory(db, frozenset()).is_admin(users[0])


@pytest.mark.parametrize("operation", ["create", "reserve"])
async def test_expiration_is_evaluated_after_waiting_for_user_lock(
    engine: AsyncEngine, operation: str
) -> None:
    _, sessions, service, user = await setup(engine)
    record = await sessions.create(user, CONFIG)
    await service.block(
        user,
        actor_id=user,
        token_prefix="x",
        expires_at=NOW + timedelta(seconds=1),
        internal_note="x",
    )
    now = [NOW]
    repository = PostgresSessionRepository(async_sessionmaker(engine), lambda: now[0])
    async with engine.connect() as lock:
        tx = await lock.begin()
        pid = await lock.scalar(text("SELECT pg_backend_pid()"))
        assert isinstance(pid, int)
        await lock.execute(text('SELECT id FROM "user" WHERE id=:id FOR UPDATE'), {"id": user})
        task = asyncio.create_task(
            repository.create(user, CONFIG)
            if operation == "create"
            else repository.reserve(user, record.id, None)
        )
        try:
            await wait_for_lock_waiters(engine, pid, 1)
            now[0] += timedelta(seconds=1)
        except BaseException:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        finally:
            await tx.rollback()
    assert await asyncio.wait_for(task, 5)


async def test_admin_directory_uses_the_same_unicode_casefold_as_rest(engine: AsyncEngine) -> None:
    db = async_sessionmaker(engine)
    user = uuid4()
    await PostgresUserRepository(db).ensure(user)
    async with db.begin() as conn:
        conn.add(AuthAccountRow(email="Straße@example.com", user_id=user, password_hash="x"))
    assert await PostgresAdminDirectory(db, frozenset({"strasse@example.com"})).is_admin(user)


async def test_block_expiry_constraint_and_deleted_actor(engine: AsyncEngine) -> None:
    blocks, _, service, user = await setup(engine)
    db = async_sessionmaker(engine)
    actor = uuid4()
    await PostgresUserRepository(db).ensure(actor)
    with pytest.raises(IntegrityError):
        async with db.begin() as conn:
            conn.add(
                UserBlockRow(
                    id=uuid4(),
                    user_id=user,
                    created_by=actor,
                    created_at=NOW,
                    expires_at=NOW,
                    internal_note="invalid",
                )
            )
    record = await service.block(
        user, actor_id=actor, token_prefix="test", expires_at=None, internal_note="private"
    )
    await service.unblock(user, actor_id=actor, token_prefix="test")
    async with db.begin() as conn:
        await conn.execute(delete(UserRow).where(UserRow.id == actor))
    history = await blocks.history(user, limit=50)
    assert history[0].id == record.id
    assert history[0].created_by is None
    assert history[0].lifted_by is None
    entries = await PostgresAdminAudit(db).list(limit=50)
    assert len(entries) == 2
    assert all(e.actor_id is None and e.target_id == str(user) for e in entries)
    async with db.begin() as conn:
        await conn.execute(delete(UserRow).where(UserRow.id == user))
    assert await blocks.history(user, limit=50) == []
    assert len(await PostgresAdminAudit(db).list(limit=50)) == 2
