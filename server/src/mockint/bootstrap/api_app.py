import logging
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route

from mockint import __version__
from mockint.adapters.groq_tts import GroqWordingSynthesizer
from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.local_blob_store import LocalBlobStore
from mockint.adapters.memory_cache import InMemoryTtlCache
from mockint.adapters.notifier import AccountNotifier
from mockint.adapters.notisend import NotiSendMailer
from mockint.adapters.null_pronunciation import NullPronunciationScorer
from mockint.adapters.postgres.admin import PostgresAdminDirectory
from mockint.adapters.postgres.admin_audit import PostgresAdminAudit
from mockint.adapters.postgres.auth import PostgresAuth
from mockint.adapters.postgres.blocks import PostgresBlocks
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.login_ticket import PostgresLoginTickets
from mockint.adapters.postgres.personal_tokens import PostgresPersonalTokens
from mockint.adapters.postgres.repositories import (
    PostgresCVRepository,
    PostgresLevelHistoryRepository,
    PostgresReportRepository,
    PostgresSessionRepository,
    PostgresTurnRepository,
    PostgresUserRepository,
)
from mockint.adapters.postgres.telegram_auth import PostgresTelegramAuth
from mockint.adapters.postgres.tiers import PostgresTiers
from mockint.adapters.pypdf_text import PypdfTextExtractor
from mockint.adapters.telegram_bot import TelegramBot
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.application.admin_access import CachedAdminAccess
from mockint.application.admin_mutations import AdminMutations
from mockint.application.admin_service import AdminService
from mockint.application.blocks import BlockService
from mockint.application.confirmations import ConfirmationService
from mockint.application.cv import CVService
from mockint.application.interview_assistant import InterviewAssistant
from mockint.application.personal_tokens import PersonalTokenService
from mockint.application.sessions import SessionService
from mockint.bootstrap.groq import groq_client
from mockint.bootstrap.livekit_tokens import LiveKitTokenIssuer
from mockint.bootstrap.llm import build_chat_llm
from mockint.config import Settings
from mockint.domain.session import InterviewerVoice
from mockint.mcp.gate import McpGate
from mockint.mcp.server import build_mcp
from mockint.mcp.tools.read import Reader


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
    notifier = AccountNotifier(
        db,
        NotiSendMailer(settings.notisend_api_key.get_secret_value(), settings.from_email),
        TelegramBot(settings.bot_token_list),
        settings.app_url.rstrip("/") + "/#/settings",
    )
    block_repository = PostgresBlocks(db)
    blocks = BlockService(block_repository, notifier)
    admin_access = CachedAdminAccess(
        PostgresAdminDirectory(db, settings.admin_email_set),
        InMemoryTtlCache(settings.admin_cache_max_keys),
        settings.admin_cache_ttl_s,
    )
    users = PostgresUserRepository(db)
    reports = PostgresReportRepository(db)
    session_service = SessionService(
        sessions=sessions,
        blocks=blocks,
        cvs=cvs,
        events=events,
        tokens=tokens,
        assistant=InterviewAssistant(
            build_chat_llm(settings) if settings.groq_api_key.get_secret_value() else None,
            settings.scenario_model,
            hint_model=settings.hint_model,
        ),
    )
    tiers = PostgresTiers(db)
    return Services(
        admin_mutations=AdminMutations(
            ConfirmationService(
                InMemoryTtlCache(settings.admin_confirm_max_keys), settings.admin_confirm_ttl_s
            ),
            blocks,
            block_repository,
            users,
            tiers,
        )
        if settings.admin_email_set
        else None,
        blocks=blocks,
        admin_access=admin_access,
        admin=AdminService(
            users=users,
            sessions=session_service,
            sessions_repo=sessions,
            reports=reports,
            events=events,
            blocks=block_repository,
            audit=PostgresAdminAudit(db),
            tiers=tiers,
        )
        if settings.admin_email_set
        else None,
        blob_store=blobs,
        pronunciation=NullPronunciationScorer(),
        users=users,
        cvs=cvs,
        sessions=sessions,
        turns=PostgresTurnRepository(db),
        reports=reports,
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
        session_service=session_service,
        user_id=settings.default_user_id,
        notifier=notifier,
        tokens=PersonalTokenService(
            PostgresPersonalTokens(db, settings.allowed_emails, settings.allowed_username_set),
            settings.mcp_token_max_active,
        ),
        mcp_enabled=settings.mcp_enabled,
        mcp_url=settings.app_url.rstrip("/") + "/mcp",
        rate_limit_pat_issue=settings.rate_limit_pat_issue,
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


class _McpSdkLogFilter(logging.Filter):
    """Drop chatty request logs; keep warnings and tracebacks with a redacted message."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return False
        record.msg = "<redacted>"
        record.args = ()
        return True


def create_app(settings: Settings | None = None) -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    settings = settings or Settings()
    services = build_services(settings)
    if not services.mcp_enabled or services.tokens is None:
        return build_app(services, version=__version__)
    reader = Reader(
        services.session_service,
        services.sessions,
        services.reports,
        services.cvs,
        services.levels,
        services.users,
    )
    # Two SDK applications behind one gate (ADR-011): a regular token never sees the
    # administrative tools, and an unknown name looks the same in both.
    servers = {"user": build_mcp(reader)}
    if services.admin is not None:
        servers["admin"] = build_mcp(reader, services.admin, services.admin_mutations)
    # SDK diagnostics can contain untrusted request fields: keep warnings and
    # tracebacks (JSON-RPC tool errors arrive with HTTP 200), redact the message.
    # McpGate emits sanitized audit events.
    sdk_filter = _McpSdkLogFilter()
    for logger_name in (
        "mcp.server.mcpserver.server",
        "mcp.server.transport_security",
        "mcp.server.streamable_http",
        "mcp.server.lowlevel.server",
    ):
        logging.getLogger(logger_name).addFilter(sdk_filter)
    public_url = urlsplit(settings.app_url)
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[public_url.netloc],
        allowed_origins=[f"{public_url.scheme}://{public_url.netloc}"],
    )
    apps = {
        role: server.streamable_http_app(
            stateless_http=True,
            json_response=True,
            max_request_body_size=settings.mcp_max_body_bytes,
            transport_security=security,
        )
        for role, server in servers.items()
    }
    gate = McpGate(
        apps["user"],
        services.tokens,
        ip_limit=settings.rate_limit_mcp_ip,
        failure_limit=settings.rate_limit_mcp_auth_fail_ip,
        token_limit=settings.rate_limit_mcp_token,
        max_body=settings.mcp_max_body_bytes,
        admin_access=services.admin_access,
        admin_app=apps.get("admin"),
    )
    return build_app(
        services,
        version=__version__,
        extra_routes=(Route("/mcp", gate),),
        lifespan_hooks=tuple(server.session_manager.run for server in servers.values()),
    )


def main() -> None:
    uvicorn.run("mockint.bootstrap.api_app:create_app", factory=True, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
