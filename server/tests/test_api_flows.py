"""API flows over a real Postgres, in-process ASGI (S3). The LLM is faked."""

import dataclasses
import shutil
import uuid
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx2
import pytest
from livekit import api as lk
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.adapters.pypdf_text import PypdfTextExtractor
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.application.cv import CVService
from mockint.bootstrap.api_app import build_services
from mockint.config import Settings
from mockint.domain.cv import CVProfile
from mockint.domain.llm import ChatMessage
from mockint.domain.records import ReportStatus
from mockint.domain.session import SessionConfig
from tests.test_cv_service import make_pdf
from tests.test_report import _report

FIXTURES = Path(__file__).parent / "fixtures"
CONFIG = {
    "scope": ["postgres"],
    "tech_level": "senior",
    "language_level": "B2",
    "duration_min": 15,
}


class FakeLLM:
    def __init__(self) -> None:
        self.fail = False
        self.calls = 0

    async def complete(  # type: ignore[no-untyped-def]
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: Any = None
    ):
        self.calls += 1
        if self.fail:
            raise RuntimeError("llm is down")
        assert response_schema is CVProfile
        assert "Python" in messages[-1].content
        return CVProfile(grade="senior", stack=["python"], years_experience=8, summary="s")

    def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        raise NotImplementedError


@dataclasses.dataclass
class Env:
    http: httpx2.AsyncClient
    services: Services
    llm: FakeLLM
    blob_root: Path


@pytest.fixture
async def env(engine: AsyncEngine, migrated_url: str, tmp_path: Path) -> AsyncIterator[Env]:
    settings = Settings(
        _env_file=None,
        database_url=migrated_url,
        blob_root=tmp_path,
        livekit_api_secret=SecretStr("s" * 40),
        allow_unauthenticated=True,
        cv_max_bytes=20_000,
    )
    services = build_services(settings)
    llm = FakeLLM()
    cv_service = CVService(
        blobs=services.blob_store,
        cvs=services.cvs,
        extractor=PypdfTextExtractor(),
        llm=llm,
        model="m",
        max_bytes=settings.cv_max_bytes,
    )
    services = dataclasses.replace(services, cv_service=cv_service)
    app = build_app(services, version="test")
    # The lifespan creates the default owner, as on a real start.
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as http,
    ):
        yield Env(http, services, llm, tmp_path)


async def _create_session(env: Env, **extra: Any) -> dict[str, Any]:
    resp = await env.http.post("/api/sessions", json={"config": CONFIG, **extra})
    assert resp.status_code == 201, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def test_session_create_get_list(env: Env) -> None:
    created = await _create_session(env)
    assert created["config"]["interview_language"] == "en"

    got = (await env.http.get(f"/api/sessions/{created['session_id']}")).json()
    assert got["status"] == "created"
    assert got["config"] == created["config"]
    listed = (await env.http.get("/api/sessions")).json()
    assert [s["session_id"] for s in listed] == [created["session_id"]]

    assert (await env.http.get(f"/api/sessions/{uuid.uuid4()}")).status_code == 404


async def test_session_with_unknown_cv_is_404(env: Env) -> None:
    resp = await env.http.post("/api/sessions", json={"config": CONFIG, "cv_id": str(uuid.uuid4())})
    assert resp.status_code == 404


async def test_token_carries_room_and_frozen_config(env: Env) -> None:
    created = await _create_session(env)
    resp = await env.http.post(f"/api/sessions/{created['session_id']}/token")
    assert resp.status_code == 200
    body = resp.json()
    assert body["room"] == f"session-{created['session_id']}"
    assert body["url"] == "ws://localhost:7880"

    claims = lk.TokenVerifier("devkey", "s" * 40).verify(body["token"])
    assert claims.video is not None
    assert claims.video.room == body["room"]
    assert claims.room_config is not None
    assert SessionConfig.model_validate_json(claims.room_config.metadata).scope == ["postgres"]

    missing = await env.http.post(f"/api/sessions/{uuid.uuid4()}/token")
    assert missing.status_code == 404


async def test_token_refused_for_closed_session(env: Env, engine: AsyncEngine) -> None:
    created = await _create_session(env)
    from sqlalchemy import text

    async with engine.begin() as conn:
        await conn.execute(text("UPDATE session SET status = 'completed'"))
    resp = await env.http.post(f"/api/sessions/{created['session_id']}/token")
    assert resp.status_code == 409


async def test_events_come_from_the_agent_log(env: Env) -> None:
    created = await _create_session(env)
    log_dir = env.blob_root / "sessions" / created["session_id"]
    log_dir.mkdir(parents=True)
    shutil.copy(FIXTURES / "session_events.jsonl", log_dir / "events.jsonl")

    resp = await env.http.get(f"/api/sessions/{created['session_id']}/events")
    assert resp.status_code == 200
    types = {e["type"] for e in resp.json()}
    assert "user_turn" in types
    assert (await env.http.get(f"/api/sessions/{uuid.uuid4()}/events")).status_code == 404


async def test_cv_upload_parses_profile_and_binds_to_session(env: Env) -> None:
    pdf = make_pdf("Python developer, 8 years")
    resp = await env.http.post("/api/cv", files={"file": ("cv.pdf", pdf, "application/pdf")})
    assert resp.status_code == 201, resp.text
    cv = resp.json()
    assert cv["profile"]["grade"] == "senior"
    assert (env.blob_root / "cv").exists()

    assert (await env.http.get(f"/api/cv/{cv['cv_id']}")).json()["profile"]["stack"] == ["python"]
    assert (await _create_session(env, cv_id=cv["cv_id"]))["session_id"]


async def test_cv_profile_can_be_corrected_by_hand(env: Env) -> None:
    pdf = make_pdf("Python developer")
    cv = (await env.http.post("/api/cv", files={"file": ("cv.pdf", pdf)})).json()
    fixed = {"grade": "lead", "stack": ["python", "go"], "projects": [{"name": "X"}]}
    resp = await env.http.put(f"/api/cv/{cv['cv_id']}/profile", json=fixed)
    assert resp.status_code == 200
    assert (await env.http.get(f"/api/cv/{cv['cv_id']}")).json()["profile"]["grade"] == "lead"
    assert (await env.http.put(f"/api/cv/{uuid.uuid4()}/profile", json=fixed)).status_code == 404


async def test_cv_kept_without_profile_when_llm_fails_then_reparsed(env: Env) -> None:
    env.llm.fail = True
    pdf = make_pdf("Python developer")
    resp = await env.http.post("/api/cv", files={"file": ("cv.pdf", pdf)})
    assert resp.status_code == 201
    cv = resp.json()
    assert cv["profile"] is None

    env.llm.fail = False
    again = await env.http.post(f"/api/cv/{cv['cv_id']}/parse")
    assert again.json()["profile"]["grade"] == "senior"


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"hello", 415),
        (make_pdf(None), 422),
        (make_pdf("x" * 30_000), 413),
    ],
)
async def test_cv_rejections(env: Env, data: bytes, status: int) -> None:
    resp = await env.http.post("/api/cv", files={"file": ("cv.pdf", data)})
    assert resp.status_code == status
    assert env.llm.calls == 0


async def test_reports_lifecycle(env: Env) -> None:
    created = await _create_session(env)
    sid = uuid.UUID(created["session_id"])
    user_id = uuid.UUID(created["user_id"])
    services = env.services

    assert (await env.http.get(f"/api/reports/{sid}")).status_code == 404

    await services.reports.get_or_create(user_id, sid)
    assert (await env.http.get(f"/api/reports/{sid}/status")).json()["status"] == "pending"
    assert (await env.http.get(f"/api/reports/{sid}")).status_code == 409

    body = _report()
    body["meta"]["session_id"] = str(sid)
    body["meta"]["user_id"] = str(user_id)
    await services.reports.add_version(user_id, sid, prompt_version="p", model="m", body=body)
    await services.reports.set_status(user_id, sid, ReportStatus.READY, partial=True)

    report = await env.http.get(f"/api/reports/{sid}")
    assert report.status_code == 200
    assert report.json()["language"]["cefr"] == "B2"
    summary = (await env.http.get("/api/reports")).json()
    assert summary == [
        {
            "session_id": str(sid),
            "user_id": str(user_id),
            "created_at": summary[0]["created_at"],
            "cefr": "B2",
            "partial": True,
            "status": "ready",
        }
    ]


async def test_report_status_stream_ends_when_ready(env: Env) -> None:
    created = await _create_session(env)
    sid = uuid.UUID(created["session_id"])
    user_id = uuid.UUID(created["user_id"])
    services = env.services
    await services.reports.get_or_create(user_id, sid)
    await services.reports.set_status(user_id, sid, ReportStatus.READY)

    resp = await env.http.get(f"/api/reports/{sid}/stream")
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.text == f'event: status\ndata: {{"session_id": "{sid}", "status": "ready"}}\n\n'
    assert (await env.http.get(f"/api/reports/{uuid.uuid4()}/stream")).status_code == 404


async def test_token_keeps_the_room_open_for_the_reconnect_window(env: Env) -> None:
    created = await _create_session(env)
    token = (await env.http.post(f"/api/sessions/{created['session_id']}/token")).json()["token"]
    claims = lk.TokenVerifier("devkey", "s" * 40).verify(token)
    assert claims.room_config is not None
    assert claims.room_config.departure_timeout == 300 + 15
