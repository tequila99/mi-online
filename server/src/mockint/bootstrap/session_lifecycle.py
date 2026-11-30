"""Session status transitions made by the voice agent (plan S6; reconnect rules come in S7).

Both calls swallow errors: a broken database must never take down a live interview.
Ad-hoc dev rooms have no session row, so they are skipped silently.
"""

import logging
from uuid import UUID

from mockint.adapters.jsonl_event_log import JsonlSessionEventLog
from mockint.adapters.postgres.db import create_engine, create_session_factory
from mockint.adapters.postgres.job_queue import PostgresJobQueue
from mockint.adapters.postgres.repositories import (
    PostgresReportRepository,
    PostgresSessionRepository,
)
from mockint.agent.recorder import EndReason
from mockint.application.evaluation.service import request_evaluation
from mockint.application.session_activity import last_activity
from mockint.config import Settings
from mockint.domain.records import SessionStatus

logger = logging.getLogger(__name__)

_COMPLETED: frozenset[EndReason] = frozenset({"timer", "user"})


async def mark_started(session_id: UUID, user_id: UUID, settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    try:
        sessions = PostgresSessionRepository(create_session_factory(engine))
        await sessions.set_status(user_id, session_id, SessionStatus.ACTIVE)
    except Exception:
        logger.warning("could not mark session %s active", session_id, exc_info=True)
    finally:
        await engine.dispose()


async def finalize_session(
    session_id: UUID, user_id: UUID, reason: EndReason | None, settings: Settings
) -> None:
    """Close the session row and queue its evaluation."""
    engine = create_engine(settings.database_url)
    try:
        db = create_session_factory(engine)
        sessions = PostgresSessionRepository(db)
        status = SessionStatus.COMPLETED if reason in _COMPLETED else SessionStatus.INTERRUPTED
        ended_at = None
        if reason in {"disconnect", "error"}:
            try:
                events = await JsonlSessionEventLog(settings.blob_root / "sessions").read(
                    session_id
                )
                ended_at = last_activity(events)
            except (OSError, ValueError):
                logger.warning("could not read final activity for %s", session_id, exc_info=True)
        if (
            await sessions.set_status(
                user_id, session_id, status, end_reason=reason, ended_at=ended_at
            )
            is None
        ):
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
