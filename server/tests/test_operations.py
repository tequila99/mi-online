import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.postgres.db import create_session_factory
from mockint.adapters.postgres.housekeeping import PostgresHousekeepingRepository
from mockint.adapters.postgres.tables import AuthSessionRow, LoginTicketRow, TelegramIdentityRow
from mockint.adapters.postgres.telegram_auth import PostgresTelegramAuth
from mockint.api.rate_limit import FixedWindowLimiter
from mockint.application.housekeeping import Housekeeper
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.ports.auth import TelegramLaunch, TelegramRegistrationClosed
from tests.test_telegram_auth import SECRET
from tests.test_telegram_init_data import BOT, signed


def test_windows_and_eviction() -> None:
    now = [0.0]
    limiter = FixedWindowLimiter(2, 60, 2, clock=lambda: now[0])
    assert limiter.check("a") == limiter.check("a") == 0
    assert limiter.check("a") == 60
    now[0] = 0.5
    assert limiter.check("a") == 60
    limiter.check("b")
    limiter.check("c")
    assert limiter.check("a") == 0  # oldest key evicted
    now[0] = 61
    assert limiter.check("a") == limiter.check("a") == 0
    assert len(limiter._windows) == 1
    disabled = FixedWindowLimiter(0, clock=lambda: now[0])
    for _ in range(100):
        assert disabled.check("a") == 0
    assert not disabled._windows


async def test_cap_serializes_first_logins(engine: AsyncEngine) -> None:
    db = create_session_factory(engine)
    auth = PostgresTelegramAuth(db, SECRET, frozenset(), 1)
    launches = [TelegramLaunch(i, None, "en", int(time.time()), 0) for i in (1, 2)]
    results = await asyncio.gather(*(auth.login(x) for x in launches), return_exceptions=True)
    assert sum(isinstance(x, TelegramRegistrationClosed) for x in results) == 1
    async with db() as conn:
        assert await conn.scalar(select(func.count()).select_from(TelegramIdentityRow)) == 1
        identity = await conn.scalar(select(TelegramIdentityRow))
        assert identity is not None
        existing = next(x for x in launches if x.telegram_id == identity.telegram_id)
    await auth.login(existing)
    with pytest.raises(TelegramRegistrationClosed):
        await auth.login(TelegramLaunch(3, None, None, int(time.time()), 0))


async def test_housekeeping_retention(engine: AsyncEngine) -> None:
    db = create_session_factory(engine)
    auth = PostgresTelegramAuth(db, SECRET, frozenset())
    _, user = await auth.login(TelegramLaunch(1, None, None, int(time.time()), 0))
    now = datetime.now(UTC)
    old, recent, future = (
        now - timedelta(days=2),
        now - timedelta(seconds=1),
        now + timedelta(days=2),
    )
    async with db.begin() as conn:
        conn.add_all(
            [
                LoginTicketRow(
                    token_hash=str(i) * 64,
                    user_id=user,
                    return_to="/",
                    expires_at=exp,
                    used_at=used,
                )
                for i, exp, used in [
                    (1, old, None),
                    (2, future, old),
                    (3, recent, None),
                    (4, future, recent),
                    (5, future, None),
                ]
            ]
        )
        session = await conn.scalar(select(AuthSessionRow))
        assert session is not None
        session.expires_at = recent
        conn.add(AuthSessionRow(user_id=user, refresh_id=uuid4(), expires_at=future))
    await Housekeeper(PostgresHousekeepingRepository(db)).run_once(now=now)
    async with db() as conn:
        assert set(await conn.scalars(select(LoginTicketRow.token_hash))) == {
            str(i) * 64 for i in (3, 4, 5)
        }
        assert await conn.scalar(select(func.count()).select_from(AuthSessionRow)) == 1


async def test_api_limits_and_private_logs(
    engine: AsyncEngine,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="mockint.auth.telegram")
    app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr(SECRET),
            telegram_bot_tokens=SecretStr(BOT),
            rate_limit_tg_login_ip=30,
            rate_limit_tg_login_user=1,
            rate_limit_ticket_issue=1,
            rate_limit_ticket_redeem=2,
        )
    )
    headers = {"origin": "http://localhost:9000"}
    clock = [0.0]
    for limiter in app.state.rate_limiters.values():
        limiter.clock = lambda: clock[0]
    raw = signed(auth_date=str(int(time.time())))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://localhost:9000", headers=headers
    ) as client:
        # Forged input must not consume the signed user's bucket.
        assert (
            await client.post("/api/auth/telegram", json={"init_data": raw + "x"})
        ).status_code == 401
        login = await client.post("/api/auth/telegram", json={"init_data": raw})
        assert login.status_code == 200
        token = login.json()["access_token"]

        async def limited(
            path: str, body: dict[str, str], extra: dict[str, str] | None = None
        ) -> None:
            response = await client.post(path, json=body, headers=extra)
            assert response.status_code == 429
            assert 1 <= int(response.headers["retry-after"]) <= 60
            assert response.json() == {"detail": "Too many requests"}

        await limited("/api/auth/telegram", {"init_data": raw})
        # Separate IP bucket, including rejected signatures.
        for _ in range(27):
            assert (
                await client.post("/api/auth/telegram", json={"init_data": "bad"})
            ).status_code == 401
        await limited("/api/auth/telegram", {"init_data": "bad"})
        clock[0] = 61
        assert (
            await client.post("/api/auth/telegram", json={"init_data": "bad"})
        ).status_code == 401
        assert (await client.post("/api/auth/telegram", json={"init_data": raw})).status_code == 200
        extra = {"x-mockint-token": token}
        issued = await client.post("/api/auth/ticket", json={"return_to": "/"}, headers=extra)
        assert issued.status_code == 200
        await limited("/api/auth/ticket", {"return_to": "/"}, extra)
        ticket = issued.json()["url"].split("?t=")[1]
        assert (
            await client.post("/api/auth/ticket/peek", json={"ticket": ticket})
        ).status_code == 200
        assert (
            await client.post("/api/auth/ticket/redeem", json={"ticket": ticket})
        ).status_code == 200
        await limited("/api/auth/ticket/peek", {"ticket": ticket})
        await limited("/api/auth/ticket/redeem", {"ticket": ticket})
    for secret in (raw, token, ticket, BOT, "Alice", "init_data"):
        assert secret not in caplog.text
    for event in (
        "outcome=ok",
        "outcome=rejected",
        "outcome=rate_limited",
        "outcome=issued",
        "outcome=redeemed",
    ):
        assert event in caplog.text


async def test_api_cap_and_disabled_limits(engine: AsyncEngine, tmp_path: Path) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr(SECRET),
            telegram_bot_tokens=SecretStr(BOT),
            telegram_max_new_users_per_day=1,
            rate_limit_tg_login_ip=0,
            rate_limit_tg_login_user=0,
            rate_limit_ticket_issue=0,
            rate_limit_ticket_redeem=0,
        )
    )
    body = {"init_data": signed(auth_date=str(int(time.time())))}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://localhost:9000",
        headers={"origin": "http://localhost:9000"},
    ) as client:
        for _ in range(32):
            response = await client.post("/api/auth/telegram", json=body)
            assert response.status_code == 200
        other = signed(auth_date=str(int(time.time())), user=json.dumps({"id": 99}))
        denied = await client.post("/api/auth/telegram", json={"init_data": other})
        assert denied.status_code == 403
        assert denied.json()["detail"] == "Registration is temporarily closed"
        token = response.json()["access_token"]
        for _ in range(21):
            issued = await client.post(
                "/api/auth/ticket", json={"return_to": "/"}, headers={"x-mockint-token": token}
            )
            assert issued.status_code == 200
            ticket = issued.json()["url"].split("?t=")[1]
            for route in ("peek", "redeem"):
                assert (
                    await client.post(f"/api/auth/ticket/{route}", json={"ticket": ticket})
                ).status_code == 200
