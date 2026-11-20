from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Response, UploadFile, status
from pydantic import Field, StringConstraints

from mockint.api.deps import ServicesDep, UserDep
from mockint.api.schemas import ApiError, CVSummary, CVUploaded
from mockint.application.cv import CVRejectedError
from mockint.domain.common import StrictModel
from mockint.domain.cv import CVProfile
from mockint.domain.records import CVRecord

router = APIRouter(prefix="/cv", tags=["cv"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}


def _view(cv: CVRecord) -> CVUploaded:
    profile = CVProfile.model_validate(cv.profile) if cv.profile else None
    return CVUploaded(
        cv_id=cv.id,
        user_id=cv.user_id,
        filename=cv.filename,
        title=cv.title or cv.filename,
        tags=cv.tags if cv.tags is not None else (profile.stack if profile else []),
        created_at=cv.created_at,
        profile=profile,
    )


@router.get("", operation_id="listCvs")
async def list_cvs(services: ServicesDep, user_id: UserDep) -> list[CVSummary]:
    return [
        CVSummary(cv_id=cv_id, filename=filename, title=title)
        for cv_id, filename, title in await services.cvs.list_names(user_id)
    ]


@router.post(
    "",
    operation_id="uploadCv",
    status_code=status.HTTP_201_CREATED,
    responses={413: {"model": ApiError}, 415: {"model": ApiError}, 422: {"model": ApiError}},
)
async def upload_cv(
    file: UploadFile,
    services: ServicesDep,
    user_id: UserDep,
    title: Annotated[str | None, Form(max_length=255)] = None,
) -> CVUploaded:
    limit = services.cv_service.max_bytes
    data = await file.read(limit + 1)  # one byte over the limit is enough to reject
    try:
        cv = await services.cv_service.upload(user_id, file.filename or "cv.pdf", data, title=title)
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


class CVTitle(StrictModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


@router.patch("/{cv_id}/title", operation_id="renameCv", responses=_NOT_FOUND)
async def rename_cv(
    cv_id: UUID, body: CVTitle, services: ServicesDep, user_id: UserDep
) -> CVSummary:
    cv = await services.cvs.rename(user_id, cv_id, body.title)
    if cv is None:
        raise HTTPException(404, "CV not found")
    return CVSummary(cv_id=cv.id, filename=cv.filename, title=body.title)


class CVTags(StrictModel):
    tags: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    ] = Field(max_length=50)


@router.patch("/{cv_id}/tags", operation_id="updateCvTags", responses=_NOT_FOUND)
async def update_cv_tags(
    cv_id: UUID, body: CVTags, services: ServicesDep, user_id: UserDep
) -> CVUploaded:
    tags_by_name: dict[str, str] = {}
    for tag in body.tags:
        tags_by_name.setdefault(tag.casefold(), tag)
    tags = list(tags_by_name.values())
    cv = await services.cvs.update_tags(user_id, cv_id, tags)
    if cv is None:
        raise HTTPException(404, "CV not found")
    return _view(cv)


@router.get(
    "/{cv_id}/file",
    operation_id="downloadCv",
    response_class=Response,
    responses={
        **_NOT_FOUND,
        200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}},
    },
)
async def download_cv(cv_id: UUID, services: ServicesDep, user_id: UserDep) -> Response:
    file = await services.cv_service.file(user_id, cv_id)
    if file is None:
        raise HTTPException(404, "CV file not found")
    filename, data = file
    disposition = f"attachment; filename=cv.pdf; filename*=UTF-8''{quote(filename, safe='')}"
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{cv_id}", operation_id="deleteCv", status_code=204, responses=_NOT_FOUND)
async def delete_cv(cv_id: UUID, services: ServicesDep, user_id: UserDep) -> Response:
    if not await services.cv_service.delete(user_id, cv_id):
        raise HTTPException(404, "CV not found")
    return Response(status_code=204)
