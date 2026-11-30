import asyncio
import hashlib
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.login_ticket import PostgresLoginTickets
from mockint.adapters.postgres.tables import LoginTicketRow
from mockint.adapters.postgres.telegram_auth import PostgresTelegramAuth
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.ports.auth import TelegramLaunch, TicketRejected
from tests.test_telegram_auth import SECRET
from tests.test_telegram_init_data import BOT, signed


async def test_ticket_storage_expiry_and_race(engine: AsyncEngine) -> None:
    db = create_session_factory(engine)
    telegram = PostgresTelegramAuth(db, SECRET, frozenset())
    _, user = await telegram.login(TelegramLaunch(42, None, "ru", int(time.time()), 0, "Alice"))
    tickets = PostgresLoginTickets(db)
    token = await tickets.issue(user, "/cv")
    async with db() as conn:
        row = (await conn.scalars(select(LoginTicketRow))).one()
        assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert token not in row.token_hash
    assert await tickets.peek(token) == "Alice"
    assert await tickets.peek(token) == "Alice"
    _, nameless = await telegram.login(TelegramLaunch(43, None, None, int(time.time()), 0))
    assert await tickets.peek(await tickets.issue(nameless, "/")) is None
    results = await asyncio.gather(
        tickets.redeem(token), tickets.redeem(token), return_exceptions=True
    )
    assert sum(result == (user, "/cv") for result in results) == 1
    assert sum(isinstance(result, TicketRejected) for result in results) == 1
    with pytest.raises(TicketRejected):
        await tickets.peek(token)
    expired = await tickets.issue(user, "/")
    async with db.begin() as conn:
        await conn.execute(
            update(LoginTicketRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    for action in (tickets.peek, tickets.redeem):
        with pytest.raises(TicketRejected):
            await action(expired)
        with pytest.raises(TicketRejected):
            await action("invalid")


async def test_ticket_http(engine: AsyncEngine, tmp_path: Path) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr(SECRET),
            telegram_bot_tokens=SecretStr(BOT),
            api_key=SecretStr("integration-key"),
        )
    )
    origin = {"Origin": "http://localhost:9000"}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://localhost:9000"
    ) as client:
        login = await client.post(
            "/api/auth/telegram",
            headers=origin,
            json={"init_data": signed(auth_date=str(int(time.time())))},
        )
        headers = {"X-Mockint-Token": login.json()["access_token"]}
        for invalid in ("//evil.example", "https://evil.example", "/cv\n"):
            assert (
                await client.post("/api/auth/ticket", headers=headers, json={"return_to": invalid})
            ).status_code == 422
        issued = await client.post("/api/auth/ticket", headers=headers, json={"return_to": "/cv"})
        assert issued.status_code == 200
        assert issued.headers["cache-control"] == "no-store"
        assert issued.json()["expires_in"] == 60
        token = issued.json()["url"].split("?t=")[1]
        payload = {"ticket": token}
        for action in ("peek", "redeem"):
            assert (
                await client.post(f"/api/auth/ticket/{action}", json=payload)
            ).status_code == 403
        for _ in range(2):
            response = await client.post("/api/auth/ticket/peek", headers=origin, json=payload)
            assert response.status_code == 200
            assert response.json()["display_name"].startswith("@")
        redeemed = await client.post("/api/auth/ticket/redeem", headers=origin, json=payload)
        assert redeemed.status_code == 200
        assert redeemed.json() == {"return_to": "/cv"}
        assert "mockint_access" in client.cookies
        assert "mockint_refresh" in client.cookies
        assert (await client.get("/api/auth/session")).status_code == 200
        assert (await client.post("/api/auth/refresh", headers=origin)).status_code == 204
        assert (
            await client.post("/api/auth/ticket/redeem", headers=origin, json=payload)
        ).status_code == 400
        assert (
            await client.post(
                "/api/auth/ticket",
                headers={"X-API-Key": "integration-key"},
                json={"return_to": "/"},
            )
        ).status_code == 403
