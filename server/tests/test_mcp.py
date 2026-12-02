import asyncio
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.postgres.personal_tokens import PostgresPersonalTokens
from mockint.adapters.postgres.tables import TelegramIdentityRow
from mockint.api.deps import ACCESS_COOKIE
from mockint.application.personal_tokens import PersonalTokenService, parse_format
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.domain.common import utc_now
from mockint.domain.events import AgentTurnEvent, AgentTurnPayload
from mockint.domain.records import LevelHistoryRecord, ReportStatus, SessionStatus
from mockint.domain.session import SessionConfigSnapshot
from mockint.ports.notifications import UserNotifier
from mockint.ports.personal_tokens import TokenLimitReached
from tests.test_api_flows import CONFIG
from tests.test_report import _report


async def test_mcp_scope_isolation_and_transport(
    engine: AsyncEngine, migrated_url: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=migrated_url,
            blob_root=tmp_path,
            app_url="http://testserver",
            mcp_max_body_bytes=1024,
            rate_limit_mcp_auth_fail_ip=2,
        )
    )
    services = app.state.services
    users = [uuid4(), uuid4()]
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client,
    ):
        for user in users:
            await services.users.ensure(user)
        db = async_sessionmaker(engine)
        async with db.begin() as session:
            session.add_all(
                [
                    TelegramIdentityRow(user_id=user, telegram_id=i + 1)
                    for i, user in enumerate(users)
                ]
            )
        _, raw_a = await services.tokens.issue(users[0], "Agent A", 30)
        record_b, raw_b = await services.tokens.issue(users[1], "Agent B", 30)
        config = SessionConfigSnapshot.model_validate(
            {**CONFIG, "interview_language": "en", "mode": "voice"}
        )
        interview = await services.sessions.create(users[0], config)
        await services.sessions.set_status(users[0], interview.id, SessionStatus.ACTIVE)
        await services.sessions.set_status(users[0], interview.id, SessionStatus.COMPLETED)

        async def rpc(method: str, params: dict[str, Any], raw: str = raw_b) -> Any:
            response = await client.post(
                "/mcp",
                headers={"Authorization": f"Bearer {raw}"},
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]

        for _ in range(3):
            missing = await client.post("/mcp", json={})
            assert missing.status_code == 401
            assert missing.headers["WWW-Authenticate"] == "Bearer"
        assert len((await rpc("tools/list", {}))["tools"]) == 6
        assert len((await rpc("prompts/list", {}))["prompts"]) == 3
        assert (await rpc("prompts/get", {"name": "review_interview"}))["messages"]
        for name in ("get_interview", "get_report", "get_transcript", "list_interviews"):
            key = "cursor" if name == "list_interviews" else "interview_id"
            for target in (interview.id, uuid4()):
                result = await rpc("tools/call", {"name": name, "arguments": {key: str(target)}})
                assert result["isError"]
                assert "Interview not found" in result["content"][0]["text"]
        own = await rpc("tools/call", {"name": "list_interviews"}, raw_a)
        assert own["structuredContent"]["items"][0]["interview_id"] == str(interview.id)
        assert (await rpc("tools/call", {"name": "list_interviews"}))["structuredContent"][
            "items"
        ] == []
        with caplog.at_level(logging.INFO):
            await rpc("tools/call", {"name": "private-tool-name"})
            await rpc(
                "tools/call", {"name": "list_interviews", "arguments": {"query": "private-query"}}
            )
        assert all(
            secret not in caplog.text
            for secret in (raw_a, raw_b, "private-tool-name", "private-query")
        )

        params = {"interview_id": str(interview.id)}
        profile = await rpc("tools/call", {"name": "get_profile"}, raw_a)
        assert profile["structuredContent"]["quota"]["remaining_today_min"] >= 0
        card = await rpc("tools/call", {"name": "get_interview", "arguments": params}, raw_a)
        assert card["structuredContent"]["interview_id"] == params["interview_id"]
        report_call = {"name": "get_report", "arguments": params}
        assert (await rpc("tools/call", report_call, raw_a))["isError"]
        await services.reports.get_or_create(users[0], interview.id)
        await services.reports.add_version(
            users[0], interview.id, prompt_version="p1", model="m", body=_report()
        )
        await services.reports.set_status(users[0], interview.id, ReportStatus.READY)
        assert (await rpc("tools/call", report_call, raw_a))["structuredContent"][
            "status"
        ] == "ready"
        await services.events.append(
            AgentTurnEvent(
                id=uuid4(),
                session_id=interview.id,
                seq=0,
                ts=utc_now(),
                offset_ms=0,
                payload=AgentTurnPayload(text="private-interview-turn"),
            )
        )
        transcript = await rpc("tools/call", {"name": "get_transcript", "arguments": params}, raw_a)
        assert transcript["structuredContent"]["turns"] == [
            {"seq": 0, "role": "interviewer", "text": "private-interview-turn"}
        ]
        assert "private-interview-turn" not in caplog.text
        await services.levels.add_many(
            [
                LevelHistoryRecord(
                    id=uuid4(),
                    user_id=users[0],
                    session_id=interview.id,
                    kind="language",
                    subject="cefr",
                    value="B2",
                    recorded_at=utc_now(),
                )
            ]
        )
        history = {"name": "get_level_history"}
        assert (await rpc("tools/call", history, raw_a))["structuredContent"]["points"][0][
            "value"
        ] == "B2"
        assert (await rpc("tools/call", history))["structuredContent"]["points"] == []

        headers = {"Authorization": f"Bearer {raw_b}"}
        assert (await client.post("/mcp", headers=headers, content=b"x" * 1025)).status_code == 413
        assert (
            await client.post("/mcp", headers={**headers, "Host": "invalid"}, json={})
        ).status_code == 421
        assert await services.tokens.revoke(users[1], record_b.id)
        assert (await client.post("/mcp", headers=headers, json={})).status_code == 401
        assert (
            await client.post("/mcp", headers={"Authorization": "Bearer bad"}, json={})
        ).status_code == 401
        assert (
            await client.post("/mcp", headers={"Authorization": f"Bearer {raw_a}"}, json={})
        ).status_code == 429


async def test_personal_token_cap_under_concurrent_issue(
    engine: AsyncEngine, migrated_url: str
) -> None:
    app = create_app(Settings(_env_file=None, database_url=migrated_url, mcp_enabled=False))
    user = uuid4()
    await app.state.services.users.ensure(user)
    db = async_sessionmaker(engine)
    repository = PostgresPersonalTokens(db, frozenset(), frozenset())
    service = PersonalTokenService(repository, 10)
    outcomes = await asyncio.gather(
        *(service.issue(user, "Concurrent", 30) for _ in range(12)),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, TokenLimitReached) for outcome in outcomes) == 2
    assert await service.count_active(user) == 10
    for outcome in outcomes:
        if isinstance(outcome, tuple):
            raw = outcome[1]
            assert parse_format(raw)
            assert not parse_format(raw[:-1])
            assert not parse_format(raw[:-1] + ("0" if raw[-1] != "0" else "1"))


async def test_token_rest_preserves_secret_when_delivery_fails(
    engine: AsyncEngine, migrated_url: str, tmp_path: Path
) -> None:
    settings = Settings(
        _env_file=None,
        database_url=migrated_url,
        blob_root=tmp_path,
        app_url="https://testserver",
        auth_jwt_secret=SecretStr("s" * 48),
    )
    app = create_app(settings)
    services = app.state.services
    fake_notifier = AsyncMock(spec=UserNotifier)
    fake_notifier.send_token.side_effect = RuntimeError("delivery error")
    app.state.services = replace(services, notifier=fake_notifier)
    user = uuid4()
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="https://testserver"
        ) as client,
    ):
        await services.users.ensure(user)
        access, _ = await services.auth.open_session(user)
        client.cookies.set(ACCESS_COOKIE, access)
        headers = {"Origin": "https://testserver"}
        body = {"name": "Agent", "ttl_days": 90, "send_to_telegram": True}
        response = await client.post("/api/tokens", json=body, headers=headers)
        assert response.status_code == 201
        issued = response.json()
        assert parse_format(issued["token"])
        assert issued["telegram"] == {"sent": False, "error": "bot_unavailable"}
        fake_notifier.token_created.assert_awaited_once()
        listed = (await client.get("/api/tokens")).json()
        assert [row["id"] for row in listed] == [issued["id"]]
        assert "token" not in listed[0]
        assert (await client.get("/api/me")).json()["mcp_enabled"]
        path = f"/api/tokens/{issued['id']}"
        assert (await client.delete(path, headers=headers)).status_code == 204
        assert (await client.get("/api/tokens")).json() == []

    disabled = create_app(settings.model_copy(update={"mcp_enabled": False}))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=disabled),
        base_url="https://testserver",
        cookies={ACCESS_COOKIE: access},
    ) as client:
        assert (await client.post("/mcp")).status_code == 404
        assert (await client.get("/api/tokens")).status_code == 503
        assert not (await client.get("/api/me")).json()["mcp_enabled"]
