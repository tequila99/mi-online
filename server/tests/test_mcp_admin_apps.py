"""ADR-012: exercise the installed SDK without a database or production changes."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Annotated, Any
from uuid import UUID, uuid4

import httpx2
import pytest
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, PlainSerializer
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from mockint.mcp.context import current_principal, principal_context
from mockint.ports.personal_tokens import TokenPrincipal


def serialize_subject(value: str) -> str:
    return f"{current_principal().user_id}:{value}"


class SubjectReply(BaseModel):
    subject: Annotated[str, PlainSerializer(serialize_subject)]


@dataclass
class Host:
    app: Starlette = field(init=False)
    apps: dict[str, ASGIApp] = field(default_factory=dict, init=False)
    principals: dict[str, TokenPrincipal] = field(default_factory=dict, init=False)
    barrier: asyncio.Barrier = field(default_factory=lambda: asyncio.Barrier(2))
    admin_calls: int = 0
    resets: int = 0
    entered: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        servers: list[MCPServer[None]] = []
        for role in ("user", "admin"):
            self.principals[role] = TokenPrincipal(
                user_id=uuid4(),
                token_id=uuid4(),
                scopes=("read", "admin") if role == "admin" else ("read",),
                display_prefix="test",
            )
            server: MCPServer[None] = MCPServer(role, instructions=f"{role} instructions")
            annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

            @server.tool(annotations=annotations)
            async def ping(overlap: bool = False, fail: bool = False) -> SubjectReply:
                before = current_principal()
                if overlap:
                    self.entered.set()
                    await self.barrier.wait()
                if fail:
                    raise ToolError("expected failure")
                assert current_principal() == before
                return SubjectReply(subject=str(before.user_id))

            if role == "admin":

                @server.tool(annotations=annotations)
                async def admin_ping() -> str:
                    self.admin_calls += 1
                    return "administrative data"

            self.apps[role] = server.streamable_http_app(
                stateless_http=True,
                json_response=True,
                max_request_body_size=65536,
                transport_security=TransportSecuritySettings(
                    enable_dns_rebinding_protection=True,
                    allowed_hosts=["testserver"],
                    allowed_origins=["http://testserver"],
                ),
            )
            servers.append(server)

        @asynccontextmanager
        async def lifespan(app: Starlette) -> AsyncIterator[None]:
            async with AsyncExitStack() as stack:
                for server in servers:
                    await stack.enter_async_context(server.session_manager.run())
                yield

        self.app = Starlette(routes=[Route("/mcp", self)], lifespan=lifespan)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        role = dict(scope["headers"])[b"x-role"].decode()
        outer = principal_context.get(None)
        principal = replace(
            self.principals[role], user_id=UUID(dict(scope["headers"])[b"x-subject"].decode())
        )
        token = principal_context.set(principal)
        try:
            await self.apps[role](scope, receive, send)
        finally:
            principal_context.reset(token)
            assert principal_context.get(None) == outer
            self.resets += 1

    async def rpc(
        self, role: str, method: str, params: dict[str, Any], *, user_id: UUID | None = None
    ) -> dict[str, Any]:
        # A fresh client for every request proves that initialize creates no affinity.
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={
                "Accept": "application/json, text/event-stream",
                "x-role": role,
                "x-subject": str(user_id or self.principals[role].user_id),
            },
        ) as client:
            response = await client.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            )
        assert response.status_code == 200, response.text
        assert "mcp-session-id" not in response.headers
        payload = response.json()
        assert isinstance(payload, dict)
        return payload


@pytest.fixture
def host() -> Host:
    return Host()


@pytest.mark.parametrize("role", ["user", "admin"])
async def test_initialize_tools_and_serialization(host: Host, role: str) -> None:
    async with host.app.router.lifespan_context(host.app):
        initialized = await host.rpc(
            role,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        assert initialized["result"]["instructions"] == f"{role} instructions"
        tools = (await host.rpc(role, "tools/list", {}))["result"]["tools"]
        assert {tool["name"] for tool in tools} == (
            {"ping", "admin_ping"} if role == "admin" else {"ping"}
        )
        for tool in tools:
            assert tool["annotations"]["readOnlyHint"] is True
            assert tool["annotations"]["destructiveHint"] is False
        reply = (await host.rpc(role, "tools/call", {"name": "ping"}))["result"]
        assert not reply["isError"]
        assert json.loads(reply["content"][0]["text"]) == reply["structuredContent"]
        assert (
            reply["structuredContent"]["subject"]
            == f"{host.principals[role].user_id}:{host.principals[role].user_id}"
        )
        if role == "admin":
            assert not (await host.rpc(role, "tools/call", {"name": "admin_ping"}))["result"][
                "isError"
            ]
            assert host.admin_calls == 1


async def test_unknown_admin_tool_is_indistinguishable(host: Host) -> None:
    async with host.app.router.lifespan_context(host.app):
        results = []
        for name in ("admin_ping", "no_such_tool"):
            reply = await host.rpc("user", "tools/call", {"name": name})
            assert reply["result"]["isError"] is True
            results.append(json.dumps(reply).replace(name, "UNKNOWN"))
        assert results[0] == results[1]
        assert host.admin_calls == 0


@pytest.mark.parametrize("roles", [("user", "admin"), ("user", "user"), ("admin", "admin")])
async def test_concurrent_contexts_and_error_cleanup(host: Host, roles: tuple[str, str]) -> None:
    async with host.app.router.lifespan_context(host.app):
        users = [uuid4(), uuid4()]
        replies = await asyncio.wait_for(
            asyncio.gather(
                *(
                    host.rpc(
                        role,
                        "tools/call",
                        {"name": "ping", "arguments": {"overlap": True}},
                        user_id=user,
                    )
                    for role, user in zip(roles, users, strict=True)
                )
            ),
            timeout=5,
        )
        subjects = [reply["result"]["structuredContent"]["subject"] for reply in replies]
        assert subjects == [f"{user}:{user}" for user in users]
        for reply in replies:
            result = reply["result"]
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
        failed = await host.rpc(
            "admin", "tools/call", {"name": "ping", "arguments": {"fail": True}}
        )
        assert failed["result"]["isError"] is True
        assert "expected failure" in failed["result"]["content"][0]["text"]
        assert principal_context.get(None) is None
        assert host.resets == 3


async def test_cancelled_request_resets_context(host: Host) -> None:
    async with host.app.router.lifespan_context(host.app):
        request = asyncio.create_task(
            host.rpc("admin", "tools/call", {"name": "ping", "arguments": {"overlap": True}})
        )
        await asyncio.wait_for(host.entered.wait(), timeout=5)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert host.resets == 1
        assert principal_context.get(None) is None
        assert not (await host.rpc("user", "tools/call", {"name": "ping"}))["result"]["isError"]


@pytest.mark.parametrize("role", ["user", "admin"])
async def test_sequential_subject_switch(host: Host, role: str) -> None:
    async with host.app.router.lifespan_context(host.app):
        for user in (uuid4(), uuid4()):
            result = (await host.rpc(role, "tools/call", {"name": "ping"}, user_id=user))["result"]
            assert result["structuredContent"] == {"subject": f"{user}:{user}"}
            assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
            assert principal_context.get(None) is None
