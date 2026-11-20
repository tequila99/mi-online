"""CV upload: original → BlobStore, text → ``cv.text``, LLM profile → ``cv.profile`` (plan S3)."""

import logging
import uuid
from uuid import UUID

from mockint.domain.common import utc_now
from mockint.domain.cv import CVProfile
from mockint.domain.llm import ChatMessage
from mockint.domain.records import CVRecord
from mockint.ports import BlobStore, ChatLLM, CVRepository, CVTextError, CVTextExtractor

log = logging.getLogger(__name__)

PROFILE_PROMPT = (
    "You extract a structured candidate profile from a CV. Use only facts present in the CV; "
    "do not invent. `grade` is the seniority (junior, middle, senior, lead) that the "
    "experience supports. `stack` lists the main technologies. Answer in English."
)
MAX_PROMPT_CHARS = 30_000


class CVRejectedError(ValueError):
    """The upload cannot be accepted; ``status`` hints the HTTP code."""

    def __init__(self, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


class CVService:
    def __init__(
        self,
        *,
        blobs: BlobStore,
        cvs: CVRepository,
        extractor: CVTextExtractor,
        llm: ChatLLM,
        model: str,
        max_bytes: int,
    ) -> None:
        self._blobs, self._cvs, self._extractor = blobs, cvs, extractor
        self._llm, self._model, self._max_bytes = llm, model, max_bytes

    @property
    def max_bytes(self) -> int:
        return self._max_bytes

    async def upload(
        self, user_id: UUID, filename: str, data: bytes, *, title: str | None = None
    ) -> CVRecord:
        if len(data) > self._max_bytes:
            raise CVRejectedError(f"file is larger than {self._max_bytes} bytes", status=413)
        if not data.startswith(b"%PDF-"):
            raise CVRejectedError("only PDF files are supported", status=415)
        try:
            text = await self._extractor.extract(data)
        except CVTextError as exc:
            raise CVRejectedError(str(exc)) from exc

        cv_id = uuid.uuid4()
        key = f"cv/{user_id}/{cv_id}.pdf"
        await self._blobs.put(key, data)
        record = CVRecord(
            id=cv_id,
            user_id=user_id,
            filename=filename.replace("\\", "/").rsplit("/", 1)[-1][:255] or "cv.pdf",
            title=title.strip() or None if title else None,
            blob_key=key,
            text=text,
            profile=None,
            created_at=utc_now(),
        )
        try:
            await self._cvs.add(record)
        except Exception:
            await self._remove_blob(key)
            raise
        return await self.parse_profile(user_id, cv_id) or record

    async def parse_profile(self, user_id: UUID, cv_id: UUID) -> CVRecord | None:
        """(Re)build the profile with the LLM; on LLM failure keep the CV without a profile."""
        cv = await self._cvs.get(user_id, cv_id)
        if cv is None or not cv.text:
            return cv
        try:
            profile = await self._llm.complete(
                [
                    ChatMessage(role="system", content=PROFILE_PROMPT),
                    ChatMessage(role="user", content=cv.text[:MAX_PROMPT_CHARS]),
                ],
                model=self._model,
                response_schema=CVProfile,
            )
        except Exception:
            log.exception("CV profile parsing failed for %s", cv_id)
            return cv
        return await self._cvs.update_parsed(
            user_id, cv_id, text=cv.text, profile=profile.model_dump(mode="json")
        )

    async def get(self, user_id: UUID, cv_id: UUID) -> CVRecord | None:
        return await self._cvs.get(user_id, cv_id)

    async def file(self, user_id: UUID, cv_id: UUID) -> tuple[str, bytes] | None:
        cv = await self._cvs.get(user_id, cv_id)
        if cv is None:
            return None
        try:
            return cv.filename, await self._blobs.get(cv.blob_key)
        except KeyError:
            return None

    async def delete(self, user_id: UUID, cv_id: UUID) -> bool:
        key = await self._cvs.delete(user_id, cv_id)
        if key is None:
            return False
        await self._remove_blob(key)
        return True

    async def _remove_blob(self, key: str) -> None:
        try:
            await self._blobs.delete(key)
        except OSError:
            log.exception("Could not remove CV file %s", key)

    async def set_profile(self, user_id: UUID, cv_id: UUID, profile: CVProfile) -> CVRecord | None:
        """Manual correction of the grade, stack and projects."""
        cv = await self._cvs.get(user_id, cv_id)
        if cv is None:
            return None
        return await self._cvs.update_parsed(
            user_id, cv_id, text=cv.text, profile=profile.model_dump(mode="json")
        )
