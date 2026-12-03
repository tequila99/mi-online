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
from mockint.mcp.context import principal_context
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
}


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
    for key in ("interview_id", "interview", "cursor"):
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
        apps: dict[str, ASGIApp] | None = None,
    ) -> None:
        self.app = app
        self.apps = apps or {"user": app, "admin": app}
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
                if self.admin_access is None or not await self.admin_access.is_admin(
                    principal.user_id
                ):
                    principal = replace(
                        principal, scopes=tuple(s for s in principal.scopes if s != "admin")
                    )
                else:
                    role = "admin"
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
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    message["headers"] = [
                        *message.get("headers", []),
                        (b"cache-control", b"no-store"),
                    ]
                await send(message)

            context_token = principal_context.set(principal)
            try:
                await self.apps[role](scope, replay, send_with_status)
            finally:
                principal_context.reset(context_token)
        except ClientDisconnect:
            status = 499
        finally:
            client = request.headers.get("user-agent", "-")[:64]
            if "mki_pat_" in client.casefold():
                client = "[redacted]"
            outcome = {401: "denied", 429: "rate_limited"}.get(
                status, "ok" if status < 400 else "error"
            )
            _LOG.info(
                "mcp_call role=%s outcome=%s status=%d user_id=%s token=%s "
                "client=%r method=%s name=%s "
                "args=%s ids=%s duration_ms=%d ip=%s",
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
                int((monotonic() - start) * 1000),
                ip,
            )
