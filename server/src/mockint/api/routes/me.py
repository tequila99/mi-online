from fastapi import APIRouter, HTTPException, Response

from mockint.api.deps import LimitDep, PrincipalDep, ServicesDep
from mockint.api.schemas import ApiError, MeResponse, MeUpdate, QuotaOut, TierOut

router = APIRouter(prefix="/me", tags=["profile"])


@router.get("", operation_id="getMe")
async def get_me(
    response: Response, services: ServicesDep, principal: PrincipalDep, limit: LimitDep
) -> MeResponse:
    response.headers["Cache-Control"] = "no-store"
    profile = await services.users.profile(principal.user_id)
    quota = await services.session_service.quota(principal.user_id, limit)
    return MeResponse(
        user_id=principal.user_id,
        unlimited=limit is None,
        tier=TierOut(**limit.model_dump()) if limit else None,
        quota=QuotaOut(**quota.model_dump()) if quota else None,
        language=profile.language,
        mcp_enabled=services.mcp_enabled and principal.kind in {"account", "telegram"},
        mcp_url=services.mcp_url,
    )


@router.patch("", operation_id="updateMe", responses={403: {"model": ApiError}})
async def update_me(
    body: MeUpdate,
    response: Response,
    services: ServicesDep,
    principal: PrincipalDep,
    limit: LimitDep,
) -> MeResponse:
    if principal.kind not in {"account", "telegram"}:
        raise HTTPException(403, "An account is required")
    await services.users.set_language(principal.user_id, body.language)
    return await get_me(response, services, principal, limit)
