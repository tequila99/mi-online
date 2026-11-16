import uvicorn
from fastapi import FastAPI

from mockint import __version__
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.null_pronunciation import NullPronunciationScorer
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.config import Settings


def build_services(settings: Settings) -> Services:
    return Services(
        blob_store=LocalBlobStore(settings.blob_root),
        pronunciation=NullPronunciationScorer(),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    return build_app(build_services(settings), version=__version__)


def main() -> None:
    uvicorn.run("mockint.bootstrap.api_app:create_app", factory=True, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
