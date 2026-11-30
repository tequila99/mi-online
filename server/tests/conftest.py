"""Shared fixtures: a migrated Postgres test database (``mockint_test`` on the compose server).

Tests that need it are skipped when Postgres is unreachable.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.postgres.db import create_engine
from mockint.adapters.postgres.tables import Base
from mockint.config import Settings

SERVER_DIR = Path(__file__).resolve().parents[1]
TEST_DB = "mockint_test"


def alembic_config(url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


@pytest.fixture(scope="session")
def test_url() -> str:
    base = make_url(Settings(_env_file=None).database_url)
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
    cfg = alembic_config(test_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return test_url


@pytest.fixture
async def engine(migrated_url: str) -> AsyncIterator[AsyncEngine]:
    """Async engine on a migrated database with all tables emptied."""
    engine = create_engine(migrated_url)
    async with engine.begin() as conn:
        tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables if t.name != "tier")
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    yield engine
    await engine.dispose()
