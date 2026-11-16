"""Repository and migration tests against a real Postgres (the compose one, DB ``mockint_test``).

Skipped when Postgres is unreachable, so ``pytest`` still works without docker compose.
"""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from mockint.adapters.postgres.db import create_engine as create_async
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
from mockint.config import Settings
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

_user: type[UserRepository] = PostgresUserRepository
_cv: type[CVRepository] = PostgresCVRepository
_sessions: type[SessionRepository] = PostgresSessionRepository
_turns: type[TurnRepository] = PostgresTurnRepository
_reports: type[ReportRepository] = PostgresReportRepository
_levels: type[LevelHistoryRepository] = PostgresLevelHistoryRepository

SERVER_DIR = Path(__file__).resolve().parents[1]
TEST_DB = "mockint_test"
USER = uuid.UUID("00000000-0000-4000-8000-0000000000aa")
OTHER = uuid.UUID("00000000-0000-4000-8000-0000000000bb")
CONFIG = SessionConfig(
    scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
).snapshot()


def _alembic(url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def test_url() -> str:
    base = make_url(Settings().database_url)
    admin = base.set(drivername="postgresql").set(database="postgres")
    try:
        with psycopg.connect(admin.render_as_string(hide_password=False), autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,))
            if exists.fetchone() is None:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB)))
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres is unreachable: {exc}")
    return base.set(database=TEST_DB).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated_url(test_url: str) -> str:
    cfg = _alembic(test_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return test_url


@pytest.fixture
async def engine(migrated_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async(migrated_url)
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield engine
    await engine.dispose()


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
    cfg = _alembic(migrated_url)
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
