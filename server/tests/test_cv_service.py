import pytest

from mockint.adapters.pypdf_text import PypdfTextExtractor
from mockint.domain.cv import CVProfile
from mockint.ports import CVTextError, CVTextExtractor

_extractor: type[CVTextExtractor] = PypdfTextExtractor


def make_pdf(text: str | None) -> bytes:
    """Minimal one-page PDF; ``None`` gives a page without a text layer."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets: list[int] = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


async def test_extracts_text_layer() -> None:
    text = await PypdfTextExtractor().extract(make_pdf("Senior Python developer"))
    assert "Senior Python developer" in text


async def test_rejects_scan_and_garbage() -> None:
    with pytest.raises(CVTextError, match="no text layer"):
        await PypdfTextExtractor().extract(make_pdf(None))
    with pytest.raises(CVTextError):
        await PypdfTextExtractor().extract(b"%PDF-1.4 definitely broken")


def test_profile_rejects_unknown_fields() -> None:
    assert CVProfile().stack == []
    with pytest.raises(ValueError, match="extra"):
        CVProfile.model_validate({"salary": 1})
