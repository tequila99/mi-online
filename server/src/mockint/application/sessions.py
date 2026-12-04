from uuid import UUID, uuid4

from mockint.application.blocks import BlockService
from mockint.application.interview_assistant import (
    HintDisabledError,
    HintNotReadyError,
    InterviewAssistant,
)
from mockint.application.session_naming import room_name
from mockint.application.voices import pick_voice
from mockint.domain.common import utc_now
from mockint.domain.cv import CVProfile
from mockint.domain.events import AgentTurnEvent, StoredEvent, UserTurnEvent
from mockint.domain.quota import QuotaSnapshot, TierLimit, check_duration, day_bounds, snapshot
from mockint.domain.records import SessionRecord, SessionStatus
from mockint.domain.session import InterviewMode, SessionConfig
from mockint.ports import CVRepository, SessionEventLog, SessionRepository, TokenIssuer
from mockint.ports.repositories import CVNotFoundError as CVNotFoundError


class SessionNotFoundError(LookupError):
    pass


class SessionClosedError(RuntimeError):
    pass


class SessionService:
    def __init__(
        self,
        *,
        sessions: SessionRepository,
        cvs: CVRepository,
        events: SessionEventLog,
        tokens: TokenIssuer,
        assistant: InterviewAssistant,
        blocks: BlockService | None = None,
    ) -> None:
        self._sessions, self._cvs, self._events, self._tokens = sessions, cvs, events, tokens
        self._assistant = assistant
        self._blocks = blocks

    async def create(
        self,
        user_id: UUID,
        config: SessionConfig,
        cv_id: UUID | None,
        *,
        limit: TierLimit | None,
    ) -> SessionRecord:
        """Freeze the config as a snapshot (plan S3); the CV must belong to the user."""
        # Early rejection: a blocked user must not cost a model call (the scenario naming below).
        # The authoritative, locked check is in the repository's create/reserve.
        if self._blocks is not None:
            await self._blocks.ensure_not_blocked(user_id, utc_now())
        if limit is not None:
            check_duration(await self._snapshot(user_id, limit), config.duration_min)
        if cv_id is not None and await self._cvs.get(user_id, cv_id) is None:
            raise CVNotFoundError(str(cv_id))
        previous = await self._sessions.list_recent(user_id, limit=12)
        # The voice is never the client's choice: it varies between interviews.
        voice = pick_voice(str(uuid4()), [record.config.interviewer_voice for record in previous])
        named = await self._assistant.name(
            config.model_copy(update={"interviewer_voice": voice}),
            recent=[record.config.scenario for record in previous if record.config.scenario],
        )
        return await self._sessions.create(user_id, named.snapshot(), cv_id)

    async def get(self, user_id: UUID, session_id: UUID) -> SessionRecord:
        record = await self._sessions.get(user_id, session_id)
        if record is None:
            raise SessionNotFoundError(str(session_id))
        return record

    async def delete(self, user_id: UUID, session_id: UUID) -> bool:
        try:
            deleted = await self._sessions.delete(user_id, session_id)
        except ValueError as exc:
            raise SessionClosedError(str(exc)) from exc
        return deleted

    async def list_recent(self, user_id: UUID, *, limit: int, offset: int) -> list[SessionRecord]:
        return await self._sessions.list_recent(user_id, limit=limit, offset=offset)

    async def quota(self, user_id: UUID, limit: TierLimit | None) -> QuotaSnapshot | None:
        return None if limit is None else await self._snapshot(user_id, limit)

    async def _snapshot(self, user_id: UUID, limit: TierLimit) -> QuotaSnapshot:
        now = utc_now()
        start, end = day_bounds(now)
        return snapshot(limit, await self._sessions.list_for_quota(user_id, start, end), now)

    async def token(
        self, user_id: UUID, session_id: UUID, *, limit: TierLimit | None
    ) -> tuple[str, str, str]:
        """``(url, room, token)``; the room metadata carries the frozen config."""
        record = await self._sessions.reserve(user_id, session_id, limit)
        if record is None:
            raise SessionNotFoundError(str(session_id))
        if record.status in (SessionStatus.COMPLETED, SessionStatus.INTERRUPTED):
            raise SessionClosedError(f"session is {record.status}")
        room = room_name(record.id)
        config = SessionConfig.model_validate(record.config.model_dump())
        return self._tokens.public_url, room, self._tokens.issue(room=room, config=config)

    async def hint(self, user_id: UUID, session_id: UUID) -> tuple[int, str]:
        record = await self.get(user_id, session_id)
        config = SessionConfig.model_validate(record.config.model_dump())
        if config.mode is not InterviewMode.LEARNING:
            raise HintDisabledError
        if record.status is not SessionStatus.ACTIVE:
            raise HintNotReadyError
        turns = await self._spoken_turns(session_id)
        if not turns:
            raise HintNotReadyError
        cv_record = await self._cvs.get(user_id, record.cv_id) if record.cv_id else None
        profile = (
            CVProfile.model_validate(cv_record.profile) if cv_record and cv_record.profile else None
        )
        seq = turns[-1].seq
        answer = await self._assistant.hint(session_id, config, turns, profile)
        current = await self._spoken_turns(session_id)
        if not current or current[-1].seq != seq:
            raise HintNotReadyError
        if (await self.get(user_id, session_id)).status is not SessionStatus.ACTIVE:
            raise HintNotReadyError
        return seq, answer

    async def _spoken_turns(self, session_id: UUID) -> list[AgentTurnEvent | UserTurnEvent]:
        return spoken_turns(await self._events.read(session_id))

    async def events(self, user_id: UUID, session_id: UUID) -> list[StoredEvent]:
        await self.get(user_id, session_id)  # ownership check: the log is keyed by id only
        return await self._events.read(session_id)


def spoken_turns(events: list[StoredEvent]) -> list[AgentTurnEvent | UserTurnEvent]:
    return [
        event
        for event in events
        if isinstance(event, (AgentTurnEvent, UserTurnEvent)) and event.payload.text.strip()
    ]
