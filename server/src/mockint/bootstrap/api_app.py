import uvicorn
from fastapi import FastAPI

from mockint import __version__
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.null_pronunciation import NullPronunciationScorer
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresTurnRepository,
    PostgresUserRepository,
)
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.config import Settings


def build_services(settings: Settings) -> Services:
    # The engine connects lazily, so building services does not need a running Postgres.
    db = create_session_factory(create_engine(settings.database_url))
    return Services(
        blob_store=LocalBlobStore(settings.blob_root),
        pronunciation=NullPronunciationScorer(),
        users=PostgresUserRepository(db),
        cvs=PostgresCVRepository(db),
        sessions=PostgresSessionRepository(db),
        turns=PostgresTurnRepository(db),
        reports=PostgresReportRepository(db),
        levels=PostgresLevelHistoryRepository(db),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    return build_app(build_services(settings), version=__version__)


def main() -> None:
    uvicorn.run("mockint.bootstrap.api_app:create_app", factory=True, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
