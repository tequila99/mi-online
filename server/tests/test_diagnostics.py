import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.bootstrap.api_app import create_app
from mockint.config import Settings
from mockint.domain.session import SessionConfig

NOTISEND_URL = "https://api.notisend.ru/v1/email/messages"
ORIGIN = "http://localhost:9000"
FIXTURE = Path(__file__).parent / "fixtures" / "session_events.jsonl"
CONFIG = SessionConfig(
    scope=["postgres"], tech_level="senior", language_level="B2", duration_min=15
).snapshot()
PASSWORD = "candidate-passphrase"


def _app(engine: AsyncEngine, tmp_path: Path, *, admins: str, api_key: str = "") -> Any:
    return create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr("jwt-test-signing-secret-at-least-32-bytes"),
            app_url=ORIGIN,
            notisend_api_key=SecretStr("test-api-key"),
            from_email="no-reply@example.com",
            auth_allowed_emails="admin@example.com,user@example.com",
            admin_emails=admins,
            api_key=SecretStr(api_key),
        )
    )


async def _sign_in(
    app: Any, mails: list[dict[str, Any]], email: str
) -> tuple[httpx2.AsyncClient, UUID]:
    client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN)
    origin = {"Origin": ORIGIN}
    credentials = {"email": email, "password": PASSWORD}
    assert (
        await client.post("/api/auth/register", headers=origin, json=credentials)
    ).status_code == 202
    link = mails[-1]["json"]["text"].strip().splitlines()[-1]
    token = link.split("token=")[1]
    await client.post("/api/auth/confirm", headers=origin, json={"token": token})
    assert (
        await client.post("/api/auth/login", headers=origin, json=credentials)
    ).status_code == 204
    identity = (await client.get("/api/auth/session")).json()
    return client, UUID(str(identity["user_id"]))


async def _seed(app: Any, owner: UUID, *, write_log: bool = True) -> UUID:
    services = app.state.services
    record = await services.sessions.create(owner, CONFIG)
    if write_log:
        path = services.events.path(record.id)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
        for line in lines:
            line["session_id"] = str(record.id)
        path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return UUID(str(record.id))


@pytest.fixture
def mails(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    original_post = httpx2.AsyncClient.post

    async def mock_post(client: httpx2.AsyncClient, url: str, **kwargs: Any) -> httpx2.Response:
        if url != NOTISEND_URL:
            return await original_post(client, url, **kwargs)
        sent.append(kwargs)
        return httpx2.Response(201, request=httpx2.Request("POST", url))

    monkeypatch.setattr(httpx2.AsyncClient, "post", mock_post)
    return sent


async def test_admin_downloads_any_interview_and_others_are_refused(
    engine: AsyncEngine, tmp_path: Path, mails: list[dict[str, Any]]
) -> None:
    app = _app(engine, tmp_path, admins=" Admin@Example.com ,")
    admin, _ = await _sign_in(app, mails, "admin@example.com")
    user, user_id = await _sign_in(app, mails, "user@example.com")
    session_id = await _seed(app, user_id)
    url = f"/api/sessions/{session_id}/diagnostics"

    assert (await user.get(url)).status_code == 403
    assert (await user.get(url, params={"include_transcript": "true"})).status_code == 403
    assert (await user.get("/api/auth/session")).json()["diagnostics"] is False
    guest = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN)
    assert (await guest.get(url)).status_code == 403
    assert (await admin.get("/api/auth/session")).json()["diagnostics"] is True

    # The admin is not the owner, and the ordinary report API still refuses them.
    assert (await admin.get(f"/api/reports/{session_id}")).status_code == 404

    response = await admin.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="diagnostics-{session_id}.json"'
    )
    body = response.json()
    assert body["version"] == 2
    assert body["playback"] is None
    assert body["session_id"] == str(session_id)
    assert body["log_status"] == "complete"
    assert body["transcript"] is None
    assert body["config"]["scope_size"] == 2
    assert [e["seq"] for e in body["events"]] == list(range(9))
    metrics = next(e for e in body["events"] if e["type"] == "metrics")
    assert metrics["turn_seq"] == 3
    assert metrics["latency"] == {
        "end_of_turn_ms": 450,
        "stt_ms": 180,
        "llm_ttft_ms": 420,
        "tts_ttfb_ms": 210,
        "total_ms": 1260,
    }
    error = next(e for e in body["events"] if e["type"] == "error")
    assert (error["error_component"], error["error_code"]) == ("tts", "timeout")
    assert next(e for e in body["events"] if e["seq"] == 7)["type"] == "unknown"
    raw = response.text
    for leaked in ("Thanks for joining", "retried", "audio_key", "nervous", "postgres"):
        assert leaked not in raw

    full = await admin.get(url, params={"include_transcript": "true"})
    assert full.headers["content-disposition"].endswith(f'{session_id}-transcript.json"')
    transcript = full.json()["transcript"]
    assert [(t["seq"], t["role"]) for t in transcript] == [(2, "agent"), (3, "user")]
    assert transcript[0]["text"].startswith("Hi! Thanks")


async def test_diagnostics_tolerates_missing_and_broken_logs(
    engine: AsyncEngine, tmp_path: Path, mails: list[dict[str, Any]]
) -> None:
    app = _app(engine, tmp_path, admins="admin@example.com")
    admin, admin_id = await _sign_in(app, mails, "admin@example.com")
    empty = await _seed(app, admin_id, write_log=False)
    body = (await admin.get(f"/api/sessions/{empty}/diagnostics")).json()
    assert (body["log_status"], body["events"]) == ("empty", [])

    broken = await _seed(app, admin_id, write_log=False)
    path = app.state.services.events.path(broken)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"not": "an event"}\n{"type": "stage_changed"}\n')
    body = (await admin.get(f"/api/sessions/{broken}/diagnostics")).json()
    assert (body["log_status"], body["events"]) == ("unreadable", [])

    truncated = await _seed(app, admin_id)
    lines = app.state.services.events.path(truncated).read_text().splitlines(keepends=True)
    app.state.services.events.path(truncated).write_text("".join(lines[:5]))
    body = (await admin.get(f"/api/sessions/{truncated}/diagnostics")).json()
    assert body["log_status"] == "incomplete"
    assert len(body["events"]) == 5

    missing = "00000000-0000-4000-8000-0000000000ff"
    assert (await admin.get(f"/api/sessions/{missing}/diagnostics")).status_code == 404
    await app.state.services.sessions.delete(admin_id, empty)
    assert (await admin.get(f"/api/sessions/{empty}/diagnostics")).status_code == 404


async def test_shared_key_open_mode_and_empty_list_grant_nothing(
    engine: AsyncEngine, tmp_path: Path, mails: list[dict[str, Any]]
) -> None:
    app = _app(engine, tmp_path, admins="admin@example.com", api_key="shared-secret")
    _, user_id = await _sign_in(app, mails, "user@example.com")
    session_id = await _seed(app, user_id)
    url = f"/api/sessions/{session_id}/diagnostics"
    keyed = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN)
    assert (await keyed.get(url, headers={"X-API-Key": "shared-secret"})).status_code == 403

    # Revocation: the same account is no longer an admin once the list is empty at startup.
    restarted = _app(engine, tmp_path, admins="")
    client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=restarted), base_url=ORIGIN)
    await client.post(
        "/api/auth/login",
        headers={"Origin": ORIGIN},
        json={"email": "user@example.com", "password": PASSWORD},
    )
    assert (await client.get(url)).status_code == 403

    open_app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            allow_unauthenticated=True,
            admin_emails="admin@example.com",
        )
    )
    local = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=open_app), base_url=ORIGIN)
    assert (await local.get(url)).status_code == 403


async def test_playback_summary_windows_and_public_events_are_separate(
    engine: AsyncEngine, tmp_path: Path, mails: list[dict[str, Any]]
) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from mockint.application.diagnostics import load_diagnostics
    from mockint.domain.events import parse_event
    from mockint.mcp.dto_admin import AdminDiagnostics, retype

    app = _app(engine, tmp_path, admins="admin@example.com")
    admin, owner = await _sign_in(app, mails, "admin@example.com")
    user, _ = await _sign_in(app, mails, "user@example.com")
    session_id = await _seed(app, owner)
    log = app.state.services.events
    entries: list[tuple[str, dict[str, Any]]] = [
        ("client_ready", {"waited_ms": 1234, "outcome": "ready", "audio": "running"}),
        ("interview_closing", {"trigger": "proactive"}),
        (
            "tts_reply",
            {
                "chunks": 2,
                "chars": 100,
                "audio_ms": 3000,
                "first_audio_ms_max": 200,
                "total_ms_max": 500,
                "interrupted": True,
            },
        ),
        (
            "tts_reply",
            {
                "chunks": 1,
                "chars": 40,
                "audio_ms": 1000,
                "first_audio_ms_max": 400,
                "total_ms_max": 600,
            },
        ),
        ("interruption", {"resumed": True}),
        ("interruption", {"resumed": False}),
        (
            "playback_stats",
            {
                "packets_received": 90,
                "packets_lost": 10,
                "samples_received": 1000,
                "concealed_samples": 50,
                "jitter_ms": 20,
                "audio_context": "suspended",
                "can_playback": False,
                "secret": "must never escape",
            },
        ),
        (
            "playback_stats",
            {
                "packets_received": 10,
                "packets_lost": 0,
                "samples_received": 1000,
                "concealed_samples": 0,
                "jitter_ms": 5,
            },
        ),
        ("playback_stats", {}),
    ]
    for seq, (kind, payload) in enumerate(entries, start=10):
        await log.append(
            parse_event(
                {
                    "id": str(uuid4()),
                    "session_id": str(session_id),
                    "seq": seq,
                    "ts": datetime.now(UTC).isoformat(),
                    "offset_ms": seq * 100,
                    "type": kind,
                    "payload": payload,
                }
            )
        )
    url = f"/api/sessions/{session_id}/diagnostics"
    try:
        body = (await admin.get(url)).json()
        playback = body["playback"]
        assert body["version"] == 2
        assert playback["ready"]["waited_ms"] == 1234
        assert playback["closing"]["trigger"] == "proactive"
        assert playback["tts"] == {
            "replies": 2,
            "first_audio_ms_p50": 200,
            "first_audio_ms_p95": 400,
            "audio_ms": 4000,
            "interrupted": 1,
        }
        assert playback["interruptions"] == {"count": 2, "resumed": 1}
        assert playback["client"]["packet_loss_pct"] == pytest.approx(100 / 11)
        assert playback["client"]["concealed_pct"] == 2.5
        assert playback["client"]["jitter_ms_max"] == 20
        assert playback["client"]["audio_context_not_running"] == 1
        assert playback["client"]["cannot_playback"] == 1
        assert playback["windows"] is None
        expanded = (await admin.get(url, params={"include_playback_windows": "true"})).json()
        assert len(expanded["playback"]["windows"]) == 3
        assert "secret" not in json.dumps(expanded)
        assert not {kind for kind, _ in entries} & {e["type"] for e in body["events"]}
        public = (await admin.get(f"/api/sessions/{session_id}/events")).json()
        assert not {kind for kind, _ in entries} & {e["type"] for e in public}
        assert (await user.get(url, params={"include_playback_windows": "true"})).status_code == 403
        record = await app.state.services.sessions.get_any(session_id)
        document = await load_diagnostics(
            record,
            log,
            app.state.services.reports,
            include_transcript=False,
            include_playback_windows=True,
        )
        assert retype(AdminDiagnostics, document).playback == document.playback
    finally:
        await admin.aclose()
        await user.aclose()
