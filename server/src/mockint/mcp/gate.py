import contextlib
import json
import logging
from dataclasses import replace
from time import monotonic
from uuid import UUID

from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mockint.application.personal_tokens import PersonalTokenService
from mockint.application.rate_limit import FixedWindowLimiter
from mockint.mcp.context import RequestState, principal_context, request_context
from mockint.ports.admin import AdminAccess
from mockint.ports.personal_tokens import TokenRejected

_LOG = logging.getLogger("mockint.mcp.audit")
_METHODS = {"initialize", "ping", "tools/list", "tools/call", "prompts/list", "prompts/get"}
_NAMES = {
    "get_profile",
    "list_interviews",
    "get_interview",
    "get_report",
    "get_transcript",
    "get_level_history",
    "review_interview",
    "my_progress",
    "prep_plan",
    "admin_list_users",
    "admin_get_user",
    "admin_list_user_interviews",
    "admin_get_interview",
    "admin_get_report",
    "admin_get_transcript",
    "admin_get_diagnostics",
    "admin_list_tiers",
    "admin_list_audit",
    "admin_preview_block_user",
    "admin_block_user",
    "admin_unblock_user",
    "admin_preview_set_user_tier",
    "admin_set_user_tier",
    "admin_preview_update_tier",
    "admin_update_tier",
}
_ARGUMENTS = {
    "interview_id",
    "interview",
    "cursor",
    "query",
    "limit",
    "from_seq",
    "kind",
    "since",
    "goal",
    "deadline",
    "period",
    "user_id",
    "blocks_cursor",
    "include_text",
    "include_windows",
    "target_type",
    "target_id",
    "tier_code",
    "code",
    "duration_days",
    "until",
    "confirmation",
    "daily_minutes",
    "max_session_minutes",
    "internal_note",
    "public_reason",
    "note",
}
# Enough for any regular JSON-RPC reply; a larger one is logged as "unknown", never "ok".
_MAX_AUDITED_RESPONSE = 1 << 20


def _audit_fields(body: bytearray) -> tuple[str, str, list[str], list[UUID]]:
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        return "-", "-", [], []
    if not isinstance(payload, dict):
        return "-", "-", [], []
    method = payload.get("method")
    params = payload.get("params")
    params = params if isinstance(params, dict) else {}
    name = params.get("name")
    arguments = params.get("arguments")
    arguments = arguments if isinstance(arguments, dict) else {}
    keys = sorted(_ARGUMENTS.intersection(arguments))
    ids = []
    for key in ("interview_id", "interview", "cursor", "user_id"):
        value = arguments.get(key)
        if isinstance(value, str) and len(value) == 36:
            with contextlib.suppress(ValueError):
                ids.append(UUID(value))
    return (
        method if isinstance(method, str) and method in _METHODS else "-",
        name if isinstance(name, str) and name in _NAMES else "-",
        keys,
        ids,
    )


def _rpc_outcome(body: bytes | None) -> str:
    """A tool error and a JSON-RPC error both arrive with HTTP 200."""
    try:
        payload = json.loads(body) if body is not None else None
    except (ValueError, RecursionError):
        payload = None
    if not isinstance(payload, dict):
        return "unknown"
    result = payload.get("result")
    if "error" in payload or (isinstance(result, dict) and result.get("isError") is True):
        return "error"
    return "ok" if isinstance(result, dict) else "unknown"


class McpGate:
    def __init__(
        self,
        app: ASGIApp,
        tokens: PersonalTokenService,
        *,
        ip_limit: int,
        failure_limit: int,
        token_limit: int,
        max_body: int,
        admin_access: AdminAccess | None = None,
        admin_app: ASGIApp | None = None,
    ) -> None:
        self.apps = {"user": app} if admin_app is None else {"user": app, "admin": admin_app}
        self.admin_access = admin_access
        self.tokens = tokens
        self.ip = FixedWindowLimiter(ip_limit)
        self.failures = FixedWindowLimiter(failure_limit)
        self.per_token = FixedWindowLimiter(token_limit)
        self.max_body = max_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        ip = request.client.host if request.client else "unknown"
        start = monotonic()
        status = 500
        method, name = "-", "-"
        args: list[str] = []
        ids: list[UUID] = []
        user_id: UUID | str = "-"
        prefix = "-"
        role = "user"
        state = RequestState()
        response = bytearray()
        overflow = False

        async def reject(code: int, message: str, **headers: str) -> None:
            nonlocal status
            status = code
            await JSONResponse(
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": message}},
                status_code=code,
                headers=headers,
            )(scope, receive, send)

        try:
            retry = self.ip.check(ip) or self.failures.blocked(ip)
            if retry:
                await reject(429, "Too many requests", **{"Retry-After": str(retry)})
                return
            scheme, _, raw = request.headers.get("authorization", "").partition(" ")
            if scheme.casefold() != "bearer" or not raw:
                await reject(401, "Authentication required", **{"WWW-Authenticate": "Bearer"})
                return
            try:
                principal = await self.tokens.verify(raw)
            except TokenRejected:
                self.failures.check(ip)
                await reject(
                    401,
                    "Authentication required",
                    **{"WWW-Authenticate": 'Bearer error="invalid_token"'},
                )
                return
            if "admin" in principal.scopes:
                if (
                    "admin" in self.apps
                    and self.admin_access is not None
                    and await self.admin_access.is_admin(principal.user_id)
                ):
                    role = "admin"
                else:
                    principal = replace(
                        principal, scopes=tuple(s for s in principal.scopes if s != "admin")
                    )
            user_id, prefix = principal.user_id, principal.display_prefix
            retry = self.per_token.check(str(principal.token_id))
            if retry:
                await reject(429, "Too many requests", **{"Retry-After": str(retry)})
                return

            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > self.max_body:
                    await reject(413, "Request body too large")
                    return
                body.extend(chunk)
            method, name, args, ids = _audit_fields(body)
            replayed = False

            async def replay() -> Message:
                nonlocal replayed
                if replayed:
                    return await receive()
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            async def send_with_status(message: Message) -> None:
                nonlocal status, overflow
                if message["type"] == "http.response.start":
                    status = message["status"]
                    message["headers"] = [
                        *message.get("headers", []),
                        (b"cache-control", b"no-store"),
                    ]
                elif message["type"] == "http.response.body" and not overflow:
                    chunk = message.get("body", b"")
                    overflow = len(response) + len(chunk) > _MAX_AUDITED_RESPONSE
                    response.extend(b"" if overflow else chunk)
                await send(message)

            principal_token = principal_context.set(principal)
            # One mutable state per request: the SDK's child tasks see the same object.
            state_token = request_context.set(state)
            try:
                await self.apps[role](scope, replay, send_with_status)
            finally:
                request_context.reset(state_token)
                principal_context.reset(principal_token)
        except ClientDisconnect:
            status = 499
        finally:
            client = request.headers.get("user-agent", "-")[:64]
            if "mki_pat_" in client.casefold():
                client = "[redacted]"
            outcome = {401: "denied", 429: "rate_limited"}.get(
                status, "ok" if status < 400 else "error"
            )
            if status == 200:
                outcome = _rpc_outcome(None if overflow else bytes(response))
            _LOG.info(
                "mcp_call role=%s outcome=%s status=%d user_id=%s token=%s "
                "client=%r method=%s name=%s "
                "args=%s ids=%s target_user=%s duration_ms=%d ip=%s",
                role,
                outcome,
                status,
                user_id,
                prefix,
                client,
                method,
                name,
                args,
                ids,
                state.target_user or "-",
                int((monotonic() - start) * 1000),
                ip,
            )
