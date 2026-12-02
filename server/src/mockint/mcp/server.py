from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from mockint.application.interview_rating import interview_rating
from mockint.application.sessions import SessionNotFoundError, SessionService, spoken_turns
from mockint.domain.events import UserTurnEvent
from mockint.domain.records import ReportStatus, SessionRecord
from mockint.domain.report import Report
from mockint.mcp.context import current_principal
from mockint.mcp.dto import (
    CVSummary,
    Interview,
    InterviewPage,
    InterviewReport,
    InterviewSummary,
    LevelHistory,
    LevelPoint,
    Profile,
    Transcript,
    Turn,
)
from mockint.ports import (
    CVRepository,
    LevelHistoryRepository,
    ReportRepository,
    SessionRepository,
    UserRepository,
)


def build_mcp(
    sessions: SessionService,
    sessions_repo: SessionRepository,
    reports: ReportRepository,
    cvs: CVRepository,
    levels: LevelHistoryRepository,
    users: UserRepository,
) -> MCPServer[None]:
    server: MCPServer[None] = MCPServer("mockint")
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    async def owned(user_id: UUID, interview_id: UUID) -> SessionRecord:
        try:
            return await sessions.get(user_id, interview_id)
        except SessionNotFoundError:
            raise ToolError("Interview not found") from None

    @server.tool(annotations=readonly)
    async def get_profile() -> Profile:
        """Read your language preference, tier and remaining interview quota."""
        user_id = current_principal().user_id
        profile = await users.profile(user_id)
        # Unlike REST (resolve_limit), the admin unlimited privilege is not applied:
        # a token always sees the tier quota. Conscious simplification.
        return Profile(
            language=profile.language,
            tier=profile.tier,
            quota=await sessions.quota(user_id, profile.tier),
        )

    @server.tool(annotations=readonly)
    async def list_interviews(
        query: Annotated[str, Field(max_length=120)] = "",
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        cursor: UUID | None = None,
    ) -> InterviewPage:
        """List your interviews newest first. Pass next_cursor to continue."""
        user_id = current_principal().user_id
        if cursor is not None:
            await owned(user_id, cursor)
        rows = await sessions_repo.list_history(
            user_id, limit=limit + 1, before=cursor, search=query
        )
        items = []
        for row in rows[:limit]:
            cefr, rating = interview_rating(row)
            session = row.session
            scenario = session.config.scenario
            items.append(
                InterviewSummary(
                    interview_id=session.id,
                    created_at=session.created_at,
                    role=scenario.position if scenario else session.config.title,
                    company=scenario.company if scenario else None,
                    language=session.config.interview_language,
                    duration_min=session.config.duration_min,
                    status=session.status,
                    report_status=row.report_status,
                    assessed_cefr=cefr,
                    rating=rating,
                )
            )
        return InterviewPage(
            items=items,
            next_cursor=rows[limit - 1].session.id if len(rows) > limit else None,
        )

    @server.tool(annotations=readonly)
    async def get_interview(interview_id: UUID) -> Interview:
        """Read an interview card, including report status and resume metadata."""
        user_id = current_principal().user_id
        session = await owned(user_id, interview_id)
        report = await reports.get(user_id, interview_id)
        cv = await cvs.get(user_id, session.cv_id) if session.cv_id else None
        return Interview(
            interview_id=session.id,
            config=session.config,
            status=session.status,
            created_at=session.created_at,
            started_at=session.started_at,
            ended_at=session.ended_at,
            report_status=report.status if report else None,
            cv=CVSummary(cv_id=cv.id, title=cv.title or cv.filename, tags=cv.tags or [])
            if cv
            else None,
        )

    @server.tool(annotations=readonly)
    async def get_report(interview_id: UUID) -> InterviewReport:
        """Read your interview's evaluation report or its current status."""
        user_id = current_principal().user_id
        await owned(user_id, interview_id)
        report = await reports.get(user_id, interview_id)
        if report is None or report.status != ReportStatus.READY:
            raise ToolError(f"Report is {report.status.value if report else 'unavailable'}")
        version = await reports.latest_version(user_id, interview_id)
        if version is None:
            raise ToolError("Report is unavailable")
        return InterviewReport(status=report.status, report=Report.model_validate(version.body))

    @server.tool(annotations=readonly)
    async def get_transcript(
        interview_id: UUID,
        from_seq: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
    ) -> Transcript:
        """Read spoken turns in your interview. Pass next_seq to continue."""
        try:
            events = await sessions.events(current_principal().user_id, interview_id)
        except SessionNotFoundError:
            raise ToolError("Interview not found") from None
        turns = [event for event in spoken_turns(events) if event.seq >= from_seq]
        return Transcript(
            turns=[
                Turn(
                    seq=event.seq,
                    role="candidate" if isinstance(event, UserTurnEvent) else "interviewer",
                    text=event.payload.text,
                )
                for event in turns[:limit]
            ],
            next_seq=turns[limit].seq if len(turns) > limit else None,
        )

    @server.tool(annotations=readonly)
    async def get_level_history(
        kind: Literal["technical", "language"] | None = None,
        since: date | None = None,
    ) -> LevelHistory:
        """Read the history of your language and technical assessments."""
        records = await levels.list_for_user(
            current_principal().user_id,
            kind=kind,
            since=datetime.combine(since, time.min, tzinfo=UTC) if since else None,
        )
        return LevelHistory(
            points=[
                LevelPoint(
                    at=row.recorded_at,
                    interview_id=row.session_id,
                    kind=row.kind,
                    subject=row.subject,
                    value=row.value,
                    score=row.score,
                )
                for row in records
            ]
        )

    language = (
        "Call get_profile first. Use its language for your response, or the user's language "
        "if unset. Use the interview language for examples."
    )

    @server.prompt()
    def review_interview(interview: str | None = None) -> str:
        """Разбор интервью."""
        target = (
            f"Resolve the interview identifier or search phrase {interview!r} "
            "using list_interviews."
            if interview
            else "Use list_interviews to find the newest interview with a ready report."
        )
        return (
            f"{language} {target} Use get_interview, get_report and get_transcript."
            " Explain strengths, mistakes and next steps."
        )

    @server.prompt()
    def my_progress(period: Literal["30d", "90d", "all"] = "90d") -> str:
        """Мой прогресс."""
        if period == "all":
            history = "Read the entire history with get_level_history."
        else:
            since = datetime.now(UTC).date() - timedelta(days=int(period[:-1]))
            history = f"Call get_level_history with since={since.isoformat()}."
        return (
            f"{language} {history} Use list_interviews and get_report "
            "to cite evidence for progress."
        )

    @server.prompt()
    def prep_plan(goal: str | None = None, deadline: str | None = None) -> str:
        """План подготовки."""
        return (
            f"{language} Use get_level_history, list_interviews and get_report to make a plan. "
            f"Goal: {goal or 'ask the user'}. Deadline: {deadline or 'ask the user'}. "
            "Prioritize exercises and include checkpoints."
        )

    return server
