"""Repository and migration tests against a real Postgres (the compose one, DB ``mockint_test``).

Skipped when Postgres is unreachable, so ``pytest`` still works without docker compose.
"""

import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresTurnRepository,
    PostgresUserRepository,
)
from mockint.adapters.postgres.tables import Base
from mockint.domain.common import utc_now
from mockint.domain.records import (
    CVRecord,
    LevelHistoryRecord,
    ReportStatus,
    SessionStatus,
    TurnRecord,
)
from mockint.domain.session import SessionConfig
from mockint.domain.transcript import Word
from mockint.ports import (
    CVRepository,
    LevelHistoryRepository,
    ReportRepository,
    SessionRepository,
    TurnRepository,
    UserRepository,
)
from tests.conftest import alembic_config

_user: type[UserRepository] = PostgresUserRepository
_cv: type[CVRepository] = PostgresCVRepository
_sessions: type[SessionRepository] = PostgresSessionRepository
_turns: type[TurnRepository] = PostgresTurnRepository
_reports: type[ReportRepository] = PostgresReportRepository
_levels: type[LevelHistoryRepository] = PostgresLevelHistoryRepository

USER = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
OTHER = uuid.UUID("00000000-0000-4000-8000-0000000000bb")
CONFIG = SessionConfig(
    scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
).snapshot()


@pytest.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    factory = create_session_factory(engine)
    users = PostgresUserRepository(factory)
    await users.ensure(USER)
    await users.ensure(OTHER)
    return factory


def test_migrations_match_models(migrated_url: str) -> None:
    engine = create_engine(migrated_url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_downgrade_and_upgrade_roundtrip(migrated_url: str) -> None:
    cfg = alembic_config(migrated_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def test_user_ensure_is_idempotent(factory: async_sessionmaker[AsyncSession]) -> None:
    repo = PostgresUserRepository(factory)
    first = await repo.ensure(USER)
    assert (await repo.ensure(USER)).created_at == first.created_at


async def test_session_lifecycle(factory: async_sessionmaker[AsyncSession]) -> None:
    repo = PostgresSessionRepository(factory)
    created = await repo.create(USER, CONFIG)
    assert created.status is SessionStatus.CREATED
    assert created.config == CONFIG

    active = await repo.set_status(USER, created.id, SessionStatus.ACTIVE)
    assert active
    assert active.started_at is not None
    assert active.ended_at is None

    done = await repo.set_status(
        USER, created.id, SessionStatus.INTERRUPTED, end_reason="disconnect"
    )
    assert done
    assert done.ended_at is not None
    assert done.end_reason == "disconnect"
    assert done.started_at == active.started_at

    second = await repo.create(USER, CONFIG)
    assert [s.id for s in await repo.list_recent(USER)] == [second.id, created.id]
    assert await repo.list_recent(USER, limit=1, offset=1) == [done]


async def test_data_is_isolated_per_user(factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = PostgresSessionRepository(factory)
    created = await sessions.create(USER, CONFIG)
    assert await sessions.get(OTHER, created.id) is None
    assert await sessions.list_recent(OTHER) == []
    assert await sessions.set_status(OTHER, created.id, SessionStatus.ACTIVE) is None


async def test_turns_are_ordered_and_seq_is_unique(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    session = await PostgresSessionRepository(factory).create(USER, CONFIG)
    turns = PostgresTurnRepository(factory)

    def turn(seq: int, role: str = "user") -> TurnRecord:
        return TurnRecord(
            id=uuid.uuid4(),
            session_id=session.id,
            user_id=USER,
            seq=seq,
            role=role,
            text=f"turn {seq}",
            language="en",
            words=[Word(text="um", start_ms=10, end_ms=40, confidence=0.9)],
            audio_key=f"sessions/{session.id}/turn-{seq:04d}.wav",
            started_ms=0,
            ended_ms=100,
            created_at=utc_now(),
        )

    await turns.add(turn(1))
    await turns.add(turn(0, "agent"))
    with pytest.raises(ValueError, match="already exists"):
        await turns.add(turn(1))

    stored = await turns.list_for_session(USER, session.id)
    assert [t.seq for t in stored] == [0, 1]
    assert stored[1].words == [Word(text="um", start_ms=10, end_ms=40, confidence=0.9)]
    assert await turns.list_for_session(OTHER, session.id) == []


async def test_cv_roundtrip_and_update(factory: async_sessionmaker[AsyncSession]) -> None:
    repo = PostgresCVRepository(factory)
    cv = CVRecord(
        id=uuid.uuid4(), user_id=USER, filename="cv.pdf", blob_key="cv/x.pdf", created_at=utc_now()
    )
    await repo.add(cv)
    assert await repo.get(USER, cv.id) == cv
    assert await repo.get(OTHER, cv.id) is None
    assert await repo.list_names(USER) == [(cv.id, cv.filename, cv.filename)]
    assert await repo.list_names(OTHER) == []

    updated = await repo.update_parsed(USER, cv.id, text="text", profile={"grade": "senior"})
    assert updated
    assert updated.profile == {"grade": "senior"}

    session = await PostgresSessionRepository(factory).create(USER, CONFIG, cv_id=cv.id)
    assert session.cv_id == cv.id


async def test_report_versions_accumulate(factory: async_sessionmaker[AsyncSession]) -> None:
    session = await PostgresSessionRepository(factory).create(USER, CONFIG)
    repo = PostgresReportRepository(factory)

    report = await repo.get_or_create(USER, session.id)
    assert report.status is ReportStatus.PENDING
    assert (await repo.get_or_create(USER, session.id)).id == report.id

    v1 = await repo.add_version(USER, session.id, prompt_version="p1", model="m", body={"a": 1})
    v2 = await repo.add_version(USER, session.id, prompt_version="p2", model="m", body={"a": 2})
    assert (v1.version, v2.version) == (1, 2)
    assert [v.prompt_version for v in await repo.versions(USER, session.id)] == ["p1", "p2"]
    assert await repo.versions(OTHER, session.id) == []

    ready = await repo.set_status(USER, session.id, ReportStatus.READY, partial=True)
    assert ready
    assert ready.status is ReportStatus.READY
    assert ready.partial
    assert [r.id for r in await repo.list_recent(USER)] == [report.id]

    with pytest.raises(KeyError):
        await repo.add_version(USER, uuid.uuid4(), prompt_version="p", model="m", body={})


async def test_level_history_filters(factory: async_sessionmaker[AsyncSession]) -> None:
    session = await PostgresSessionRepository(factory).create(USER, CONFIG)
    repo = PostgresLevelHistoryRepository(factory)

    def entry(kind: str, subject: str, value: str) -> LevelHistoryRecord:
        return LevelHistoryRecord(
            id=uuid.uuid4(),
            user_id=USER,
            session_id=session.id,
            kind=kind,
            subject=subject,
            value=value,
            recorded_at=utc_now(),
        )

    await repo.add_many([entry("language", "cefr", "B2"), entry("technical", "postgres", "7")])
    assert len(await repo.list_for_user(USER)) == 2
    only = await repo.list_for_user(USER, kind="language")
    assert [e.value for e in only] == ["B2"]
    assert await repo.list_for_user(OTHER) == []


async def test_quota_reservation_race_and_soft_delete(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    import asyncio
    from datetime import timedelta

    from mockint.domain.quota import QuotaExceeded, day_bounds, snapshot

    repo = PostgresSessionRepository(factory)
    tier = (await PostgresUserRepository(factory).profile(USER)).tier
    config = CONFIG.model_copy(update={"duration_min": 10})
    first, second = await repo.create(USER, config), await repo.create(USER, config)
    assert await repo.list_for_quota(USER, *day_bounds(utc_now())) == []
    results = await asyncio.gather(
        repo.reserve(USER, first.id, tier),
        repo.reserve(USER, second.id, tier),
        return_exceptions=True,
    )
    assert sum(isinstance(r, QuotaExceeded) for r in results) == 1
    winner = first if not isinstance(results[0], Exception) else second
    repeated = await repo.reserve(USER, winner.id, tier)
    assert repeated
    assert repeated.reserved_at
    await repo.set_status(USER, winner.id, SessionStatus.ACTIVE)
    active = await repo.get(USER, winner.id)
    assert active
    assert active.started_at
    ended = active.started_at + timedelta(minutes=2)
    await repo.set_status(USER, winner.id, SessionStatus.INTERRUPTED, ended_at=ended)
    assert await repo.delete(USER, winner.id)
    now = utc_now()
    quota = snapshot(tier, await repo.list_for_quota(USER, *day_bounds(now)), now)
    assert quota.used_today_min == 2
    assert quota.allowed_max_min == 10
    assert await repo.reserve(OTHER, second.id, tier) is None


async def _move_reservation(
    factory: async_sessionmaker[AsyncSession], session_id: uuid.UUID, reserved_at: object
) -> None:
    from sqlalchemy import text

    async with factory.begin() as db:
        await db.execute(
            text("UPDATE session SET reserved_at = :at WHERE id = :id"),
            {"at": reserved_at, "id": session_id},
        )


async def test_unused_reservation_is_released_and_a_started_one_is_kept(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import timedelta

    repo = PostgresSessionRepository(factory)
    tier = (await PostgresUserRepository(factory).profile(USER)).tier
    config = CONFIG.model_copy(update={"duration_min": 10})
    unused, started = await repo.create(USER, config), await repo.create(USER, config)
    assert await repo.reserve(USER, unused.id, tier)
    long_ago = utc_now() - timedelta(hours=2)
    await _move_reservation(factory, unused.id, long_ago)

    assert await repo.release_stale_reservations(utc_now() - timedelta(hours=1)) == 1
    released = await repo.get(USER, unused.id)
    assert released
    assert released.reserved_at is None
    # The freed minutes let another interview start; the started one stays counted.
    assert await repo.reserve(USER, started.id, tier)
    await repo.set_status(USER, started.id, SessionStatus.ACTIVE)
    await _move_reservation(factory, started.id, long_ago)
    assert await repo.release_stale_reservations(utc_now()) == 0


async def test_reissued_token_extends_the_reservation_within_the_day(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import timedelta

    from mockint.domain.quota import day_bounds

    repo = PostgresSessionRepository(factory)
    tier = (await PostgresUserRepository(factory).profile(USER)).tier
    record = await repo.create(USER, CONFIG.model_copy(update={"duration_min": 10}))
    assert await repo.reserve(USER, record.id, tier)
    earlier = max(day_bounds(utc_now())[0], utc_now() - timedelta(minutes=30))
    await _move_reservation(factory, record.id, earlier)

    # The quota is used up by this very session, yet a repeated token is not refused.
    again = await repo.reserve(USER, record.id, tier)
    assert again
    assert again.reserved_at
    assert again.reserved_at > earlier


async def test_reservation_from_an_earlier_day_is_checked_again(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    from datetime import timedelta

    from mockint.domain.quota import QuotaExceeded

    repo = PostgresSessionRepository(factory)
    tier = (await PostgresUserRepository(factory).profile(USER)).tier
    config = CONFIG.model_copy(update={"duration_min": 10})
    yesterday, today = await repo.create(USER, config), await repo.create(USER, config)
    assert await repo.reserve(USER, yesterday.id, tier)
    await _move_reservation(factory, yesterday.id, utc_now() - timedelta(days=1))
    assert await repo.reserve(USER, today.id, tier)

    with pytest.raises(QuotaExceeded):
        await repo.reserve(USER, yesterday.id, tier)
    assert await repo.reserve(USER, yesterday.id, None)


async def test_start_counts_a_session_whose_reservation_was_released(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = PostgresSessionRepository(factory)
    record = await repo.create(USER, CONFIG)
    await repo.set_status(USER, record.id, SessionStatus.ACTIVE)
    active = await repo.get(USER, record.id)
    assert active
    assert active.reserved_at == active.started_at


def test_tier_migration_backfills_existing_users_and_sessions(migrated_url: str) -> None:
    import json

    from sqlalchemy import text

    cfg = alembic_config(migrated_url)
    command.downgrade(cfg, "0007")
    engine = create_engine(migrated_url)
    uid, sid = uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(text('INSERT INTO "user" (id) VALUES (:id)'), {"id": uid})
            conn.execute(
                text(
                    "INSERT INTO session (id, user_id, config, status, started_at) "
                    "VALUES (:id, :uid, CAST(:config AS jsonb), 'active', now())"
                ),
                {"id": sid, "uid": uid, "config": json.dumps(CONFIG.model_dump())},
            )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            assert (
                conn.execute(
                    text(
                        'SELECT tier.code FROM "user" JOIN tier ON tier.id = "user".tier_id '
                        'WHERE "user".id=:id'
                    ),
                    {"id": uid},
                ).scalar_one()
                == "free"
            )
            assert (
                conn.execute(
                    text("SELECT reserved_at = started_at FROM session WHERE id=:id"), {"id": sid}
                ).scalar_one()
                is True
            )
        command.downgrade(cfg, "0007")
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
