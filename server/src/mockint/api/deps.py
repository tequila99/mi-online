from dataclasses import dataclass
from typing import cast

from fastapi import Request

from mockint.ports import BlobStore, PronunciationScorer


@dataclass(frozen=True, slots=True)
class Services:
    """Port implementations the API works with, provided by ``mockint.bootstrap``."""

    blob_store: BlobStore
    pronunciation: PronunciationScorer


def get_services(request: Request) -> Services:
    return cast(Services, request.app.state.services)
