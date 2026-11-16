from dataclasses import dataclass
from typing import cast

from fastapi import Request

from mockint.ports import (
    BlobStore,
    CVRepository,
    LevelHistoryRepository,
    PronunciationScorer,
    ReportRepository,
    SessionRepository,
    TurnRepository,
    UserRepository,
)


@dataclass(frozen=True, slots=True)
class Services:
    """Port implementations the API works with, provided by ``mockint.bootstrap``."""

    blob_store: BlobStore
    pronunciation: PronunciationScorer
    users: UserRepository
    cvs: CVRepository
    sessions: SessionRepository
    turns: TurnRepository
    reports: ReportRepository
    levels: LevelHistoryRepository


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)
