import time
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from mockint.api.deps import ServicesDep
from mockint.application.telegram_init_data import InitDataRejected, verify_init_data
from mockint.ports.auth import ACCESS_TTL, TelegramNotAllowed

router = APIRouter(prefix="/auth", tags=["auth"])


class TelegramLoginInput(BaseModel):
    init_data: str = Field(max_length=4096, repr=False)


class TelegramLoginOutput(BaseModel):
    access_token: str
    expires_in: int
    user_id: UUID


@router.post("/telegram")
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
        token, user = await services.telegram_auth.login(launch)
    except InitDataRejected as exc:
        raise HTTPException(401, "Invalid Telegram launch data", headers=headers) from exc
    except TelegramNotAllowed as exc:
        raise HTTPException(
            403, "Telegram user is not on the access list", headers=headers
        ) from exc
    return TelegramLoginOutput(access_token=token, expires_in=ACCESS_TTL, user_id=user)
