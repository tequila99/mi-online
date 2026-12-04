import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from mockint.adapters.memory_cache import InMemoryTtlCache
from mockint.adapters.postgres.tables import AuthAccountRow
from mockint.api.deps import Principal, require_principal
from mockint.application.admin_access import CachedAdminAccess
from mockint.application.personal_tokens import PersonalTokenService
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.mcp.context import current_principal
from mockint.mcp.gate import McpGate
from mockint.ports.admin import AdminDirectory
from mockint.ports.personal_tokens import TokenPrincipal


@pytest.mark.parametrize(
    ("kind", "verified", "listed", "expected"),
    [
        ("account", True, True, ["read", "admin"]),
        ("account", False, True, ["read"]),
        ("account", True, False, ["read"]),
        ("telegram", True, True, ["read"]),
    ],
)
async def test_issue_admin_scope(
    engine: AsyncEngine,
    migrated_url: str,
    tmp_path: Path,
    kind: str,
    verified: bool,
    listed: bool,
    expected: list[str],
) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=migrated_url,
            blob_root=tmp_path,
            mcp_enabled=True,
            admin_emails="admin@example.com" if listed else "",
        )
    )
    services = app.state.services
    user = uuid4()
    await services.users.ensure(user)
    async with async_sessionmaker(engine).begin() as db:
        db.add(
            AuthAccountRow(
                email="admin@example.com",
                user_id=user,
                password_hash="unused",
                verification_id=None if verified else uuid4(),
            )
        )

    async def principal() -> Principal:
        return Principal(user, kind)  # type: ignore[arg-type]

    app.dependency_overrides[require_principal] = principal
    app.state.services = replace(services, notifier=None)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/tokens", json={"name": "test", "ttl_days": 365})
        assert response.status_code == 201, response.text
        tokens = (await client.get("/api/tokens")).json()
    assert tokens[0]["scopes"] == expected
    lifetime = datetime.fromisoformat(tokens[0]["expires_at"]) - datetime.fromisoformat(
        tokens[0]["created_at"]
    )
    # An administrative token is capped at 30 days; others keep the requested lifetime.
    assert lifetime.days == (30 if "admin" in expected else 365)


async def test_gate_effective_scopes_and_expiry() -> None:
    user = uuid4()
    principal = TokenPrincipal(user, uuid4(), ("read", "admin"), "prefix")
    tokens = AsyncMock(spec=PersonalTokenService)
    tokens.verify.return_value = principal
    directory = AsyncMock(spec=AdminDirectory)
    directory.is_admin.return_value = True
    now = [0.0]
    access = CachedAdminAccess(directory, InMemoryTtlCache(clock=lambda: now[0]), 60)

    async def application(scope: Scope, receive: Receive, send: Send) -> None:
        await JSONResponse({"scopes": current_principal().scopes})(scope, receive, send)

    gate = McpGate(
        application,
        tokens,
        ip_limit=100,
        failure_limit=100,
        token_limit=100,
        max_body=1024,
        admin_access=access,
        admin_app=application,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=gate),
        base_url="http://testserver",
        headers={"Authorization": "Bearer test"},
    ) as client:

        async def scopes() -> list[str]:
            response = await client.post("/mcp", content=json.dumps({"method": "ping"}))
            assert response.status_code == 200
            result: list[str] = response.json()["scopes"]
            return result

        assert await scopes() == ["read", "admin"]
        directory.is_admin.return_value = False
        assert await scopes() == ["read", "admin"]
        now[0] = 60
        assert await scopes() == ["read"]
        assert principal.scopes == ("read", "admin")
        directory.is_admin.return_value = True
        tokens.verify.return_value = replace(principal, scopes=("read",))
        assert await scopes() == ["read"]  # old tokens are never promoted
        tokens.verify.return_value = principal
        now[0] = 120
        directory.is_admin.side_effect = RuntimeError("database failed")
        assert await scopes() == ["read"]
        directory.is_admin.side_effect = None
        gate.apps.pop("admin")  # no administrative application: the scope is dropped
        now[0] = 180
        assert await scopes() == ["read"]
