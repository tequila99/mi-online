import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

from mockint.api.deps import PrincipalDep, ServicesDep
from mockint.api.rate_limit import enforce
from mockint.application.personal_tokens import PersonalTokenService
from mockint.ports.notifications import BotBlocked, BotUnavailable, NotTelegramAccount, UserNotifier
from mockint.ports.personal_tokens import PersonalTokenRecord, TokenLimitReached

router = APIRouter(prefix="/tokens", tags=["tokens"])
ADMIN_TOKEN_TTL_DAYS = 30


class TokenCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    ttl_days: Literal[30, 90, 365]
    send_to_telegram: bool = False


class TokenMetadata(BaseModel):
    id: UUID
    name: str
    display_prefix: str
    scopes: tuple[str, ...]
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None

    @classmethod
    def from_record(cls, record: PersonalTokenRecord) -> "TokenMetadata":
        return cls.model_validate(record, from_attributes=True)


class TelegramDelivery(BaseModel):
    sent: bool
    error: Literal["not_telegram_account", "bot_blocked", "bot_unavailable"] | None = None


class TokenIssued(BaseModel):
    id: UUID
    token: str
    display_prefix: str
    expires_at: datetime
    mcp_url: str
    telegram: TelegramDelivery | None = None


def token_service(services: ServicesDep, principal: PrincipalDep) -> PersonalTokenService:
    if not services.mcp_enabled or services.tokens is None:
        raise HTTPException(503, "MCP is disabled")
    if principal.kind not in {"account", "telegram"}:
        raise HTTPException(403, "An account is required")
    return services.tokens


TokensDep = Annotated[PersonalTokenService, Depends(token_service)]


@router.get("", operation_id="listPersonalTokens")
async def list_tokens(
    response: Response, principal: PrincipalDep, tokens: TokensDep
) -> list[TokenMetadata]:
    response.headers["Cache-Control"] = "no-store"
    return [TokenMetadata.from_record(record) for record in await tokens.list(principal.user_id)]


async def notify_created(notifier: UserNotifier, record: PersonalTokenRecord) -> None:
    try:
        await notifier.token_created(record.user_id, record.name, record.display_prefix)
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "notify_failed user_id=%s error=%s", record.user_id, type(exc).__name__
        )


async def deliver(
    notifier: UserNotifier | None, record: PersonalTokenRecord, raw: str
) -> TelegramDelivery:
    if notifier is None:
        return TelegramDelivery(sent=False, error="bot_unavailable")
    try:
        await notifier.send_token(record.user_id, raw, record.name)
    except NotTelegramAccount:
        return TelegramDelivery(sent=False, error="not_telegram_account")
    except BotBlocked:
        return TelegramDelivery(sent=False, error="bot_blocked")
    except BotUnavailable:
        return TelegramDelivery(sent=False, error="bot_unavailable")
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "notify_failed user_id=%s error=%s", record.user_id, type(exc).__name__
        )
        return TelegramDelivery(sent=False, error="bot_unavailable")
    return TelegramDelivery(sent=True)


@router.post("", status_code=201, operation_id="issuePersonalToken")
async def issue_token(
    body: TokenCreate,
    background: BackgroundTasks,
    request: Request,
    response: Response,
    principal: PrincipalDep,
    tokens: TokensDep,
    services: ServicesDep,
) -> TokenIssued:
    enforce(request, "pat_issue", str(principal.user_id))
    try:
        admin = (
            principal.kind == "account"
            and services.admin_access is not None
            and await services.admin_access.is_admin(principal.user_id, fresh=True)
        )
        record, raw = await tokens.issue(
            principal.user_id,
            body.name,
            # A token that can block users and change tiers must not live for a year.
            min(body.ttl_days, ADMIN_TOKEN_TTL_DAYS) if admin else body.ttl_days,
            scopes=("read", "admin") if admin else ("read",),
        )
    except TokenLimitReached as exc:
        raise HTTPException(409, "token_limit") from exc
    response.headers["Cache-Control"] = "no-store"
    delivery = await deliver(services.notifier, record, raw) if body.send_to_telegram else None
    if services.notifier and (delivery is None or not delivery.sent):
        background.add_task(notify_created, services.notifier, record)
    logging.getLogger(__name__).info(
        "token_created user_id=%s token=%s", record.user_id, record.display_prefix
    )
    return TokenIssued(
        id=record.id,
        token=raw,
        display_prefix=record.display_prefix,
        expires_at=record.expires_at,
        mcp_url=services.mcp_url,
        telegram=delivery,
    )


@router.delete("/{token_id}", status_code=204, operation_id="revokePersonalToken")
async def revoke_token(token_id: UUID, principal: PrincipalDep, tokens: TokensDep) -> Response:
    if not await tokens.revoke(principal.user_id, token_id):
        raise HTTPException(404, "Token not found")
    logging.getLogger(__name__).info(
        "token_revoked user_id=%s token_id=%s", principal.user_id, token_id
    )
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
