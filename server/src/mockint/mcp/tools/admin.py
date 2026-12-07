"""Administrative read tools (ADR-011): any user's data, every free text marked."""

import functools
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, Protocol
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, Field

from mockint.application.admin_service import AdminInputError, AdminNotFoundError, AdminService
from mockint.application.confirmations import ConfirmationError
from mockint.application.cursors import InvalidCursorError
from mockint.domain.admin import AdminMutationError
from mockint.domain.blocks import AlreadyBlockedError
from mockint.domain.records import SessionRecord
from mockint.mcp.context import note_target, require_admin
from mockint.mcp.dto_admin import (
    AdminAuditPage,
    AdminAuditRecord,
    AdminDiagnostics,
    AdminInterview,
    AdminInterviewPage,
    AdminInterviewReport,
    AdminTiers,
    AdminTierUsage,
    AdminTranscript,
    AdminUserCard,
    AdminUserPage,
    AdminUserSummary,
    retype,
)
from mockint.mcp.tools.read import READONLY, FromSeq, PageLimit, Query, Reader, TurnLimit
from mockint.mcp.untrusted import UNTRUSTED_RULE

_SAFE_ERRORS = (
    AdminNotFoundError,
    AdminInputError,
    InvalidCursorError,
    ConfirmationError,
    AdminMutationError,
    AlreadyBlockedError,
)


class AdminToolDecorator(Protocol):
    def __call__[**P, R](self, fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]: ...


def admin_tool(
    server: MCPServer[None], annotations: ToolAnnotations = READONLY
) -> AdminToolDecorator:
    def tool[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(fn)
        async def guarded(*args: P.args, **kwargs: P.kwargs) -> R:
            require_admin()
            try:
                return await fn(*args, **kwargs)
            except _SAFE_ERRORS as exc:
                raise ToolError(str(exc)) from None

        server.tool(description=f"{fn.__doc__} {UNTRUSTED_RULE}", annotations=annotations)(guarded)
        return guarded

    return tool


def register_admin(server: MCPServer[None], reader: Reader, admin: AdminService) -> None:
    tool = admin_tool(server)

    async def owned_interview(interview_id: UUID) -> SessionRecord:
        session = await admin.interview(interview_id)
        note_target(session.user_id)
        return session

    @tool
    async def admin_list_users(
        # The 3..64 bound applies after strip (AdminService); this only caps the input.
        query: Annotated[str, Field(max_length=128)] = "",
        limit: PageLimit = 20,
        cursor: Annotated[str, Field(max_length=256)] | None = None,
    ) -> AdminUserPage:
        """List users newest first, without contact details. query (3 to 64 characters)
        matches email and Telegram names. Pass next_cursor to continue."""
        items, next_cursor = await admin.list_users(query=query, limit=limit, cursor=cursor)
        return AdminUserPage(
            items=[retype(AdminUserSummary, item) for item in items], next_cursor=next_cursor
        )

    @tool
    async def admin_get_user(
        user_id: UUID, blocks_cursor: Annotated[str, Field(max_length=256)] | None = None
    ) -> AdminUserCard:
        """Read a user card: contacts, tier, today's quota, active block and block history.
        Pass blocks_next_cursor as blocks_cursor to read older blocks."""
        note_target(user_id)
        return retype(AdminUserCard, await admin.user_card(user_id, blocks_cursor=blocks_cursor))

    @tool
    async def admin_list_user_interviews(
        user_id: UUID, query: Query = "", limit: PageLimit = 20, cursor: UUID | None = None
    ) -> AdminInterviewPage:
        """List a user's finished interviews newest first, as the user sees them; open
        others by interview_id. Pass next_cursor to continue."""
        note_target(user_id)
        return retype(AdminInterviewPage, await reader.interviews(user_id, query, limit, cursor))

    @tool
    async def admin_get_interview(interview_id: UUID) -> AdminInterview:
        """Read any user's interview card with its owner's user_id."""
        session = await owned_interview(interview_id)
        card = await reader.interview(session.user_id, interview_id)
        return AdminInterview.model_validate(card.model_dump() | {"user_id": session.user_id})

    @tool
    async def admin_get_report(interview_id: UUID) -> AdminInterviewReport:
        """Read any user's interview report. Issue offsets point into the decoded answer text."""
        session = await owned_interview(interview_id)
        return retype(AdminInterviewReport, await reader.report(session.user_id, interview_id))

    @tool
    async def admin_get_transcript(
        interview_id: UUID, from_seq: FromSeq = 0, limit: TurnLimit = 100
    ) -> AdminTranscript:
        """Read spoken turns of any user's interview. Pass next_seq to continue."""
        session = await owned_interview(interview_id)
        transcript = await reader.transcript(session.user_id, interview_id, from_seq, limit)
        return retype(AdminTranscript, transcript)

    @tool
    async def admin_get_diagnostics(
        interview_id: UUID, include_text: bool = False, include_windows: bool = False
    ) -> AdminDiagnostics:
        """Read interview diagnostics: events, latencies, errors and playback telemetry.
        Spoken text is included only with include_text; client playback windows only with
        include_windows."""
        session = await owned_interview(interview_id)
        return retype(
            AdminDiagnostics,
            await admin.diagnostics(
                session, include_text=include_text, include_playback_windows=include_windows
            ),
        )

    @tool
    async def admin_list_tiers() -> AdminTiers:
        """List tiers with their limits and number of users."""
        return AdminTiers(tiers=[retype(AdminTierUsage, tier) for tier in await admin.tiers()])

    @tool
    async def admin_list_audit(
        target_type: Literal["user", "tier"] | None = None,
        target_id: Annotated[str, Field(max_length=64)] | None = None,
        since: AwareDatetime | None = None,
        limit: PageLimit = 20,
        cursor: Annotated[str, Field(max_length=256)] | None = None,
    ) -> AdminAuditPage:
        """Read the log of administrative changes newest first. Pass next_cursor to continue."""
        items, next_cursor = await admin.audit(
            target_type=target_type, target_id=target_id, since=since, limit=limit, cursor=cursor
        )
        return AdminAuditPage(
            items=[retype(AdminAuditRecord, item) for item in items], next_cursor=next_cursor
        )
