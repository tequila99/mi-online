import logging
import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from mockint.api.deps import PrincipalDep, ServicesDep
from mockint.api.rate_limit import enforce, rate_limited
from mockint.api.routes.auth import AuthDep, _cookie_response
from mockint.api.schemas import (
    ApiError,
    TicketInput,
    TicketIssueInput,
    TicketLink,
    TicketPreview,
    TicketRedeemed,
)
from mockint.application.telegram_init_data import InitDataRejected, verify_init_data
from mockint.ports.auth import (
    ACCESS_TTL,
    TelegramNotAllowed,
    TelegramRegistrationClosed,
    TicketRejected,
)

log = logging.getLogger("mockint.auth.telegram")
router = APIRouter(prefix="/auth", tags=["auth"], responses={429: {"model": ApiError}})


class TelegramLoginInput(BaseModel):
    init_data: str = Field(max_length=4096, repr=False)


class TelegramLoginOutput(BaseModel):
    access_token: str
    expires_in: int
    user_id: UUID


@router.post("/telegram", dependencies=[Depends(rate_limited("tg_login_ip"))])
async def login(
    payload: TelegramLoginInput, request: Request, response: Response, services: ServicesDep
) -> TelegramLoginOutput:
    headers = {"Cache-Control": "no-store"}
    response.headers.update(headers)
    if services.telegram_auth is None or services.auth is None:
        raise HTTPException(503, "Telegram authentication is not configured", headers=headers)
    if request.headers.get("origin") != services.auth.origin:
        raise HTTPException(403, "Invalid request origin", headers=headers)
    try:
        launch = verify_init_data(
            payload.init_data,
            list(services.telegram_bot_tokens),
            now=time.time(),
            max_age_s=services.telegram_max_age_s,
        )
        enforce(request, "tg_login_user", str(launch.telegram_id))
        token, user = await services.telegram_auth.login(launch)
    except InitDataRejected as exc:
        log.info("telegram_login outcome=rejected reason=%s user_id=- new=False bot=-", exc.reason)
        raise HTTPException(401, "Invalid Telegram launch data", headers=headers) from exc
    except TelegramRegistrationClosed as exc:
        log.info(
            "telegram_login outcome=denied reason=cap user_id=- new=False bot=%s", launch.bot_index
        )
        raise HTTPException(403, "Registration is temporarily closed", headers=headers) from exc
    except TelegramNotAllowed as exc:
        log.info(
            "telegram_login outcome=denied reason=%s user_id=- new=False bot=%s",
            "not_allowed" if launch.username else "no_username",
            launch.bot_index,
        )
        raise HTTPException(
            403, "Telegram user is not on the access list", headers=headers
        ) from exc
    return TelegramLoginOutput(access_token=token, expires_in=ACCESS_TTL, user_id=user)


@router.post("/ticket")
async def issue_ticket(
    payload: TicketIssueInput,
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
    response: Response,
) -> TicketLink:
    response.headers["Cache-Control"] = "no-store"
    if principal.kind not in {"account", "telegram"}:
        raise HTTPException(403, "Account authentication required")
    if services.login_tickets is None or services.auth is None:
        raise HTTPException(503, "Ticket authentication is not configured")
    enforce(request, "ticket_issue", str(principal.user_id))
    token = await services.login_tickets.issue(principal.user_id, payload.return_to)
    log.info("login_ticket outcome=issued user_id=%s", principal.user_id)
    return TicketLink(
        url=f"{services.auth.origin}/#/ticket?t={token}", expires_in=services.login_ticket_ttl_s
    )


@router.post("/ticket/peek", dependencies=[Depends(rate_limited("ticket_redeem"))])
async def peek_ticket(
    payload: TicketInput, auth: AuthDep, services: ServicesDep, response: Response
) -> TicketPreview:
    response.headers["Cache-Control"] = "no-store"
    if services.login_tickets is None:
        raise HTTPException(503, "Ticket authentication is not configured")
    try:
        return TicketPreview(display_name=await services.login_tickets.peek(payload.ticket))
    except TicketRejected as exc:
        log.info("login_ticket outcome=rejected user_id=-")
        raise HTTPException(
            400, "Invalid or expired link", headers={"Cache-Control": "no-store"}
        ) from exc


@router.post(
    "/ticket/redeem",
    dependencies=[Depends(rate_limited("ticket_redeem"))],
    response_model=TicketRedeemed,
)
async def redeem_ticket(payload: TicketInput, auth: AuthDep, services: ServicesDep) -> Response:
    if services.login_tickets is None:
        raise HTTPException(503, "Ticket authentication is not configured")
    try:
        user, return_to = await services.login_tickets.redeem(payload.ticket)
    except TicketRejected as exc:
        log.info("login_ticket outcome=rejected user_id=-")
        raise HTTPException(
            400, "Invalid or expired link", headers={"Cache-Control": "no-store"}
        ) from exc
    response = _cookie_response(auth, await auth.open_session(user), {"return_to": return_to})
    log.info("login_ticket outcome=redeemed user_id=%s", user)
    return response
