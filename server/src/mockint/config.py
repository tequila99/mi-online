from pathlib import Path
from uuid import UUID

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://mockint:mockint@localhost:5433/mockint"

    livekit_url: str = "http://localhost:7880"
    livekit_public_url: str = "ws://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: SecretStr = SecretStr("")

    openrouter_api_key: SecretStr = SecretStr("")

    blob_root: Path = Path("./data/blobs")
    default_user_id: UUID = UUID("00000000-0000-4000-8000-000000000001")
