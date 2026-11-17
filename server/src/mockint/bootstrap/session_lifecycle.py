"""Session status transitions made by the voice agent (plan S6; reconnect rules come in S7).

Both calls swallow errors: a broken database must never take down a live interview.
Ad-hoc dev rooms have no session row, so they are skipped silently.
"""

import logging
from uuid import UUID

from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import (
    PostgresReportRepository,
    PostgresSessionRepository,
)
from mockint.agent.recorder import EndReason
from mockint.application.evaluation.service import request_evaluation
from mockint.config import Settings
from mockint.domain.records import SessionStatus

logger = logging.getLogger(__name__)

_COMPLETED: frozenset[EndReason] = frozenset({"timer", "user"})


async def mark_started(session_id: UUID, settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    try:
        sessions = PostgresSessionRepository(create_session_factory(engine))
        await sessions.set_status(settings.default_user_id, session_id, SessionStatus.ACTIVE)
    except Exception:
        logger.warning("could not mark session %s active", session_id, exc_info=True)
    finally:
        await engine.dispose()


async def finalize_session(session_id: UUID, reason: EndReason | None, settings: Settings) -> None:
    """Close the session row and queue its evaluation."""
    engine = create_engine(settings.database_url)
    try:
        db = create_session_factory(engine)
        sessions = PostgresSessionRepository(db)
        user_id = settings.default_user_id
        status = SessionStatus.COMPLETED if reason in _COMPLETED else SessionStatus.INTERRUPTED
        if await sessions.set_status(user_id, session_id, status, end_reason=reason) is None:
            return
        await request_evaluation(
            jobs=PostgresJobQueue(db),
            reports=PostgresReportRepository(db),
            sessions=sessions,
            user_id=user_id,
            session_id=session_id,
        )
    except Exception:
        logger.warning("could not finalize session %s", session_id, exc_info=True)
    finally:
        await engine.dispose()
