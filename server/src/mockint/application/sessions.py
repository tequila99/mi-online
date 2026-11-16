from uuid import UUID

from mockint.application.session_naming import room_name
from mockint.domain.events import StoredEvent
from mockint.domain.records import SessionRecord, SessionStatus
from mockint.domain.session import SessionConfig
from mockint.ports import CVRepository, SessionEventLog, SessionRepository, TokenIssuer


class SessionNotFoundError(LookupError):
    pass


class SessionClosedError(RuntimeError):
    pass


class CVNotFoundError(LookupError):
    pass


class SessionService:
    def __init__(
        self,
        *,
        sessions: SessionRepository,
        cvs: CVRepository,
        events: SessionEventLog,
        tokens: TokenIssuer,
    ) -> None:
        self._sessions, self._cvs, self._events, self._tokens = sessions, cvs, events, tokens

    async def create(
        self, user_id: UUID, config: SessionConfig, cv_id: UUID | None
    ) -> SessionRecord:
        """Freeze the config as a snapshot (plan S3); the CV must belong to the user."""
        if cv_id is not None and await self._cvs.get(user_id, cv_id) is None:
            raise CVNotFoundError(str(cv_id))
        return await self._sessions.create(user_id, config.snapshot(), cv_id)

    async def get(self, user_id: UUID, session_id: UUID) -> SessionRecord:
        record = await self._sessions.get(user_id, session_id)
        if record is None:
            raise SessionNotFoundError(str(session_id))
        return record

    async def list_recent(self, user_id: UUID, *, limit: int, offset: int) -> list[SessionRecord]:
        return await self._sessions.list_recent(user_id, limit=limit, offset=offset)

    async def token(self, user_id: UUID, session_id: UUID) -> tuple[str, str, str]:
        """``(url, room, token)``; the room metadata carries the frozen config."""
        record = await self.get(user_id, session_id)
        if record.status in (SessionStatus.COMPLETED, SessionStatus.INTERRUPTED):
            raise SessionClosedError(f"session is {record.status}")
        room = room_name(record.id)
        config = SessionConfig.model_validate(record.config.model_dump())
        return self._tokens.public_url, room, self._tokens.issue(room=room, config=config)

    async def events(self, user_id: UUID, session_id: UUID) -> list[StoredEvent]:
        await self.get(user_id, session_id)  # ownership check: the log is keyed by id only
        return await self._events.read(session_id)
