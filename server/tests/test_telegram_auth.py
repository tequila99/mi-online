import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.postgres.auth import PostgresAuth
from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.tables import (
    FREE_TIER_ID,
    AuthAccountRow,
    AuthSessionRow,
    TelegramIdentityRow,
    UserRow,
)
from mockint.adapters.postgres.telegram_auth import PostgresTelegramAuth
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.ports.auth import AuthRejected, TelegramLaunch, TelegramNotAllowed
from tests.test_telegram_init_data import BOT, signed

SECRET = "test-jwt-secret-at-least-thirty-two-bytes"


async def test_identity_race_and_access(engine: AsyncEngine) -> None:
    db = create_session_factory(engine)
    telegram = PostgresTelegramAuth(db, SECRET, frozenset({"alice"}))
    auth = PostgresAuth(
        db, SECRET, "http://localhost:9000", mail_key="", sender="", allowed_emails=frozenset()
    )
    launch = TelegramLaunch(42, "Alice", "ru-RU", int(time.time()), 0)
    logins = await asyncio.gather(telegram.login(launch), telegram.login(launch))
    tokens = [token for token, _ in logins]
    users = await asyncio.gather(*(auth.authenticate(token) for token in tokens))
    assert users[0] == users[1] == logins[0][1] == logins[1][1]
    async with db() as conn:
        assert await conn.scalar(select(func.count()).select_from(UserRow)) == 1
        user = await conn.get(UserRow, users[0])
        assert user is not None
        assert user.language == "ru"
    await telegram.login(replace(launch, username="renamed", language_code="en"))
    await telegram.login(replace(launch, username=None))
    with pytest.raises(TelegramNotAllowed):
        await telegram.login(replace(launch, telegram_id=43, username=None))
    other = await auth.authenticate((await telegram.login(replace(launch, telegram_id=44)))[0])
    assert other != users[0]
    opened = PostgresTelegramAuth(db, SECRET, frozenset())
    await opened.login(replace(launch, telegram_id=45, username=None))
    async with db.begin() as conn:
        identity = await conn.get(TelegramIdentityRow, 42)
        assert identity is not None
        assert identity.username is None
        # Browser ticket sessions will have a refresh token, unlike the Mini App session.
        row = await conn.scalar(select(AuthSessionRow).where(AuthSessionRow.user_id == users[0]))
        assert row is not None
        refresh = auth._encode(
            "refresh", users[0], row.refresh_id, datetime.now(UTC) + timedelta(minutes=5)
        )
    access, _ = await auth.refresh(refresh)
    assert await auth.authenticate(access) == users[0]
    async with db.begin() as conn:
        await conn.execute(
            update(AuthSessionRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    with pytest.raises(AuthRejected):
        await auth.authenticate(tokens[0])


async def test_telegram_api(engine: AsyncEngine, tmp_path: Path) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr(SECRET),
            telegram_bot_tokens=SecretStr(BOT),
            telegram_allowed_usernames="@alice",
            admin_emails="admin@example.com",
        )
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://localhost:9000"
    ) as client:
        headers = {"Origin": "http://localhost:9000"}
        body = {"init_data": signed(auth_date=str(int(time.time())))}
        response = await client.post("/api/auth/telegram", headers=headers, json=body)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        db = create_session_factory(engine)
        admin_id, session_id = uuid4(), uuid4()
        async with db.begin() as conn:
            conn.add(UserRow(id=admin_id, tier_id=FREE_TIER_ID))
            await conn.flush()
            conn.add(
                AuthAccountRow(
                    email="admin@example.com",
                    user_id=admin_id,
                    password_hash="unused",
                    verification_id=None,
                )
            )
            conn.add(
                AuthSessionRow(
                    id=session_id,
                    user_id=admin_id,
                    refresh_id=uuid4(),
                    expires_at=datetime.now(UTC) + timedelta(days=1),
                )
            )
        assert app.state.services.auth is not None
        admin_token = app.state.services.auth._encode(
            "access", admin_id, session_id, datetime.now(UTC) + timedelta(minutes=15)
        )
        client.cookies.set("mockint_access", admin_token)
        assert (await client.get("/api/me")).json()["unlimited"] is True
        token = response.json()["access_token"]
        user = UUID(response.json()["user_id"])
        assert await app.state.services.auth.authenticate(token) == user
        tg = {"X-Mockint-Token": token}
        profile = await client.get("/api/me", headers=tg)
        assert profile.status_code == 200
        assert profile.json()["unlimited"] is False
        assert profile.json()["tier"]["code"] == "free"
        assert (
            await client.get(f"/api/sessions/{uuid4()}/diagnostics", headers=tg)
        ).status_code == 403
        assert (await client.get(f"/api/sessions/{uuid4()}/diagnostics")).status_code == 404
        assert (
            await client.patch("/api/me", headers=tg, json={"language": "en"})
        ).status_code == 200
        assert (await client.post("/api/sessions", headers=tg, json={})).status_code == 422
        assert (await client.get("/api/me", headers={"X-Mockint-Token": "junk"})).status_code == 401
        assert (
            await client.post("/api/auth/telegram", headers=headers, json={"init_data": "junk"})
        ).status_code == 401
        assert (
            await client.post(
                "/api/auth/telegram",
                headers=headers,
                json={
                    "init_data": signed(
                        auth_date=str(int(time.time())), user='{"id":99,"username":"denied"}'
                    )
                },
            )
        ).status_code == 403
        assert (await client.post("/api/auth/telegram", json=body)).status_code == 403
        # The cookie branch still enforces Origin; header presence takes precedence even if empty.
        client.cookies.set("mockint_access", token)
        assert (await client.patch("/api/me", json={"language": "ru"})).status_code == 403
        assert (await client.get("/api/me", headers={"X-Mockint-Token": ""})).status_code == 401
        preflight = await client.options(
            "/api/me",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "X-Mockint-Token",
            },
        )
        assert not any(key.lower().startswith("access-control-allow-") for key in preflight.headers)
        app.state.services = replace(app.state.services, telegram_auth=None)
        assert (
            await client.post("/api/auth/telegram", headers=headers, json=body)
        ).status_code == 503
