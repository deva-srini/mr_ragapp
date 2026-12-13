"""Source document identity and page images."""

import hashlib
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader


@dataclass(frozen=True)
class PageImage:
    pdf_page: int
    jpeg: bytes
    width: int
    height: int


def doc_version_of(pdf: Path) -> str:
    return hashlib.sha256(pdf.read_bytes()).hexdigest()[:12]


def doc_id_from_path(path: Path) -> str:
    return re.sub(r"[^a-z0-9]+", "_", path.stem.lower()).strip("_")


RENDER_SCALE = 2  # pages without a single embedded scan are rendered at 144 DPI


def extract_page_images(pdf: Path) -> Iterator[PageImage]:
    """One image per page: the embedded scan when the page is a single JPEG scan (as in a
    scanned book), otherwise the page rendered to JPEG."""
    for number, page in enumerate(PdfReader(pdf).pages, start=1):
        images = page.images
        if len(images) == 1 and images[0].name.lower().endswith((".jpg", ".jpeg")):
            width, height = images[0].image.size if images[0].image else (0, 0)
            yield PageImage(number, images[0].data, width, height)
        else:
            yield _render(pdf, number)


def _render(pdf: Path, number: int) -> PageImage:
    import pypdfium2  # comes with Docling (the `ingest` extra)

    document = pypdfium2.PdfDocument(pdf)
    try:
        image = document[number - 1].render(scale=RENDER_SCALE).to_pil().convert("RGB")
    finally:
        document.close()
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return PageImage(number, buffer.getvalue(), image.width, image.height)
