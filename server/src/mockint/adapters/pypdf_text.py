import asyncio
import io

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from mockint.ports.cv_text import CVTextError


class PypdfTextExtractor:
    """CVTextExtractor for PDFs with a text layer. Scanned CVs need OCR and are rejected."""

    async def extract(self, data: bytes) -> str:
        return await asyncio.to_thread(self._extract, data)

    @staticmethod
    def _extract(data: bytes) -> str:
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        except (PyPdfError, ValueError, KeyError, OSError) as exc:
            raise CVTextError(f"cannot read the PDF: {exc}") from exc
        if not text:
            raise CVTextError("the PDF has no text layer (a scan?)")
        return text
