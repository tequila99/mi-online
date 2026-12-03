from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import httpx2
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.api.app import build_app
from mockint.application.interview_assistant import InterviewAssistant
from mockint.application.sessions import SessionService
from mockint.bootstrap.api_app import build_services
from mockint.config import Settings
from mockint.domain.records import SessionStatus
from mockint.domain.session import SessionConfig
from tests.test_api_flows import CONFIG


async def test_block_api_early_rejection_and_running_reconnect(
    engine: AsyncEngine,
    migrated_url: str,
    tmp_path: Path,
) -> None:
    services = build_services(
        Settings(
            _env_file=None,
            database_url=migrated_url,
            blob_root=tmp_path,
            allow_unauthenticated=True,
            livekit_api_secret=SecretStr("test-secret" * 4),
        )
    )
    user = services.user_id
    await services.users.ensure(user)
    active = await services.sessions.create(user, SessionConfig.model_validate(CONFIG).snapshot())
    created = await services.sessions.create(user, active.config)
    await services.sessions.reserve(user, created.id, None)
    await services.sessions.set_status(user, active.id, SessionStatus.ACTIVE)
    assistant = AsyncMock(spec=InterviewAssistant)
    services = replace(
        services,
        session_service=SessionService(
            sessions=services.sessions,
            cvs=services.cvs,
            events=services.events,
            tokens=services.session_service._tokens,
            assistant=assistant,
            blocks=services.blocks,
        ),
    )
    assert services.blocks is not None
    # Disable actual deliveries for this service-level manual scenario.
    services.blocks.notifier = None
    block = await services.blocks.block(
        user,
        actor_id=user,
        token_prefix="service",
        expires_at=None,
        internal_note="INTERNAL SECRET",
        public_reason="public reason",
    )
    app = build_app(services, version="test")
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for path, body in [
            ("/api/sessions", {"config": CONFIG}),
            (f"/api/sessions/{created.id}/token", {}),
        ]:
            response = await client.post(path, json=body)
            assert response.status_code == 403, response.text
            assert response.json() == {
                "code": "user_blocked",
                "reason": "public reason",
                "until": None,
            }
        assistant.name.assert_not_awaited()
        assert (await client.post(f"/api/sessions/{active.id}/token")).status_code == 200
        await services.blocks.unblock(user, actor_id=user, token_prefix="service")
        assert (await client.post(f"/api/sessions/{created.id}/token")).status_code == 200
    assert block.user_id == user
