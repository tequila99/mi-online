import base64
import json
import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx2
import pytest
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from mockint.application.admin_service import AdminInputError, AdminService
from mockint.application.cursors import InvalidCursorError, decode_cursor, encode_cursor, page
from mockint.application.personal_tokens import PersonalTokenService
from mockint.mcp import gate as gate_module
from mockint.mcp.gate import McpGate
from mockint.ports.personal_tokens import TokenPrincipal

AT = datetime(2026, 12, 3, 12, tzinfo=UTC)


def _raw(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def test_cursor_round_trip_and_binding() -> None:
    keyset = (AT, uuid4())
    cursor = encode_cursor(keyset, "users", "query")
    assert decode_cursor(cursor, "users", "query") == keyset
    assert decode_cursor(None, "users") is None
    assert "query" not in base64.urlsafe_b64decode(cursor).decode()
    fingerprint = base64.urlsafe_b64decode(cursor).decode().rsplit("|", 1)[1]
    naive = _raw(f"2026-12-03T12:00:00|{keyset[1]}|{fingerprint}")
    for bad, scope in (
        (cursor, ("users", "other")),  # another filter
        (cursor, ("blocks", "query")),  # another listing
        ("x" * 257, ("users", "query")),
        ("not base64!", ("users", "query")),
        (_raw("a|b"), ("users", "query")),
        (_raw(f"{AT.isoformat()}|not-a-uuid|{fingerprint}"), ("users", "query")),
        (naive, ("users", "query")),
        (base64.urlsafe_b64encode(b"\xff\xfe").decode(), ("users", "query")),
    ):
        with pytest.raises(InvalidCursorError):
            decode_cursor(bad, *scope)


def test_page_splits_limit_plus_one() -> None:
    rows = [(AT, uuid4()) for _ in range(3)]
    assert page(rows[:2], 2, lambda r: r) == (rows[:2], None)
    items, cursor = page(rows, 2, lambda r: r, "s")
    assert items == rows[:2]
    assert decode_cursor(cursor, "s") == rows[1]


def _service(**repositories: Any) -> AdminService:
    defaults: dict[str, Any] = {
        name: AsyncMock()
        for name in (
            "users",
            "sessions",
            "sessions_repo",
            "reports",
            "events",
            "blocks",
            "audit",
            "tiers",
        )
    }
    return AdminService(**(defaults | repositories), clock=lambda: AT)


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda s: s.list_users(query=" ab "), "3 to 64"),
        (lambda s: s.list_users(query="x" * 65), "3 to 64"),
        (lambda s: s.list_users(limit=0), "limit"),
        (lambda s: s.audit(limit=51), "limit"),
        (lambda s: s.audit(since=datetime(2026, 1, 1)), "time zone"),  # noqa: DTZ001
        (lambda s: s.audit(target_type="user", target_id="not-a-uuid"), "user UUID"),
    ],
)
async def test_input_errors_do_not_echo_input(call: Any, message: str) -> None:
    with pytest.raises(AdminInputError, match=message) as error:
        await call(_service())
    assert "xxx" not in str(error.value)


async def test_audit_user_id_is_normalized() -> None:
    user = uuid4()
    audit = AsyncMock()
    audit.list.return_value = []
    await _service(audit=audit).audit(target_type="user", target_id=user.hex.upper())
    assert audit.list.await_args.kwargs["target_id"] == str(user)


async def test_block_history_cursor_belongs_to_its_user() -> None:
    user, other = uuid4(), uuid4()
    blocks = AsyncMock()
    cursor = encode_cursor((AT, uuid4()), "blocks", user)
    with pytest.raises(InvalidCursorError):
        await _service(blocks=blocks).user_card(other, blocks_cursor=cursor)
    blocks.history.assert_not_awaited()


async def test_rpc_outcome_never_reports_ok_on_doubt(caplog: pytest.LogCaptureFixture) -> None:
    principal = TokenPrincipal(uuid4(), uuid4(), ("read",), "prefix")
    tokens = AsyncMock(spec=PersonalTokenService)
    tokens.verify.return_value = principal
    replies: list[Response] = []

    async def application(scope: Scope, receive: Receive, send: Send) -> None:
        await replies.pop(0)(scope, receive, send)

    gate = McpGate(
        application, tokens, ip_limit=100, failure_limit=100, token_limit=100, max_body=1024
    )
    big = "x" * (gate_module._MAX_AUDITED_RESPONSE + 1)
    cases: list[tuple[Response, str]] = [
        (JSONResponse({"jsonrpc": "2.0", "id": 1, "result": {"isError": False}}), "ok"),
        (JSONResponse({"jsonrpc": "2.0", "id": 1, "result": {"isError": True}}), "error"),
        (JSONResponse({"jsonrpc": "2.0", "id": 1, "error": {"code": -1}}), "error"),
        (JSONResponse({"jsonrpc": "2.0", "id": 1, "result": {"text": big}}), "unknown"),
        (Response(b"{broken", media_type="application/json"), "unknown"),
        (JSONResponse([1, 2]), "unknown"),
        (Response(status_code=202), "ok"),
    ]
    replies.extend(reply for reply, _ in cases)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=gate),
        base_url="http://testserver",
        headers={"Authorization": "Bearer test"},
    ) as client:
        with caplog.at_level(logging.INFO, logger="mockint.mcp.audit"):
            for _ in cases:
                await client.post("/mcp", content=json.dumps({"method": "tools/call"}))
    outcomes = [r.getMessage().split("outcome=")[1].split()[0] for r in caplog.records]
    assert outcomes == [expected for _, expected in cases]
