from mcp.server.mcpserver import MCPServer

from mockint.application.admin_mutations import AdminMutations
from mockint.application.admin_service import AdminService
from mockint.mcp.tools.admin import register_admin
from mockint.mcp.tools.mutations import register_mutations
from mockint.mcp.tools.read import Reader, register_read
from mockint.mcp.untrusted import UNTRUSTED_RULE


def build_mcp(
    reader: Reader, admin: AdminService | None = None, mutations: AdminMutations | None = None
) -> MCPServer[None]:
    """The regular application, or with ``admin`` the administrative one (ADR-011)."""
    server: MCPServer[None] = MCPServer(
        "mockint", instructions=UNTRUSTED_RULE if admin is not None else None
    )
    register_read(server, reader)
    if admin is not None:
        register_admin(server, reader, admin)
        if mutations is not None:
            register_mutations(server, mutations)
    return server
