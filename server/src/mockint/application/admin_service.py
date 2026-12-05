"""Administrative reads over any user's data (ADR-011).

Interview data is read through the owner-scoped repositories: the owner is resolved once
with ``SessionRepository.get_any``, and nothing here gets an unfiltered mode.
"""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from mockint.application.cursors import decode_cursor, page
from mockint.application.diagnostics import SessionDiagnostics, load_diagnostics
from mockint.application.sessions import SessionService
from mockint.domain.admin import TierUsage, UserCard, UserSummary
from mockint.domain.common import utc_now
from mockint.domain.records import SessionRecord
from mockint.ports import (
    AdminAuditEntry,
    AdminAuditRepository,
    BlockRepository,
    ReportRepository,
    SessionEventLog,
    SessionRepository,
    TierRepository,
    UserRepository,
)

MAX_PAGE = 50


class AdminNotFoundError(LookupError):
    """The same error for a missing and an inaccessible object."""


class AdminInputError(ValueError):
    """A message safe to show the caller: it never echoes the input."""


class AdminService:
    def __init__(
        self,
        *,
        users: UserRepository,
        sessions: SessionService,
        sessions_repo: SessionRepository,
        reports: ReportRepository,
        events: SessionEventLog,
        blocks: BlockRepository,
        audit: AdminAuditRepository,
        tiers: TierRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._users, self._sessions, self._sessions_repo = users, sessions, sessions_repo
        self._reports, self._events, self._blocks = reports, events, blocks
        self._audit, self._tiers, self._clock = audit, tiers, clock

    async def list_users(
        self, *, query: str = "", limit: int = 20, cursor: str | None = None
    ) -> tuple[list[UserSummary], str | None]:
        query = query.strip()
        if query and not 3 <= len(query) <= 64:
            raise AdminInputError("Query must be 3 to 64 characters")
        rows = await self._users.list_users(
            query=query,
            limit=_checked(limit) + 1,
            after=decode_cursor(cursor, "users", query),
            now=self._clock(),
        )
        return page(rows, limit, lambda row: (row.created_at, row.user_id), "users", query)

    async def user_card(
        self, user_id: UUID, *, blocks_limit: int = 20, blocks_cursor: str | None = None
    ) -> UserCard:
        details = await self._users.details(user_id)
        if details is None:
            raise AdminNotFoundError("User not found")
        history = await self._blocks.history(
            user_id,
            limit=_checked(blocks_limit) + 1,
            after=decode_cursor(blocks_cursor, "blocks", user_id),
        )
        blocks, next_cursor = page(
            history, blocks_limit, lambda block: (block.created_at, block.id), "blocks", user_id
        )
        quota = await self._sessions.quota(user_id, details.tier)
        if quota is None:  # unreachable: a tier limit always yields a snapshot
            raise RuntimeError("Quota snapshot is missing")
        return UserCard(
            **dict(details),
            quota=quota,
            active_block=await self._blocks.active(user_id, self._clock()),
            blocks=blocks,
            blocks_next_cursor=next_cursor,
        )

    async def interview(self, interview_id: UUID) -> SessionRecord:
        """Resolve the owner; the caller then reads with owner-scoped methods."""
        session = await self._sessions_repo.get_any(interview_id)
        if session is None:
            raise AdminNotFoundError("Interview not found")
        return session

    async def diagnostics(
        self, session: SessionRecord, *, include_text: bool, include_playback_windows: bool = False
    ) -> SessionDiagnostics:
        return await load_diagnostics(
            session,
            self._events,
            self._reports,
            include_transcript=include_text,
            include_playback_windows=include_playback_windows,
        )

    async def tiers(self) -> list[TierUsage]:
        return await self._tiers.list_usage()

    async def audit(
        self,
        *,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> tuple[list[AdminAuditEntry], str | None]:
        if since is not None and since.utcoffset() is None:
            raise AdminInputError("since must include a time zone")
        if target_type == "user" and target_id is not None:
            # User ids are stored as canonical lowercase UUIDs; compare them exactly.
            try:
                target_id = str(UUID(target_id))
            except ValueError:
                raise AdminInputError("target_id must be a user UUID") from None
        scope = ("audit", target_type, target_id, since.isoformat() if since else None)
        rows = await self._audit.list(
            limit=_checked(limit) + 1,
            after=decode_cursor(cursor, *scope),
            target_type=target_type,
            target_id=target_id,
            since=since,
        )
        return page(rows, limit, lambda entry: (entry.at, entry.id), *scope)


def _checked(limit: int) -> int:
    if not 1 <= limit <= MAX_PAGE:
        raise AdminInputError(f"limit must be 1 to {MAX_PAGE}")
    return limit
