import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field

from mockint.api.deps import ACCESS_COOKIE, Services, ServicesDep, is_admin
from mockint.ports.auth import (
    ACCESS_TTL,
    REFRESH_TTL,
    AuthRejected,
    AuthService,
    AuthUnavailable,
    EmailNotAllowed,
    EmailUnconfirmed,
    UnknownEmail,
)

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "mockint_refresh"
REFRESH_PATH = "/api/auth"
NOT_ALLOWED = "Email is not on the access list"


class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128, repr=False)


class RegisterInput(LoginInput):
    password: str = Field(min_length=12, max_length=128, repr=False)


class ConfirmationInput(BaseModel):
    token: str = Field(min_length=1, max_length=2048, repr=False)


class ResetRequest(BaseModel):
    email: EmailStr


class NewPassword(ConfirmationInput):
    password: str = Field(min_length=12, max_length=128, repr=False)
    confirmation: str = Field(min_length=12, max_length=128, repr=False)


class AuthIdentity(BaseModel):
    user_id: UUID
    diagnostics: bool = False


def configured_auth(request: Request, services: ServicesDep) -> AuthService:
    auth = services.auth
    if auth is None:
        raise HTTPException(503, "JWT authentication is not configured")
    if request.method != "GET" and request.headers.get("origin") != auth.origin:
        raise HTTPException(403, "Invalid request origin")
    return auth


AuthDep = Annotated[AuthService, Depends(configured_auth)]


def _cookie_response(
    auth: AuthService, tokens: tuple[str, str], body: dict[str, str] | None = None
) -> Response:
    response = (
        JSONResponse(body, headers={"Cache-Control": "no-store"})
        if body is not None
        else Response(status_code=204, headers={"Cache-Control": "no-store"})
    )
    access, refresh = tokens
    response.set_cookie(
        ACCESS_COOKIE,
        access,
        max_age=ACCESS_TTL,
        path="/api",
        httponly=True,
        samesite="lax",
        secure=auth.secure_cookies,
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        max_age=REFRESH_TTL,
        path=REFRESH_PATH,
        httponly=True,
        samesite="lax",
        secure=auth.secure_cookies,
    )
    return response


@router.post("/register", status_code=202)
async def register(payload: RegisterInput, auth: AuthDep) -> Response:
    try:
        await auth.register(payload.email.casefold(), payload.password)
    except EmailNotAllowed as exc:
        raise HTTPException(403, NOT_ALLOWED) from exc
    except AuthUnavailable as exc:
        raise HTTPException(503, "Could not send confirmation email") from exc
    return Response(status_code=202)


@router.post("/confirm", status_code=204)
async def confirm(payload: ConfirmationInput, auth: AuthDep) -> Response:
    try:
        await auth.confirm(payload.token)
    except AuthRejected as exc:
        raise HTTPException(400, "Invalid or expired confirmation link") from exc
    return Response(status_code=204)


@router.post("/forgot-password", status_code=202)
async def forgot_password(payload: ResetRequest, auth: AuthDep) -> Response:
    try:
        await auth.request_reset(payload.email.casefold())
    except EmailNotAllowed as exc:
        raise HTTPException(403, NOT_ALLOWED) from exc
    except UnknownEmail as exc:
        raise HTTPException(404, "No account is registered with this email") from exc
    except AuthUnavailable as exc:
        raise HTTPException(503, "Could not send reset email") from exc
    return Response(status_code=202)


async def notify_password_changed(services: Services, user_id: UUID) -> None:
    if services.notifier is None:
        return
    try:
        count = await services.tokens.count_active(user_id) if services.tokens else 0
        await services.notifier.password_changed(user_id, count)
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "notify_failed user_id=%s error=%s", user_id, type(exc).__name__
        )


@router.post("/reset-password", status_code=204)
async def reset_password(
    payload: NewPassword, auth: AuthDep, services: ServicesDep, background: BackgroundTasks
) -> Response:
    if payload.password != payload.confirmation:
        raise HTTPException(422, "Passwords do not match")
    try:
        user_id = await auth.reset_password(payload.token, payload.password)
    except AuthRejected as exc:
        raise HTTPException(400, "Invalid or expired reset link") from exc
    background.add_task(notify_password_changed, services, user_id)
    return Response(status_code=204)


@router.post("/login", status_code=204)
async def login(payload: LoginInput, auth: AuthDep) -> Response:
    try:
        tokens = await auth.login(payload.email.casefold(), payload.password)
    except EmailNotAllowed as exc:
        raise HTTPException(403, NOT_ALLOWED) from exc
    except EmailUnconfirmed as exc:
        raise HTTPException(403, "Email confirmation is required") from exc
    except AuthRejected as exc:
        raise HTTPException(401, "Invalid credentials") from exc
    return _cookie_response(auth, tokens)


@router.get("/session")
async def session(
    request: Request, response: Response, auth: AuthDep, services: ServicesDep
) -> AuthIdentity:
    response.headers["Cache-Control"] = "no-store"
    try:
        user = await auth.authenticate(request.cookies.get(ACCESS_COOKIE, ""))
    except AuthRejected as exc:
        raise HTTPException(401, "Authentication required") from exc
    return AuthIdentity(user_id=user, diagnostics=await is_admin(request, services) is not None)


@router.post("/refresh", status_code=204)
async def refresh(request: Request, auth: AuthDep) -> Response:
    try:
        tokens = await auth.refresh(request.cookies.get(REFRESH_COOKIE, ""))
    except AuthRejected as exc:
        raise HTTPException(401, "Authentication required") from exc
    return _cookie_response(auth, tokens)


@router.post("/logout", status_code=204)
async def logout(request: Request, auth: AuthDep) -> Response:
    await auth.logout(request.cookies.get(REFRESH_COOKIE, ""))
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        ACCESS_COOKIE,
        path="/api",
        httponly=True,
        samesite="lax",
        secure=auth.secure_cookies,
    )
    response.delete_cookie(
        REFRESH_COOKIE,
        path=REFRESH_PATH,
        httponly=True,
        samesite="lax",
        secure=auth.secure_cookies,
    )
    return response
