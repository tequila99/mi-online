from contextvars import ContextVar

from mockint.ports.personal_tokens import TokenPrincipal

principal_context: ContextVar[TokenPrincipal] = ContextVar("mcp_principal")


def current_principal() -> TokenPrincipal:
    return principal_context.get()
