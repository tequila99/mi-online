from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.postgres.admin_audit import PostgresAdminAudit
from mockint.adapters.postgres.audit_rows import audit_row
from mockint.adapters.postgres.blocks import PostgresBlocks
from mockint.adapters.postgres.repositories import PostgresUserRepository
from mockint.adapters.postgres.tables import (
    AuthAccountRow,
    TelegramIdentityRow,
    UserBlockRow,
    UserRow,
)
from mockint.adapters.postgres.tiers import PostgresTiers
from mockint.ports.admin_audit import AdminAuditEntry

T0 = datetime(2026, 12, 1, 12, tzinfo=UTC)


async def _user(
    db: async_sessionmaker,  # type: ignore[type-arg]
    *,
    created: datetime,
    email: str | None = None,
    verified: bool = True,
    telegram: tuple[str | None, str | None] | None = None,
    user_id: UUID | None = None,
) -> UUID:
    user_id = user_id or uuid4()
    await PostgresUserRepository(db).ensure(user_id)
    async with db.begin() as session:
        await session.execute(
            update(UserRow).where(UserRow.id == user_id).values(created_at=created)
        )
        if email:
            session.add(
                AuthAccountRow(
                    email=email,
                    user_id=user_id,
                    password_hash="unused",
                    verification_id=None if verified else uuid4(),
                )
            )
        if telegram:
            session.add(
                TelegramIdentityRow(
                    user_id=user_id,
                    telegram_id=int(user_id) % 10**12,
                    username=telegram[0],
                    display_name=telegram[1],
                )
            )
    return user_id


async def test_list_users_search_order_and_cursor(engine: AsyncEngine) -> None:
    db = async_sessionmaker(engine)
    users = PostgresUserRepository(db)
    both = await _user(db, created=T0, email="both@example.com", telegram=("both_tg", "Both"))
    mail = await _user(db, created=T0 + timedelta(hours=1), email="100%_real@example.com")
    tg = await _user(db, created=T0 + timedelta(hours=1), telegram=("x_100", "Ann Smith"))
    bare = await _user(db, created=T0 + timedelta(hours=2))
    async with db.begin() as session:
        session.add_all(
            [
                UserBlockRow(user_id=bare, created_at=T0, internal_note="n"),
                UserBlockRow(
                    user_id=tg, created_at=T0, expires_at=T0 + timedelta(days=1), internal_note="n"
                ),
            ]
        )

    now = T0 + timedelta(hours=3)
    rows = await users.list_users(query="", limit=10, after=None, now=now)
    assert [r.user_id for r in rows] == [bare, *sorted([mail, tg], reverse=True), both]
    kinds = {r.user_id: r.account_kind for r in rows}
    assert kinds == {both: "both", mail: "email", tg: "telegram", bare: "none"}
    assert {r.user_id for r in rows if r.blocked} == {bare, tg}
    assert all(r.tier_code == "free" for r in rows)
    # The expiry is compared with the supplied clock, not the database time.
    later = await users.list_users(query="", limit=10, after=None, now=T0 + timedelta(days=2))
    assert {r.user_id for r in later if r.blocked} == {bare}

    # Keyset paging over equal created_at: no gaps, no duplicates.
    seen: list[UUID] = []
    after = None
    while True:
        page = await users.list_users(query="", limit=1, after=after, now=now)
        if not page:
            break
        seen.append(page[0].user_id)
        after = (page[0].created_at, page[0].user_id)
    assert seen == [r.user_id for r in rows]

    async def found(query: str) -> set[UUID]:
        return {
            r.user_id for r in await users.list_users(query=query, limit=10, after=None, now=now)
        }

    assert await found("BOTH") == {both}
    assert await found("100%") == {mail}  # % is literal
    assert await found("_100") == {tg}  # _ is literal
    assert await found("0%_") == {mail}
    assert await found("ann sm") == {tg}
    assert await found("nobody") == set()


async def test_details_and_tiers(engine: AsyncEngine) -> None:
    db = async_sessionmaker(engine)
    users = PostgresUserRepository(db)
    full = await _user(db, created=T0, email="a@example.com", verified=False, telegram=("u", None))
    bare = await _user(db, created=T0)
    card = await users.details(full)
    assert card is not None
    assert (card.email, card.email_verified, card.tier.code) == ("a@example.com", False, "free")
    assert card.telegram is not None
    assert card.telegram.username == "u"
    assert card.telegram.display_name is None
    empty = await users.details(bare)
    assert empty is not None
    assert (empty.email, empty.email_verified, empty.telegram) == (None, False, None)
    assert await users.details(uuid4()) is None

    tiers = await PostgresTiers(db).list_usage()
    assert {t.tier.code: t.users for t in tiers}["free"] == 2
    assert [t.tier.code for t in tiers] == sorted(t.tier.code for t in tiers)


async def test_block_history_pages(engine: AsyncEngine) -> None:
    db = async_sessionmaker(engine)
    user = await _user(db, created=T0)
    async with db.begin() as session:
        session.add_all(
            [
                UserBlockRow(user_id=user, created_at=T0, internal_note=str(i), lifted_at=T0)
                for i in range(3)
            ]
        )
    blocks = PostgresBlocks(db)
    first = await blocks.history(user, limit=2)
    rest = await blocks.history(user, limit=2, after=(first[-1].created_at, first[-1].id))
    assert len(first) == 2
    assert len(rest) == 1
    assert {b.id for b in first} | {b.id for b in rest} == {
        b.id for b in await blocks.history(user, limit=50)
    }


@pytest.mark.parametrize("page_size", [1, 2, 5])
async def test_audit_filters_and_equal_timestamps(engine: AsyncEngine, page_size: int) -> None:
    factory = async_sessionmaker(engine)
    audit = PostgresAdminAudit(factory)
    target = uuid4()
    for i in range(4):
        entry = AdminAuditEntry(
            id=uuid4(),
            at=T0,
            actor_id=None,
            token_prefix="p",
            action="block_user",
            target_type="user",
            target_id="",
            before=None,
            after=None,
        )
        async with factory.begin() as db:
            db.add(
                audit_row(
                    entry,
                    at=T0 if i < 3 else T0 - timedelta(days=1),
                    target_type="user" if i else "tier",
                    target_id=str(target) if i else "free",
                    before=None,
                    after={"i": i},
                )
            )
    everything = await audit.list(limit=50)
    assert [e.at for e in everything] == sorted((e.at for e in everything), reverse=True)
    collected = []
    after = None
    while page := await audit.list(limit=page_size, after=after):
        collected.extend(page)
        after = (page[-1].at, page[-1].id)
    assert [e.id for e in collected] == [e.id for e in everything]

    users = await audit.list(limit=50, target_type="user", target_id=str(target))
    assert len(users) == 3
    recent = await audit.list(limit=50, since=T0.astimezone(UTC))
    assert len(recent) == 3
    assert all(e.at >= T0 for e in recent)
