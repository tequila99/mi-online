from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from mockint.bootstrap.api_app import create_app
from mockint.config import Settings

NOTISEND_URL = "https://api.notisend.ru/v1/email/messages"


@pytest.mark.parametrize(
    "public_origin", ["http://localhost:9000", "https://interviews.example.com"]
)
async def test_email_confirmation_and_cookie_session(
    engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, public_origin: str
) -> None:
    requests: list[dict[str, Any]] = []
    original_post = httpx2.AsyncClient.post

    async def mock_post(client: httpx2.AsyncClient, url: str, **kwargs: Any) -> httpx2.Response:
        if url != NOTISEND_URL:
            return await original_post(client, url, **kwargs)
        requests.append(kwargs)
        code = 422 if kwargs["json"]["to"] == "rejected@example.com" else 201
        return httpx2.Response(code, request=httpx2.Request("POST", url))

    monkeypatch.setattr(httpx2.AsyncClient, "post", mock_post)
    app = create_app(
        Settings(
            _env_file=None,
            database_url=engine.url.render_as_string(hide_password=False),
            blob_root=tmp_path,
            auth_jwt_secret=SecretStr("jwt-test-signing-secret-at-least-32-bytes"),
            app_url=public_origin,
            notisend_api_key=SecretStr("test-api-key"),
            from_email="no-reply@example.com",
            auth_allowed_emails="candidate@example.com,rejected@example.com,unknown@example.com",
        )
    )
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url=public_origin) as client:
        email = "candidate@example.com"
        credentials = {"email": email, "password": "candidate-passphrase"}
        auth = "/api/auth"
        origin = {"Origin": public_origin}
        assert (await client.get("/api/reports")).status_code == 401
        assert (await client.post(f"{auth}/register", json=credentials)).status_code == 403
        assert (
            await client.post(f"{auth}/register", headers=origin, json=credentials)
        ).status_code == 202
        assert (
            await client.post(f"{auth}/login", headers=origin, json=credentials)
        ).status_code == 403
        (request,) = requests
        assert request["headers"] == {"Authorization": "Bearer test-api-key"}
        message = request["json"]
        assert message["to"] == email
        assert message["from_email"] == "no-reply@example.com"
        link = message["text"].strip().splitlines()[-1]
        prefix = f"{public_origin}/#/confirm?token="
        assert link.startswith(prefix)
        assert f'href="{link}"' in message["html"]
        failed = await client.post(
            f"{auth}/register",
            headers=origin,
            json={**credentials, "email": "rejected@example.com"},
        )
        assert failed.status_code == 503
        confirmation = {"token": link.removeprefix(prefix)}
        assert (
            await client.post(f"{auth}/confirm", headers=origin, json=confirmation)
        ).status_code == 204
        assert (
            await client.post(f"{auth}/confirm", headers=origin, json=confirmation)
        ).status_code == 400

        logged_in = await client.post(f"{auth}/login", headers=origin, json=credentials)
        assert logged_in.status_code == 204
        assert all(
            "HttpOnly" in cookie and ("Secure" in cookie) == public_origin.startswith("https:")
            for cookie in logged_in.headers.get_list("set-cookie")
        )
        first_refresh = client.cookies.get("mockint_refresh")
        assert (await client.get("/api/reports")).status_code == 200
        assert (await client.post("/api/sessions", json={})).status_code == 403
        assert (await client.post(f"{auth}/refresh", headers=origin)).status_code == 204
        assert first_refresh != client.cookies.get("mockint_refresh")

        async with httpx2.AsyncClient(transport=transport, base_url=public_origin) as replay:
            assert (
                await replay.post(
                    f"{auth}/refresh",
                    headers={**origin, "Cookie": f"mockint_refresh={first_refresh}"},
                )
            ).status_code == 401
            access = client.cookies.get("mockint_access")
            assert (await client.post(f"{auth}/logout", headers=origin)).status_code == 204
            assert (
                await replay.get("/api/reports", headers={"Cookie": f"mockint_access={access}"})
            ).status_code == 401

        assert (
            await client.post(
                f"{auth}/forgot-password", headers=origin, json={"email": "unknown@example.com"}
            )
        ).status_code == 404
        assert (
            await client.post(f"{auth}/login", headers=origin, json=credentials)
        ).status_code == 204
        assert (
            await client.post(f"{auth}/forgot-password", headers=origin, json={"email": email})
        ).status_code == 202
        reset_link = requests[-1]["json"]["text"].strip().splitlines()[-1]
        reset_prefix = f"{public_origin}/#/reset-password?token="
        assert reset_link.startswith(reset_prefix)
        new_password = "replacement-passphrase"
        payload = {
            "token": reset_link.removeprefix(reset_prefix),
            "password": new_password,
            "confirmation": new_password,
        }
        assert (
            await client.post(
                f"{auth}/reset-password",
                headers=origin,
                json={**payload, "confirmation": "different-passphrase"},
            )
        ).status_code == 422
        assert (
            await client.post(f"{auth}/reset-password", headers=origin, json=payload)
        ).status_code == 204
        assert (await client.get(f"{auth}/session")).status_code == 401
        assert (await client.post(f"{auth}/refresh", headers=origin)).status_code == 401
        assert (
            await client.post(f"{auth}/reset-password", headers=origin, json=payload)
        ).status_code == 400
        assert (
            await client.post(f"{auth}/login", headers=origin, json=credentials)
        ).status_code == 401
        assert (
            await client.post(
                f"{auth}/login", headers=origin, json={**credentials, "password": new_password}
            )
        ).status_code == 204


async def test_access_list_limits_registration_login_and_refresh(
    engine: AsyncEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests: list[dict[str, Any]] = []
    original_post = httpx2.AsyncClient.post

    async def mock_post(client: httpx2.AsyncClient, url: str, **kwargs: Any) -> httpx2.Response:
        if url != NOTISEND_URL:
            return await original_post(client, url, **kwargs)
        requests.append(kwargs)
        return httpx2.Response(201, request=httpx2.Request("POST", url))

    monkeypatch.setattr(httpx2.AsyncClient, "post", mock_post)
    origin_url = "http://localhost:9000"

    def app_with(allowed: str) -> Any:
        return create_app(
            Settings(
                _env_file=None,
                database_url=engine.url.render_as_string(hide_password=False),
                blob_root=tmp_path,
                auth_jwt_secret=SecretStr("jwt-test-signing-secret-at-least-32-bytes"),
                app_url=origin_url,
                notisend_api_key=SecretStr("test-api-key"),
                from_email="no-reply@example.com",
                auth_allowed_emails=allowed,
            )
        )

    auth = "/api/auth"
    origin = {"Origin": origin_url}
    credentials = {"email": "Candidate@Example.com", "password": "candidate-passphrase"}
    stranger = {"email": "stranger@example.com", "password": "stranger-passphrase"}
    transport = httpx2.ASGITransport(app=app_with(" candidate@example.com , other@example.com,"))
    async with httpx2.AsyncClient(transport=transport, base_url=origin_url) as client:
        denied = await client.post(f"{auth}/register", headers=origin, json=stranger)
        assert denied.status_code == 403
        assert denied.json() == {"detail": "Email is not on the access list"}
        assert (
            await client.post(f"{auth}/login", headers=origin, json=stranger)
        ).status_code == 403
        assert (
            await client.post(
                f"{auth}/forgot-password", headers=origin, json={"email": stranger["email"]}
            )
        ).status_code == 403
        assert requests == []

        assert (
            await client.post(f"{auth}/register", headers=origin, json=credentials)
        ).status_code == 202
        link = requests[-1]["json"]["text"].strip().splitlines()[-1]
        token = link.removeprefix(f"{origin_url}/#/confirm?token=")
        assert (
            await client.post(f"{auth}/confirm", headers=origin, json={"token": token})
        ).status_code == 204
        assert (
            await client.post(f"{auth}/login", headers=origin, json=credentials)
        ).status_code == 204
        refresh = client.cookies.get("mockint_refresh")

    # The email is removed from the list: the session ends at refresh and login is refused.
    # An empty list closes the sign-in for everyone.
    for allowed in ("other@example.com", ""):
        transport = httpx2.ASGITransport(app=app_with(allowed))
        async with httpx2.AsyncClient(transport=transport, base_url=origin_url) as client:
            assert (
                await client.post(
                    f"{auth}/refresh", headers={**origin, "Cookie": f"mockint_refresh={refresh}"}
                )
            ).status_code == 401
            assert (
                await client.post(f"{auth}/login", headers=origin, json=credentials)
            ).status_code == 403
