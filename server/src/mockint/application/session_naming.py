"""Room ↔ session mapping (ADR-003 R8): room ``session-<uuid>`` carries SessionConfig
as JSON metadata. Before S3 creates sessions, a dev config is used instead."""

from uuid import UUID, uuid4

from pydantic import ValidationError

from mockint.domain.session import SessionConfig

ROOM_PREFIX = "session-"


def room_name(session_id: UUID) -> str:
    return f"{ROOM_PREFIX}{session_id}"


def session_id_from_room(name: str) -> UUID:
    """The session id encoded in the room name, or a fresh one for ad-hoc rooms."""
    if name.startswith(ROOM_PREFIX):
        try:
            return UUID(name.removeprefix(ROOM_PREFIX))
        except ValueError:
            pass
    return uuid4()


def config_from_metadata(metadata: str | None, *, fallback_json: str) -> SessionConfig:
    """SessionConfig from room metadata; the fallback is used when it is absent or invalid."""
    if metadata:
        try:
            return SessionConfig.model_validate_json(metadata)
        except ValidationError:
            pass
    return SessionConfig.model_validate_json(fallback_json)
