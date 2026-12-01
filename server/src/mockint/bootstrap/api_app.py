import logging

import uvicorn
from fastapi import FastAPI

from mockint import __version__
from mockint.adapters.groq_tts import GroqWordingSynthesizer
from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.null_pronunciation import NullPronunciationScorer
from mockint.adapters.postgres.auth import PostgresAuth
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.login_ticket import PostgresLoginTickets
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresTurnRepository,
    PostgresUserRepository,
)
from mockint.adapters.postgres.telegram_auth import PostgresTelegramAuth
from mockint.adapters.pypdf_text import PypdfTextExtractor
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.application.cv import CVService
from mockint.application.interview_assistant import InterviewAssistant
from mockint.application.sessions import SessionService
from mockint.bootstrap.groq import groq_client
from mockint.bootstrap.livekit_tokens import LiveKitTokenIssuer
from mockint.bootstrap.llm import build_chat_llm
from mockint.config import Settings
from mockint.domain.session import InterviewerVoice


def build_services(settings: Settings) -> Services:
    # The engine and the HTTP client connect lazily: no running Postgres or network needed here.
    db = create_session_factory(create_engine(settings.database_url))
    blobs = LocalBlobStore(settings.blob_root)
    cvs = PostgresCVRepository(db)
    sessions = PostgresSessionRepository(db)
    # The agent records events under <blob_root>/sessions/<session_id>/events.jsonl.
    events = JsonlSessionEventLog(settings.blob_root / "sessions")
    tokens = LiveKitTokenIssuer(
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret.get_secret_value(),
        public_url=settings.livekit_public_url,
        ttl_s=settings.livekit_token_ttl_s,
        # A little longer than the agent's own wait, so the agent ends the session first.
        departure_timeout_s=int(settings.reconnect_window_s) + 15,
    )
    jwt_secret = settings.auth_jwt_secret.get_secret_value()
    auth = (
        PostgresAuth(
            db,
            jwt_secret,
            settings.app_url,
            mail_key=settings.notisend_api_key.get_secret_value(),
            sender=settings.from_email,
            allowed_emails=settings.allowed_emails,
        )
        if jwt_secret
        else None
    )
    return Services(
        blob_store=blobs,
        pronunciation=NullPronunciationScorer(),
        users=PostgresUserRepository(db),
        cvs=cvs,
        sessions=sessions,
        turns=PostgresTurnRepository(db),
        reports=PostgresReportRepository(db),
        levels=PostgresLevelHistoryRepository(db),
        events=events,
        jobs=PostgresJobQueue(db),
        cv_service=CVService(
            blobs=blobs,
            cvs=cvs,
            extractor=PypdfTextExtractor(),
            llm=build_chat_llm(settings),
            model=settings.cv_parser_model,
            max_bytes=settings.cv_max_bytes,
        ),
        session_service=SessionService(
            sessions=sessions,
            cvs=cvs,
            events=events,
            tokens=tokens,
            assistant=InterviewAssistant(
                build_chat_llm(settings) if settings.groq_api_key.get_secret_value() else None,
                settings.scenario_model,
                hint_model=settings.hint_model,
            ),
        ),
        user_id=settings.default_user_id,
        api_key=settings.api_key.get_secret_value(),
        allow_unauthenticated=settings.allow_unauthenticated,
        auth=auth,
        login_tickets=PostgresLoginTickets(db, settings.login_ticket_ttl_s) if auth else None,
        login_ticket_ttl_s=settings.login_ticket_ttl_s,
        telegram_auth=PostgresTelegramAuth(
            db, jwt_secret, settings.allowed_username_set, settings.telegram_max_new_users_per_day
        )
        if jwt_secret and settings.bot_token_list
        else None,
        telegram_bot_tokens=tuple(settings.bot_token_list),
        rate_limit_tg_login_ip=settings.rate_limit_tg_login_ip,
        rate_limit_tg_login_user=settings.rate_limit_tg_login_user,
        rate_limit_ticket_issue=settings.rate_limit_ticket_issue,
        rate_limit_ticket_redeem=settings.rate_limit_ticket_redeem,
        telegram_max_age_s=settings.telegram_init_data_max_age_s,
        admin_emails=settings.admin_email_set,
        synthesize_wording=GroqWordingSynthesizer(
            groq_client(settings, timeout=45.0),
            model=settings.tts_model,
            default_voice=InterviewerVoice.DANIEL,
        ).synthesize,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    settings = settings or Settings()
    services = build_services(settings)
    return build_app(services, version=__version__)


def main() -> None:
    uvicorn.run("mockint.bootstrap.api_app:create_app", factory=True, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
