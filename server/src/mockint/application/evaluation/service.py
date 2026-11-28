"""Evaluate one finished session and store the report (plan S6)."""

import logging
import uuid
from uuid import UUID

from mockint.application.evaluation.evaluator import EmptyTranscriptError, Evaluator
from mockint.application.evaluation.progress import compute_progress
from mockint.application.evaluation.transcript import TranscriptError, build_transcript
from mockint.domain.common import utc_now
from mockint.domain.records import LevelHistoryRecord, ReportRecord, ReportStatus
from mockint.domain.report import Report
from mockint.ports import (
    JobQueue,
    LevelHistoryRepository,
    ReportRepository,
    SessionEventLog,
    SessionRepository,
)

log = logging.getLogger(__name__)

EVALUATE_JOB = "evaluate_session"


def evaluate_dedupe_key(session_id: UUID) -> str:
    return f"{EVALUATE_JOB}:{session_id}"


async def request_evaluation(
    *,
    jobs: JobQueue,
    reports: ReportRepository,
    sessions: SessionRepository,
    user_id: UUID,
    session_id: UUID,
) -> ReportRecord | None:
    """Queue an evaluation (or a re-run); ``None`` when the session does not exist.

    A second request while one is pending or running joins it instead of doubling the work.
    """
    if await sessions.get(user_id, session_id) is None:
        return None
    try:
        await reports.get_or_create(user_id, session_id)
    except KeyError:
        return None
    record = await reports.set_status(user_id, session_id, ReportStatus.PENDING)
    if record is None:
        return None
    await jobs.enqueue(
        user_id,
        EVALUATE_JOB,
        {"session_id": str(session_id)},
        dedupe_key=evaluate_dedupe_key(session_id),
    )
    return record


class EvaluationService:
    def __init__(
        self,
        *,
        sessions: SessionRepository,
        events: SessionEventLog,
        reports: ReportRepository,
        levels: LevelHistoryRepository,
        evaluator: Evaluator,
    ) -> None:
        self._sessions = sessions
        self._events = events
        self._reports = reports
        self._levels = levels
        self._evaluator = evaluator

    async def run(self, user_id: UUID, session_id: UUID) -> Report | None:
        """Evaluate and store a new report version.

        Returns ``None`` when there was nothing to evaluate (the report is marked failed
        and the job must not be retried). Other errors propagate: the worker retries.
        """
        if await self._sessions.get(user_id, session_id) is None:
            raise LookupError(f"session {session_id} not found")
        await self._reports.get_or_create(user_id, session_id)
        await self._reports.set_status(user_id, session_id, ReportStatus.RUNNING)

        try:
            transcript = build_transcript(await self._events.read(session_id))
        except TranscriptError:
            # The agent died before it logged anything: there is nothing to retry or evaluate.
            log.warning("session %s has no usable event log", session_id)
            await self._reports.set_status(user_id, session_id, ReportStatus.FAILED, partial=True)
            return None
        try:
            report = await self._evaluator.evaluate(transcript)
        except EmptyTranscriptError:
            log.warning("session %s has no answers to evaluate", session_id)
            await self._reports.set_status(
                user_id, session_id, ReportStatus.FAILED, partial=transcript.partial
            )
            return None

        history = await self._levels.list_for_user(user_id)
        progress = compute_progress(
            history, session_id=session_id, cefr=report.language.cefr, topics=report.technical
        )
        report = report.model_copy(update={"progress": progress})

        await self._reports.add_version(
            user_id,
            session_id,
            prompt_version=(
                f"{report.meta.language_pass.prompt_version}+"
                f"{report.meta.technical_pass.prompt_version}"
            ),
            model=f"{report.meta.language_pass.model}+{report.meta.technical_pass.model}",
            body=report.model_dump(mode="json"),
        )
        await self._levels.replace_for_session(
            user_id, session_id, _level_entries(user_id, session_id, report)
        )
        await self._reports.set_status(
            user_id, session_id, ReportStatus.READY, partial=report.meta.partial
        )
        return report


def _level_entries(user_id: UUID, session_id: UUID, report: Report) -> list[LevelHistoryRecord]:
    now = utc_now()

    def entry(
        kind: str, subject: str, value: str, score: float | None = None
    ) -> LevelHistoryRecord:
        return LevelHistoryRecord.model_validate(
            {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "session_id": session_id,
                "kind": kind,
                "subject": subject,
                "value": value,
                "score": score,
                "recorded_at": now,
            }
        )

    return [
        entry("language", "cefr", report.language.cefr.value),
        *(entry("technical", t.topic, str(t.score), float(t.score)) for t in report.technical),
    ]
