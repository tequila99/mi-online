import secrets
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import UUID

from mcp.server.mcpserver.exceptions import ToolError

from mockint.ports.personal_tokens import TokenPrincipal

principal_context: ContextVar[TokenPrincipal] = ContextVar("mcp_principal")


@dataclass
class RequestState:
    """Shared by reference with the SDK's child tasks, so a tool's notes reach the gate."""

    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    target_user: UUID | None = None


request_context: ContextVar[RequestState] = ContextVar("mcp_request")


def current_principal() -> TokenPrincipal:
    return principal_context.get()


def require_admin() -> TokenPrincipal:
    """Second line of defence: the gate keeps the admin scope only after a fresh check."""
    principal = current_principal()
    if "admin" not in principal.scopes:
        raise ToolError("Unknown tool")
    return principal


def note_target(user_id: UUID) -> None:
    """Record whose data an administrative call reads, for the gate's audit line."""
    request_context.get().target_user = user_id
