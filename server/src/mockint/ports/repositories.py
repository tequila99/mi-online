from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from mockint.domain.admin import UserDetails, UserSummary
from mockint.domain.quota import TierLimit, UserProfile
from mockint.domain.records import (
    CVRecord,
    InterviewHistoryRecord,
    LevelHistoryRecord,
    ReportRecord,
    ReportStatus,
    ReportVersionRecord,
    SessionRecord,
    SessionStatus,
    TurnRecord,
    UserRecord,
)
from mockint.domain.session import SessionConfigSnapshot

Keyset = tuple[datetime, UUID]
"""Position after a row in ``(time DESC, id DESC)`` order."""


class CVNotFoundError(LookupError):
    pass


@runtime_checkable
class UserRepository(Protocol):
    async def profile(self, user_id: UUID) -> UserProfile: ...

    async def set_language(self, user_id: UUID, language: str) -> None: ...

    async def ensure(self, user_id: UUID) -> UserRecord:
        """Return the user, creating it when missing (the default MVP user)."""
        ...

    async def list_users(
        self, *, query: str, limit: int, after: Keyset | None, now: datetime
    ) -> list[UserSummary]:
        """Newest first; ``query`` is a literal substring of email or Telegram names."""
        ...

    async def details(self, user_id: UUID) -> UserDetails | None: ...


@runtime_checkable
class CVRepository(Protocol):
    async def add(self, cv: CVRecord) -> None: ...

    async def get(self, user_id: UUID, cv_id: UUID) -> CVRecord | None: ...

    async def list_names(self, user_id: UUID) -> list[tuple[UUID, str, str]]: ...

    async def rename(self, user_id: UUID, cv_id: UUID, title: str) -> CVRecord | None: ...

    async def update_tags(self, user_id: UUID, cv_id: UUID, tags: list[str]) -> CVRecord | None: ...

    async def delete(self, user_id: UUID, cv_id: UUID) -> bool: ...

    async def update_parsed(
        self, user_id: UUID, cv_id: UUID, *, text: str | None, profile: dict[str, Any] | None
    ) -> CVRecord | None: ...


@runtime_checkable
class SessionRepository(Protocol):
    async def list_for_quota(
        self, user_id: UUID, since: datetime, until: datetime
    ) -> list[SessionRecord]: ...

    async def reserve(
        self, user_id: UUID, session_id: UUID, limit: TierLimit | None
    ) -> SessionRecord | None:
        """Atomically reject a blocked user's CREATED session, even with no quota limit.

        Serialize with block/unblock on the user; read the clock after acquiring its lock.
        Running sessions may reconnect. Raise UserBlockedError before changing reservations.
        """
        ...

    async def release_stale_reservations(self, reserved_before: datetime) -> int:
        """Free the minutes of never-started sessions whose last token was issued earlier."""
        ...

    async def create(
        self, user_id: UUID, config: SessionConfigSnapshot, cv_id: UUID | None = None
    ) -> SessionRecord:
        """Atomically check blocks and insert under user lock, before locking the CV.

        Raise UserBlockedError for active blocks; no caller may bypass this check.
        """
        ...

    async def get(self, user_id: UUID, session_id: UUID) -> SessionRecord | None: ...

    async def get_any(self, session_id: UUID) -> SessionRecord | None:
        """A live session of any user. For administrative reads only."""
        ...

    async def delete(self, user_id: UUID, session_id: UUID) -> bool:
        """Deactivate an owned session; raise ValueError if it is active."""
        ...

    async def list_recent(
        self, user_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[SessionRecord]:
        """Newest first."""
        ...

    async def list_history(
        self, user_id: UUID, *, limit: int, before: UUID | None, search: str
    ) -> list[InterviewHistoryRecord]: ...

    async def list_by_status(
        self, status: SessionStatus, *, limit: int = 100
    ) -> list[SessionRecord]:
        """Sessions of *all* users in a status, oldest first. For system jobs only (the reaper)."""
        ...

    async def set_status(
        self,
        user_id: UUID,
        session_id: UUID,
        status: SessionStatus,
        *,
        end_reason: str | None = None,
        ended_at: datetime | None = None,
    ) -> SessionRecord | None:
        """Stamp ``started_at``/``ended_at`` on the matching transitions."""
        ...


@runtime_checkable
class TurnRepository(Protocol):
    async def add(self, turn: TurnRecord) -> None:
        """Raise ``ValueError`` if ``(session_id, seq)`` already exists."""
        ...

    async def list_for_session(self, user_id: UUID, session_id: UUID) -> list[TurnRecord]:
        """Ordered by ``seq``."""
        ...


@runtime_checkable
class ReportRepository(Protocol):
    async def get_or_create(self, user_id: UUID, session_id: UUID) -> ReportRecord: ...

    async def get(self, user_id: UUID, session_id: UUID) -> ReportRecord | None: ...

    async def delete(self, user_id: UUID, session_id: UUID) -> bool:
        """Deactivate the report without removing its versions or files."""
        ...

    async def list_recent(
        self, user_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[ReportRecord]:
        """Newest first."""
        ...

    async def set_status(
        self, user_id: UUID, session_id: UUID, status: ReportStatus, *, partial: bool | None = None
    ) -> ReportRecord | None: ...

    async def add_version(
        self,
        user_id: UUID,
        session_id: UUID,
        *,
        prompt_version: str,
        model: str,
        body: dict[str, Any],
    ) -> ReportVersionRecord:
        """Append the next version; earlier ones stay for comparison and re-runs."""
        ...

    async def latest_version(
        self, user_id: UUID, session_id: UUID
    ) -> ReportVersionRecord | None: ...

    async def versions(self, user_id: UUID, session_id: UUID) -> list[ReportVersionRecord]:
        """Oldest first."""
        ...


@runtime_checkable
class LevelHistoryRepository(Protocol):
    async def add_many(self, entries: Sequence[LevelHistoryRecord]) -> None: ...

    async def replace_for_session(
        self, user_id: UUID, session_id: UUID, entries: Sequence[LevelHistoryRecord]
    ) -> None:
        """Re-evaluation swaps the session's entries instead of duplicating them."""
        ...

    async def list_for_user(
        self, user_id: UUID, *, kind: str | None = None, since: datetime | None = None
    ) -> list[LevelHistoryRecord]:
        """Oldest first."""
        ...
