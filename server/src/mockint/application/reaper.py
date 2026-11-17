"""Closes sessions whose voice agent died without ending them (plan S7).

A live agent writes to the event log all the time. A session that is ``active`` but whose
log has been silent for ``stale_after_s`` lost its agent (crash, kill, host reboot): mark
it ``interrupted`` and queue the evaluation, so the report is built from what was recorded.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

from mockint.application.evaluation.service import request_evaluation
from mockint.domain.common import utc_now
from mockint.domain.records import SessionRecord, SessionStatus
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
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._events = events
        self._reports = reports
        self._jobs = jobs
        self._stale_after = timedelta(seconds=stale_after_s)
        self._now = now

    async def run_once(self) -> list[UUID]:
        """Interrupt every stale active session; returns their ids."""
        reaped: list[UUID] = []
        for record in await self._sessions.list_by_status(SessionStatus.ACTIVE):
            if self._now() - await self._last_activity(record) <= self._stale_after:
                continue
            await self._sessions.set_status(
                record.user_id, record.id, SessionStatus.INTERRUPTED, end_reason=END_REASON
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

    async def _last_activity(self, record: SessionRecord) -> datetime:
        events = await self._events.read(record.id)
        if events:
            return max(e.ts for e in events)
        return record.started_at or record.created_at
