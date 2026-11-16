from fastapi import APIRouter, Request

from mockint.api.schemas import Health

router = APIRouter(tags=["system"])


@router.get("/health", operation_id="getHealth")
async def get_health(request: Request) -> Health:
    return Health(status="ok", version=request.app.state.version)
