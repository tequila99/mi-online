from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, UploadFile, status

from mockint.api.deps import ServicesDep, UserDep
from mockint.api.schemas import ApiError, CVUploaded
from mockint.application.cv import CVRejectedError
from mockint.domain.cv import CVProfile
from mockint.domain.records import CVRecord

router = APIRouter(prefix="/cv", tags=["cv"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}


def _view(cv: CVRecord) -> CVUploaded:
    return CVUploaded(
        cv_id=cv.id,
        user_id=cv.user_id,
        filename=cv.filename,
        created_at=cv.created_at,
        profile=CVProfile.model_validate(cv.profile) if cv.profile else None,
    )


@router.post(
    "",
    operation_id="uploadCv",
    status_code=status.HTTP_201_CREATED,
    responses={413: {"model": ApiError}, 415: {"model": ApiError}, 422: {"model": ApiError}},
)
async def upload_cv(file: UploadFile, services: ServicesDep, user_id: UserDep) -> CVUploaded:
    limit = services.cv_service.max_bytes
    data = await file.read(limit + 1)  # one byte over the limit is enough to reject
    try:
        cv = await services.cv_service.upload(user_id, file.filename or "cv.pdf", data)
    except CVRejectedError as exc:
        raise HTTPException(exc.status, detail=str(exc)) from exc
    return _view(cv)


@router.get("/{cv_id}", operation_id="getCv", responses=_NOT_FOUND)
async def get_cv(cv_id: UUID, services: ServicesDep, user_id: UserDep) -> CVUploaded:
    cv = await services.cv_service.get(user_id, cv_id)
    if cv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="CV not found")
    return _view(cv)


@router.put("/{cv_id}/profile", operation_id="updateCvProfile", responses=_NOT_FOUND)
async def update_cv_profile(
    cv_id: UUID, body: CVProfile, services: ServicesDep, user_id: UserDep
) -> CVUploaded:
    """Manual correction of the grade, stack and projects."""
    cv = await services.cv_service.set_profile(user_id, cv_id, body)
    if cv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="CV not found")
    return _view(cv)


@router.post("/{cv_id}/parse", operation_id="parseCv", responses=_NOT_FOUND)
async def parse_cv(cv_id: UUID, services: ServicesDep, user_id: UserDep) -> CVUploaded:
    """Rebuild the profile with the LLM, e.g. after a failed upload-time attempt."""
    cv = await services.cv_service.parse_profile(user_id, cv_id)
    if cv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="CV not found")
    return _view(cv)
