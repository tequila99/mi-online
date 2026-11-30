"""Closes sessions whose voice agent died without ending them (plan S7).

A live agent writes to the event log all the time. A session that is ``active`` but whose
log has been silent for ``stale_after_s`` lost its agent (crash, kill, host reboot): mark
it ``interrupted`` and queue the evaluation, so the report is built from what was recorded.

A session that got a token but never started (failed connect, closed tab) holds its quota
reservation until ``reservation_ttl_s`` after its last token, then the minutes are freed.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from mockint.application.evaluation.service import request_evaluation
from mockint.application.session_activity import last_activity
from mockint.domain.common import utc_now
from mockint.domain.records import SessionStatus
from mockint.ports import JobQueue, ReportRepository, SessionEventLog, SessionRepository

log = logging.getLogger(__name__)

END_REASON = "agent_lost"


class StaleSessionReaper:
    def __init__(
        self,
        *,
        sessions: SessionRepository,
        events: SessionEventLog,
        reports: ReportRepository,
        jobs: JobQueue,
        stale_after_s: float,
        reservation_ttl_s: float,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._events = events
        self._reports = reports
        self._jobs = jobs
        self._stale_after = timedelta(seconds=stale_after_s)
        self._reservation_ttl = timedelta(seconds=reservation_ttl_s)
        self._now = now

    async def run_once(self) -> list[UUID]:
        """Free unused reservations and interrupt every stale active session; returns the latter."""
        released = await self._sessions.release_stale_reservations(
            self._now() - self._reservation_ttl
        )
        if released:
            log.info("released %d unused quota reservations", released)
        reaped: list[UUID] = []
        for record in await self._sessions.list_by_status(SessionStatus.ACTIVE):
            events = await self._events.read(record.id)
            fallback = record.started_at or record.created_at
            last_write = max((event.ts for event in events), default=fallback)
            if self._now() - last_write <= self._stale_after:
                continue
            await self._sessions.set_status(
                record.user_id,
                record.id,
                SessionStatus.INTERRUPTED,
                end_reason=END_REASON,
                ended_at=last_activity(events) or fallback,
            )
            await request_evaluation(
                jobs=self._jobs,
                reports=self._reports,
                sessions=self._sessions,
                user_id=record.user_id,
                session_id=record.id,
            )
            log.warning("session %s lost its agent: interrupted", record.id)
            reaped.append(record.id)
        return reaped
