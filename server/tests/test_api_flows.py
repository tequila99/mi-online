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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.postgres import tables
from mockint.adapters.postgres.repositories import PostgresSessionRepository
from mockint.adapters.pypdf_text import PypdfTextExtractor
from mockint.api.app import build_app
from mockint.api.deps import Services
from mockint.application.cv import CVService
from mockint.application.interview_assistant import InterviewAssistant, SuggestedAnswer
from mockint.application.interviewer import build_instructions
from mockint.application.sessions import SessionService
from mockint.bootstrap.api_app import build_services
from mockint.bootstrap.livekit_tokens import LiveKitTokenIssuer
from mockint.bootstrap.session_lifecycle import finalize_session, mark_started
from mockint.config import Settings
from mockint.domain.common import utc_now
from mockint.domain.cv import CVProfile
from mockint.domain.events import AgentTurnEvent, AgentTurnPayload, UserTurnEvent, UserTurnPayload
from mockint.domain.llm import ChatMessage
from mockint.domain.records import ReportStatus, SessionStatus
from mockint.domain.session import FictionalRole, SessionConfig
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


async def test_the_server_assigns_the_interviewer_voice_and_varies_it(env: Env) -> None:
    voices = []
    for _ in range(4):
        response = await env.http.post(
            "/api/sessions", json={"config": {**CONFIG, "interviewer_voice": "troy"}}
        )
        assert response.status_code == 201
        voices.append(response.json()["config"]["interviewer_voice"])
    assert all(voices)
    # Each interview avoids the voices of the three before it, whatever the client asked for.
    for index in range(3, len(voices)):
        assert voices[index] not in voices[index - 3 : index]


async def test_interview_history_search_pagination_and_latest_rating(env: Env) -> None:
    old = await _create_session(env)
    later_response = await env.http.post(
        "/api/sessions", json={"config": {**CONFIG, "scope": ["Python", "Docker"]}}
    )
    assert later_response.status_code == 201
    later = later_response.json()
    await _create_session(env)
    user_id = uuid.UUID(old["user_id"])
    sessions = env.services.sessions
    for item in (old, later):
        session_id = uuid.UUID(item["session_id"])
        await sessions.set_status(user_id, session_id, SessionStatus.ACTIVE)
        await sessions.set_status(user_id, session_id, SessionStatus.COMPLETED)

    session_id = uuid.UUID(later["session_id"])
    reports = env.services.reports
    await reports.get_or_create(user_id, session_id)
    body = _report()
    for axis in ("grammar", "vocabulary", "appropriateness", "fluency"):
        body["language"][axis]["score"] = 6
    body["language"]["cefr"] = "C2"
    body["technical"] = [{"topic": "Python", "score": 8, "comment": "OK"}]
    await reports.add_version(user_id, session_id, prompt_version="p1", model="m", body=body)
    await reports.set_status(user_id, session_id, ReportStatus.READY)

    url = "/api/sessions/history"
    first = await env.http.get(url, params={"limit": 1})
    assert first.status_code == 200, first.text
    page = first.json()
    assert page["items"][0]["session_id"] == later["session_id"]
    assert page["items"][0]["rating"] == 3.5
    assert page["items"][0]["assessed_cefr"] == "C2"
    assert page["next_cursor"] == later["session_id"]

    second = await env.http.get(url, params={"limit": 1, "before": page["next_cursor"]})
    assert second.status_code == 200, second.text
    assert [item["session_id"] for item in second.json()["items"]] == [old["session_id"]]
    assert second.json()["items"][0]["rating"] is None
    assert second.json()["next_cursor"] is None
    filtered = await env.http.get(url, params={"q": "pYtHOn C2 senior"})
    assert [item["session_id"] for item in filtered.json()["items"]] == [later["session_id"]]
    assert (await env.http.get(url, params={"q": "%"})).json()["items"] == []

    other_user = uuid.uuid4()
    await env.services.users.ensure(other_user)
    assert await sessions.list_history(other_user, limit=1, before=None, search="") == []


class FakeInterviewLLM(FakeLLM):
    def __init__(self) -> None:
        super().__init__()
        self.hint_calls = 0

    async def complete(  # type: ignore[no-untyped-def]
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: Any = None
    ):
        if response_schema is FictionalRole:
            return FictionalRole(position="Platform Engineer", company="Cobalt Dune")
        assert response_schema is SuggestedAnswer
        assert "How would you add an index?" in messages[-1].content
        assert "Cobalt Dune" in messages[-1].content
        self.hint_calls += 1
        return SuggestedAnswer(answer="I would start by inspecting the query plan.")


async def test_named_practice_session_and_private_hint(env: Env) -> None:
    llm = FakeInterviewLLM()
    tokens = LiveKitTokenIssuer(
        api_key="devkey", api_secret="s" * 40, public_url="ws://localhost:7880"
    )
    service = SessionService(
        sessions=env.services.sessions,
        cvs=env.services.cvs,
        events=env.services.events,
        tokens=tokens,
        assistant=InterviewAssistant(llm, "test"),
    )
    app = build_app(dataclasses.replace(env.services, session_service=service), version="test")
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test"
    ) as client:
        practice = {**CONFIG, "duration_min": 5, "mode": "learning"}
        created = await client.post("/api/sessions", json={"config": practice})
        assert created.status_code == 201
        saved = created.json()
        assert saved["config"]["title"] == "Cobalt Dune · Platform Engineer"
        session_id = uuid.UUID(saved["session_id"])
        path = f"/api/sessions/{session_id}"
        frozen = (await client.get(path)).json()["config"]
        assert frozen == saved["config"]
        assert "Cobalt Dune" in build_instructions(SessionConfig.model_validate(frozen))
        assert (await client.post(path + "/hint")).status_code == 409

        user_id = env.services.user_id
        await env.services.sessions.set_status(user_id, session_id, SessionStatus.ACTIVE)
        assert (await client.post(path + "/hint")).status_code == 409
        await env.services.events.append(
            AgentTurnEvent(
                id=uuid.uuid4(),
                session_id=session_id,
                seq=0,
                ts=utc_now(),
                offset_ms=0,
                payload=AgentTurnPayload(text="How would you add an index?"),
            )
        )
        first = await client.post(path + "/hint")
        assert first.status_code == 200
        assert first.json() == {
            "question_seq": 0,
            "answer": "I would start by inspecting the query plan.",
        }
        assert (await client.post(path + "/hint")).json() == first.json()
        assert llm.hint_calls == 1
        assert len(await env.services.events.read(session_id)) == 1

        outsider = dataclasses.replace(env.services, session_service=service, user_id=uuid.uuid4())
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=build_app(outsider, version="test")),
            base_url="http://test",
        ) as other:
            assert (await other.post(path + "/hint")).status_code == 404

        await env.services.events.append(
            UserTurnEvent(
                id=uuid.uuid4(),
                session_id=session_id,
                seq=1,
                ts=utc_now(),
                offset_ms=1000,
                payload=UserTurnPayload(
                    text="I would check the query plan.",
                    language="en",
                    started_ms=0,
                    ended_ms=1000,
                ),
            )
        )
        assert (await client.post(path + "/hint")).status_code == 409
        manual = await client.post(
            "/api/sessions", json={"config": {**CONFIG, "title": " Custom ", "duration_min": 60}}
        )
        assert manual.status_code == 201
        assert manual.json()["config"]["title"] == "Custom"
        assert manual.json()["config"]["duration_min"] == 60
        assert (
            await client.post(f"/api/sessions/{manual.json()['session_id']}/hint")
        ).status_code == 403
        assert (
            await client.post("/api/sessions", json={"config": {**practice, "duration_min": 7}})
        ).status_code == 422


async def test_voice_lifecycle_uses_the_account_owner(env: Env, migrated_url: str) -> None:
    owner = uuid.uuid4()
    await env.services.users.ensure(owner)
    assert owner != env.services.user_id
    config = SessionConfig.model_validate(CONFIG)
    session = await env.services.sessions.create(owner, config.snapshot())
    settings = Settings(_env_file=None, database_url=migrated_url)

    await mark_started(session.id, owner, settings)
    active = await env.services.sessions.get(owner, session.id)
    assert active is not None
    assert active.status is SessionStatus.ACTIVE
    assert active.started_at is not None

    await finalize_session(session.id, owner, "user", settings)
    finished = await env.services.sessions.get(owner, session.id)
    assert finished is not None
    assert finished.status is SessionStatus.COMPLETED
    assert finished.end_reason == "user"
    report = await env.services.reports.get(owner, session.id)
    assert report is not None
    assert report.status is ReportStatus.PENDING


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


async def test_cv_library_preserves_original_and_ai_profile(env: Env) -> None:
    pdf = make_pdf("Python developer")
    uploaded = await env.http.post(
        "/api/cv", files={"file": ("Резюме.pdf", pdf)}, data={"title": " Backend "}
    )
    assert uploaded.status_code == 201, uploaded.text
    cv = uploaded.json()
    assert cv["title"] == "Backend"
    assert cv["tags"] == ["python"]
    path = f"/api/cv/{cv['cv_id']}"
    assert (await env.http.get("/api/cv")).json()[0]["title"] == "Backend"

    renamed = await env.http.patch(path + "/title", json={"title": " Fullstack "})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Fullstack"
    assert renamed.json()["filename"] == cv["filename"]
    assert (await env.http.get("/api/cv")).json()[0]["title"] == "Fullstack"
    assert (await env.http.patch(path + "/title", json={"title": "   "})).status_code == 422

    edited = await env.http.patch(path + "/tags", json={"tags": [" Go ", "go"]})
    assert edited.json()["tags"] == ["Go"]
    assert edited.json()["profile"] == cv["profile"]
    assert (await env.http.patch(path + "/tags", json={"tags": []})).status_code == 200
    assert (await env.http.post(path + "/parse")).json()["tags"] == []

    downloaded = await env.http.get(path + "/file")
    assert downloaded.content == pdf
    assert downloaded.headers["content-type"] == "application/pdf"
    assert "filename*=UTF-8''%D0" in downloaded.headers["content-disposition"]

    session = await _create_session(env, cv_id=cv["cv_id"])
    owner = uuid.UUID(cv["user_id"])
    owner_record = await env.services.cvs.get(owner, uuid.UUID(cv["cv_id"]))
    assert owner_record is not None
    outsider = dataclasses.replace(env.services, user_id=uuid.uuid4())
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=build_app(outsider, version="test")),
        base_url="http://test",
    ) as other:
        assert (await other.get(path + "/file")).status_code == 404
        assert (await other.patch(path + "/tags", json={"tags": ["x"]})).status_code == 404
        assert (await other.patch(path + "/title", json={"title": "Other"})).status_code == 404
        assert (await other.delete(path)).status_code == 404

    assert (await env.http.delete(path)).status_code == 204
    assert (await env.http.get(path)).status_code == 404
    assert await env.services.blob_store.exists(owner_record.blob_key)
    assert (await env.http.get(path + "/file")).status_code == 404
    assert (await env.http.get("/api/cv")).json() == []
    assert (
        await env.http.post("/api/sessions", json={"config": CONFIG, "cv_id": cv["cv_id"]})
    ).status_code == 404
    stored = await env.services.sessions.get(owner, uuid.UUID(session["session_id"]))
    assert stored is not None
    assert stored.cv_id == uuid.UUID(cv["cv_id"])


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


async def test_delete_interview_preserves_data_and_enforces_ownership(
    env: Env, engine: AsyncEngine
) -> None:
    created = await _create_session(env)
    sid = uuid.UUID(created["session_id"])
    owner = uuid.UUID(created["user_id"])
    url = f"/api/sessions/{sid}"
    other = uuid.uuid4()
    await env.services.users.ensure(other)
    assert not await env.services.session_service.delete(other, sid)
    await env.services.sessions.set_status(owner, sid, SessionStatus.ACTIVE)
    assert (await env.http.delete(url)).status_code == 409
    assert await env.services.sessions.get(owner, sid) is not None
    await env.services.sessions.set_status(owner, sid, SessionStatus.COMPLETED)
    await env.services.reports.get_or_create(owner, sid)
    await env.services.reports.add_version(
        owner, sid, prompt_version="p", model="m", body=_report()
    )
    job = await env.services.jobs.enqueue(owner, "evaluate_session", {"session_id": str(sid)})
    assert await env.services.jobs.claim(["evaluate_session"], lease_s=10) is not None
    folder = env.blob_root / "sessions" / str(sid)
    folder.mkdir(parents=True)
    (folder / "events.jsonl").write_text("")
    (folder / "user-0001.wav").write_bytes(b"audio")
    assert (await env.http.delete(url)).status_code == 204
    assert (await env.http.get(url)).status_code == 404
    assert (await env.http.get(f"{url}/events")).status_code == 404
    assert (await env.http.delete(url)).status_code == 404
    assert await env.services.reports.get(owner, sid) is None
    assert (folder / "user-0001.wav").read_bytes() == b"audio"
    assert (folder / "events.jsonl").exists()
    async with async_sessionmaker(engine)() as db:
        row = await db.get(tables.SessionRow, sid)
        assert row is not None
        assert row.deleted_at is not None
        report = await db.scalar(select(tables.ReportRow).where(tables.ReportRow.session_id == sid))
        assert report is not None
        assert report.deleted_at is not None
        assert (
            await db.scalar(
                select(tables.ReportVersionRow).where(
                    tables.ReportVersionRow.report_id == report.id
                )
            )
            is not None
        )
        job_row = await db.get(tables.JobRow, job.id)
        assert job_row is not None
        assert job_row.deleted_at is not None
    for suffix in ("", "/status", "/stream"):
        assert (await env.http.get(f"/api/reports/{sid}{suffix}")).status_code == 404
    assert (await env.http.post(f"/api/reports/{sid}/evaluate")).status_code == 404
    assert (await env.http.get("/api/reports")).json() == []
    assert await env.services.reports.latest_version(owner, sid) is None
    assert await env.services.reports.versions(owner, sid) == []
    await env.services.jobs.complete(job.id)
    await env.services.jobs.fail(job.id, "deleted", retry_in_s=1)
    assert (await env.http.get("/api/sessions/history")).json()["items"] == []
    assert await env.services.jobs.claim(["evaluate_session"], lease_s=10) is None


async def test_delete_report_preserves_versions_and_does_not_reactivate(
    env: Env, engine: AsyncEngine
) -> None:
    created = await _create_session(env)
    sid = uuid.UUID(created["session_id"])
    owner = uuid.UUID(created["user_id"])
    await env.services.sessions.set_status(owner, sid, SessionStatus.ACTIVE)
    await env.services.sessions.set_status(owner, sid, SessionStatus.COMPLETED)
    report = await env.services.reports.get_or_create(owner, sid)
    version = await env.services.reports.add_version(
        owner, sid, prompt_version="p", model="m", body=_report()
    )
    await env.services.reports.set_status(owner, sid, ReportStatus.READY)
    assert not await env.services.reports.delete(uuid.uuid4(), sid)
    assert (await env.http.delete(f"/api/reports/{sid}")).status_code == 204
    assert (await env.http.delete(f"/api/reports/{sid}")).status_code == 404
    assert (await env.http.get(f"/api/reports/{sid}")).status_code == 404
    assert (await env.http.post(f"/api/reports/{sid}/evaluate")).status_code == 404
    assert await env.services.reports.latest_version(owner, sid) is None
    assert await env.services.reports.versions(owner, sid) == []
    assert await env.services.reports.set_status(owner, sid, ReportStatus.READY) is None
    with pytest.raises(KeyError):
        await env.services.reports.add_version(owner, sid, prompt_version="p", model="m", body={})
    assert await env.services.sessions.get(owner, sid) is not None
    history = (await env.http.get("/api/sessions/history")).json()["items"]
    assert len(history) == 1
    assert history[0]["rating"] is None
    async with async_sessionmaker(engine)() as db:
        row = await db.get(tables.ReportRow, report.id)
        assert row is not None
        assert row.deleted_at is not None
        assert await db.get(tables.ReportVersionRow, version.id) is not None


@pytest.mark.parametrize("target", ["sessions", "reports"])
async def test_inactive_interview_or_report_hides_progress_but_preserves_rows(
    env: Env, engine: AsyncEngine, target: str
) -> None:
    created = await _create_session(env)
    sid = uuid.UUID(created["session_id"])
    owner = uuid.UUID(created["user_id"])
    await env.services.reports.get_or_create(owner, sid)
    turn_id, level_id = uuid.uuid4(), uuid.uuid4()
    async with async_sessionmaker(engine).begin() as db:
        db.add(
            tables.TurnRow(
                id=turn_id, session_id=sid, user_id=owner, seq=1, role="user", text="Answer"
            )
        )
        db.add(
            tables.LevelHistoryRow(
                id=level_id,
                session_id=sid,
                user_id=owner,
                kind="language",
                subject="cefr",
                value="B2",
            )
        )
    assert len(await env.services.levels.list_for_user(owner)) == 1
    assert (await env.http.delete(f"/api/{target}/{sid}")).status_code == 204
    assert await env.services.levels.list_for_user(owner) == []
    if target == "sessions":
        assert await env.services.turns.list_for_session(owner, sid) == []
        assert (
            await PostgresSessionRepository(async_sessionmaker(engine)).get_for_agent(sid) is None
        )
        assert await env.services.sessions.list_recent(owner) == []
    async with async_sessionmaker(engine)() as db:
        assert await db.get(tables.TurnRow, turn_id) is not None
        assert await db.get(tables.LevelHistoryRow, level_id) is not None


async def test_account_quota_profile_and_launch(env: Env) -> None:
    from datetime import timedelta
    from unittest.mock import AsyncMock

    from mockint.ports.auth import AuthService

    auth = AsyncMock(spec=AuthService)
    auth.origin = "http://test"
    auth.authenticate.return_value = env.services.user_id
    auth.confirmed_email.return_value = "candidate@example.com"
    services = dataclasses.replace(env.services, auth=auth)
    app = build_app(services, version="test")
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://test",
        headers={"Origin": auth.origin},
    ) as http:
        profile = await http.get("/api/me")
        assert profile.headers["cache-control"] == "no-store"
        assert profile.json()["unlimited"] is False
        assert profile.json()["tier"]["code"] == "free"
        assert profile.json()["quota"]["allowed_max_min"] == 10
        updated = await http.patch("/api/me", json={"language": "ru"})
        assert updated.status_code == 200
        assert updated.json()["language"] == "ru"
        assert updated.headers["cache-control"] == "no-store"
        assert (await http.patch("/api/me", json={"language": "de"})).status_code == 422
        too_long = await http.post("/api/sessions", json={"config": CONFIG})
        assert too_long.status_code == 409
        assert too_long.json()["allowed_max_min"] == 10
        config = {**CONFIG, "duration_min": 10}
        first = await http.post("/api/sessions", json={"config": config})
        second = await http.post("/api/sessions", json={"config": config})
        assert first.status_code == second.status_code == 201
        assert (await http.get("/api/me")).json()["quota"]["used_today_min"] == 0
        sid = second.json()["session_id"]
        token_path = f"/api/sessions/{sid}/token"
        assert (await http.post(token_path)).status_code == 200
        assert (await http.get("/api/me")).json()["quota"]["used_today_min"] == 10
        assert (await http.post(token_path)).status_code == 200
        too_long_now = await http.post("/api/sessions", json={"config": config})
        assert too_long_now.status_code == 409
        assert too_long_now.json()["remaining_today_min"] == 5
        assert (
            await http.post(f"/api/sessions/{first.json()['session_id']}/token")
        ).status_code == 409
        short = await http.post("/api/sessions", json={"config": {**CONFIG, "duration_min": 5}})
        assert short.status_code == 201
        short_token = f"/api/sessions/{short.json()['session_id']}/token"
        assert (await http.post(short_token)).status_code == 200
        assert (
            await http.post(f"/api/sessions/{first.json()['session_id']}/token")
        ).status_code == 429
        denied = await http.post("/api/sessions", json={"config": config})
        assert denied.status_code == 429
        assert denied.json()["remaining_today_min"] == 0
        active = await services.sessions.set_status(
            services.user_id, uuid.UUID(sid), SessionStatus.ACTIVE
        )
        assert active is not None
        assert active.started_at is not None
        await services.sessions.set_status(
            services.user_id,
            uuid.UUID(sid),
            SessionStatus.INTERRUPTED,
            ended_at=active.started_at + timedelta(minutes=2),
        )
        assert (await http.delete(f"/api/sessions/{sid}")).status_code == 204
        assert (await http.get("/api/me")).json()["quota"]["used_today_min"] == 7
        assert (await http.post(token_path)).status_code == 404


@pytest.mark.parametrize("kind", ["admin", "api_key", "open"])
async def test_unlimited_profile_and_session(env: Env, kind: str) -> None:
    from unittest.mock import AsyncMock

    from mockint.ports.auth import AuthService

    auth = AsyncMock(spec=AuthService)
    auth.origin = "http://test"
    auth.authenticate.return_value = env.services.user_id
    auth.confirmed_email.return_value = "admin@example.com"
    services = dataclasses.replace(
        env.services,
        auth=auth if kind != "open" else None,
        api_key="key" if kind == "api_key" else "",
        admin_emails=frozenset({"admin@example.com"}),
    )
    app = build_app(services, version="test")
    headers = {"X-API-Key": "key"} if kind == "api_key" else {"Origin": "http://test"}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://test", headers=headers
    ) as http:
        me = await http.get("/api/me")
        assert me.status_code == 200
        assert me.json()["unlimited"] is True
        assert me.json()["quota"] is None
        assert me.json()["tier"] is None
        assert (await http.patch("/api/me", json={"language": "en"})).status_code == (
            200 if kind == "admin" else 403
        )
        response = await http.post("/api/sessions", json={"config": {**CONFIG, "duration_min": 60}})
        assert response.status_code == 201
        assert (
            await http.post(f"/api/sessions/{response.json()['session_id']}/token")
        ).status_code == 200


async def test_disconnect_finalization_uses_disconnect_instead_of_late_end(
    env: Env, migrated_url: str
) -> None:
    from datetime import timedelta

    from mockint.domain.events import (
        ConnectionEvent,
        ConnectionPayload,
        SessionEndedEvent,
        SessionEndedPayload,
    )

    created = await _create_session(env)
    sid, uid = uuid.UUID(created["session_id"]), env.services.user_id
    active = await env.services.sessions.set_status(uid, sid, SessionStatus.ACTIVE)
    assert active is not None
    assert active.started_at is not None
    disconnected = active.started_at + timedelta(minutes=2)
    envelope = {"session_id": sid, "ts": disconnected, "offset_ms": 120000}
    await env.services.events.append(
        ConnectionEvent(
            id=uuid.uuid4(), seq=0, **envelope, payload=ConnectionPayload(state="disconnected")
        )
    )
    envelope["ts"] = disconnected + timedelta(minutes=5)
    await env.services.events.append(
        SessionEndedEvent(
            id=uuid.uuid4(), seq=1, **envelope, payload=SessionEndedPayload(reason="disconnect")
        )
    )
    await finalize_session(
        sid,
        uid,
        "disconnect",
        Settings(_env_file=None, database_url=migrated_url, blob_root=env.blob_root),
    )
    done = await env.services.sessions.get(uid, sid)
    assert done is not None
    assert done.ended_at == disconnected
