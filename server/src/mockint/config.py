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

    # Legacy owner key for API integrations. Open mode is available without JWT for local runs.
    api_key: SecretStr = SecretStr("")
    allow_unauthenticated: bool = False
    auth_jwt_secret: SecretStr = SecretStr("")
    app_url: str = "http://localhost:9000"
    notisend_api_key: SecretStr = SecretStr("")
    from_email: str = ""

    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    cv_parser_model: str = "google/gemini-2.5-flash-lite"
    cv_max_bytes: int = 5 * 1024 * 1024
    livekit_token_ttl_s: int = 3600

    blob_root: Path = Path("./data/blobs")
    default_user_id: UUID = UUID("00000000-0000-4000-8000-000000000001")

    # Voice loop (ADR-003). speaches serves both STT and TTS via an OpenAI-compatible API.
    speech_base_url: str = "http://localhost:8100/v1"
    speech_api_key: SecretStr = SecretStr("not-needed")
    stt_model: str = "deepdml/faster-whisper-large-v3-turbo-ct2"
    # Language hint for the live loop: skips Whisper language detection (~0.24 s) and its
    # misfires on accented English. Switching to Russian is detected separately (S4).
    stt_language: str | None = "en"
    stt_no_speech_threshold: float = 0.6
    stt_logprob_threshold: float = -1.0
    tts_model: str = "speaches-ai/Kokoro-82M-v1.0-ONNX"
    tts_voice: str = "af_heart"
    tts_speed: float = 1.0
    interviewer_model: str = "google/gemini-2.5-flash-lite"
    # Tried by OpenRouter when the primary model fails, e.g. 429 from a shared upstream pool.
    interviewer_fallback_models: list[str] = [
        "google/gemini-3.1-flash-lite",
        "meta-llama/llama-4-maverick",
    ]

    # Post-session evaluator (plan S6): two independent passes with their own models.
    evaluator_language_model: str = "google/gemini-2.5-flash"
    evaluator_technical_model: str = "google/gemini-2.5-flash"
    # Session resilience (plan S7).
    reconnect_window_s: float = 300.0  # how long a dropped candidate may come back
    session_stale_s: float = 900.0  # an "active" session silent this long lost its agent
    reap_interval_s: float = 60.0

    job_lease_s: float = 300.0
    job_max_attempts: int = 3
    job_backoff_s: float = 30.0
    job_poll_s: float = 2.0

    vad_min_silence_s: float = 0.35
    endpointing_min_s: float = 0.5
    endpointing_max_s: float = 3.0
    preemptive_generation: bool = True

    # Used when a room carries no SessionConfig in its metadata (before S3 creates sessions).
    dev_session_config: str = (
        '{"scope": ["backend", "postgres", "system design"], '
        '"tech_level": "senior", "language_level": "B2", "duration_min": 15}'
    )
