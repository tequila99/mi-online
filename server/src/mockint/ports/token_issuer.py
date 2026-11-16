from typing import Protocol, runtime_checkable

from mockint.domain.session import SessionConfig


@runtime_checkable
class TokenIssuer(Protocol):
    """Gives a candidate access to a session room; the room carries the config (ADR-003 R8)."""

    def issue(self, *, room: str, config: SessionConfig) -> str: ...

    @property
    def public_url(self) -> str: ...
