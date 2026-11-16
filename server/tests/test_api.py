from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mockint import __version__
from mockint.bootstrap.api_app import create_app
from mockint.config import Settings


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, blob_root=tmp_path)))


def test_health(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_stub_returns_501(client: TestClient) -> None:
    resp = client.get("/api/reports")
    assert resp.status_code == 501
    assert "detail" in resp.json()


def test_stub_validates_input_before_501(client: TestClient) -> None:
    resp = client.post("/api/sessions", json={"config": {"scope": []}})
    assert resp.status_code == 422


def _openapi(client: TestClient) -> dict[str, Any]:
    spec: dict[str, Any] = client.get("/openapi.json").json()
    return spec


def test_openapi_has_mvp_contract(client: TestClient) -> None:
    spec = _openapi(client)
    schemas = spec["components"]["schemas"]
    for name in ("Report", "SessionConfig", "SessionCreated", "LiveKitToken", "UserTurnEvent"):
        assert name in schemas
    assert not [n for n in schemas if n.endswith(("-Input", "-Output"))]
    for path in ("/api/sessions", "/api/cv", "/api/reports", "/api/reports/{session_id}"):
        assert path in spec["paths"]


def test_openapi_session_event_is_discriminated(client: TestClient) -> None:
    spec = _openapi(client)
    items = spec["paths"]["/api/sessions/{session_id}/events"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]["items"]
    assert items["discriminator"]["propertyName"] == "type"
    mapping = items["discriminator"]["mapping"]
    assert mapping["user_turn"].endswith("/UserTurnEvent")
    assert "unknown" not in mapping
