from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+psycopg://mockint:mockint@localhost:5433/mockint"

    livekit_url: str = "http://localhost:7880"
    livekit_public_url: str = "ws://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: SecretStr = SecretStr("")

    # One provider for every model call (ADR-004): speech recognition, LLM and speech synthesis.
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"

    # Legacy owner key for API integrations. Open mode is available without JWT for local runs.
    api_key: SecretStr = SecretStr("")
    allow_unauthenticated: bool = False
    auth_jwt_secret: SecretStr = SecretStr("")
    app_url: str = "http://localhost:9000"
    notisend_api_key: SecretStr = SecretStr("")
    from_email: str = ""
    # Comma-separated emails allowed to register and sign in; empty closes the sign-in.
    auth_allowed_emails: str = ""
    # Comma-separated emails of administrators: they may download interview diagnostics and
    # receive admin-scoped MCP tokens. Read at startup; empty disables the privilege.
    admin_emails: str = ""
    # Admin rights are cached in memory, so a revoked admin keeps access up to this long.
    admin_cache_ttl_s: float = Field(default=60, gt=0)
    admin_cache_max_keys: int = Field(default=10000, gt=0)
    # Lifetime of a preview confirmation before the admin must request a new preview.
    admin_confirm_ttl_s: float = Field(default=300, gt=0)
    admin_confirm_max_keys: int = Field(default=10000, gt=0)

    mcp_enabled: bool = True
    mcp_token_max_active: int = Field(default=10, gt=0)
    mcp_max_body_bytes: int = Field(default=1_048_576, gt=0)
    rate_limit_mcp_ip: int = Field(default=120, ge=0)
    rate_limit_mcp_auth_fail_ip: int = Field(default=10, ge=0)
    rate_limit_mcp_token: int = Field(default=60, ge=0)
    rate_limit_pat_issue: int = Field(default=5, ge=0)

    telegram_bot_tokens: SecretStr = SecretStr("")
    telegram_allowed_usernames: str = ""
    rate_limit_tg_login_ip: int = Field(default=30, ge=0)
    rate_limit_tg_login_user: int = Field(default=10, ge=0)
    rate_limit_ticket_issue: int = Field(default=6, ge=0)
    rate_limit_ticket_redeem: int = Field(default=20, ge=0)
    telegram_max_new_users_per_day: int = Field(default=50, ge=0)
    housekeeping_interval_s: float = Field(default=3600, gt=0)
    login_ticket_ttl_s: int = Field(default=60, gt=0)
    telegram_init_data_max_age_s: int = Field(default=86400, gt=0)

    @property
    def bot_token_list(self) -> list[str]:
        return [
            token.strip()
            for token in self.telegram_bot_tokens.get_secret_value().split(",")
            if token.strip()
        ]

    @property
    def allowed_username_set(self) -> frozenset[str]:
        return frozenset(
            name.strip().removeprefix("@").casefold()
            for name in self.telegram_allowed_usernames.split(",")
            if name.strip().removeprefix("@")
        )

    cv_parser_model: str = "openai/gpt-oss-20b"
    # Fictional company, role and interviewer name for an interview without a manual title.
    scenario_model: str = "openai/gpt-oss-20b"
    cv_max_bytes: int = 5 * 1024 * 1024
    livekit_token_ttl_s: int = 3600

    blob_root: Path = Path("./data/blobs")
    default_user_id: UUID = UUID("00000000-0000-4000-8000-000000000001")

    # Voice loop: Groq Whisper STT, Groq gpt-oss interviewer, Groq Orpheus TTS.
    stt_model: str = "whisper-large-v3-turbo"
    # Language hint for the live loop: skips Whisper language detection (~0.24 s) and its
    # misfires on accented English. Switching to Russian is detected separately (S4).
    stt_language: str | None = "en"
    stt_no_speech_threshold: float = 0.6
    stt_logprob_threshold: float = -1.0
    tts_start_buffer_s: float = Field(default=0.1, ge=0.0, le=1.0)
    tts_model: str = "canopylabs/orpheus-v1-english"
    # The spoken reply only; the candidate's hint is a separate call (hint_model).
    interviewer_model: str = "openai/gpt-oss-120b"
    interviewer_reasoning_effort: Literal["low", "medium", "high"] = "low"
    hint_model: str = "openai/gpt-oss-120b"

    # Post-session evaluator (plan S6): two independent passes with their own models.
    # The language pass at "low" overrates weak fluency (golden set), so it runs at "medium".
    evaluator_language_model: str = "openai/gpt-oss-120b"
    evaluator_language_effort: Literal["low", "medium", "high"] = "medium"
    evaluator_technical_model: str = "openai/gpt-oss-20b"
    # Session resilience (plan S7).
    client_ready_timeout_s: float = Field(default=30.0, gt=0)
    client_probe_s: float = Field(default=2.0, gt=0)
    farewell_grace_s: float = Field(default=3.0, ge=0)
    farewell_max_wait_s: float = Field(default=8.0, gt=0)
    wrap_up_idle_s: float = Field(default=15.0, gt=0)

    reconnect_window_s: float = 300.0  # how long a dropped candidate may come back
    # How much of the candidate's absence the interview clock forgives in total.
    interview_pause_budget_s: float = Field(default=300.0, ge=0)
    session_stale_s: float = 900.0  # an "active" session silent this long lost its agent
    reap_interval_s: float = 60.0

    job_lease_s: float = 300.0
    job_max_attempts: int = 3
    job_backoff_s: float = 30.0
    job_poll_s: float = 2.0

    stt_context_window_s: float = Field(default=20.0, ge=0.0, le=60.0)
    # Only HTTP request audio is resampled; recording and word timebases stay intact.
    stt_request_sample_rate: Literal[0, 16000, 24000, 48000] = 16000
    vad_min_silence_s: float = 0.2
    endpointing_mode: Literal["fixed", "dynamic"] = "fixed"
    endpointing_min_s: float = 0.5
    endpointing_max_s: float = 3.0
    preemptive_generation: bool = True

    # Used when a room carries no SessionConfig in its metadata (before S3 creates sessions).
    dev_session_config: str = (
        '{"scope": ["backend", "postgres", "system design"], '
        '"tech_level": "senior", "language_level": "B2", "duration_min": 15}'
    )

    @field_validator("stt_request_sample_rate", mode="before")
    @classmethod
    def parse_stt_request_sample_rate(cls, value: Any) -> Any:
        return int(value) if isinstance(value, str) else value

    @property
    def allowed_emails(self) -> frozenset[str]:
        emails = (email.strip().casefold() for email in self.auth_allowed_emails.split(","))
        return frozenset(email for email in emails if email)

    @property
    def admin_email_set(self) -> frozenset[str]:
        emails = (email.strip().casefold() for email in self.admin_emails.split(","))
        return frozenset(email for email in emails if email)

    @property
    def groq_key(self) -> SecretStr:
        if not self.groq_api_key.get_secret_value().strip():
            raise ValueError("GROQ_API_KEY is required: every model call goes through Groq")
        return self.groq_api_key
