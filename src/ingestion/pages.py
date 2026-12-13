"""Source document identity and page images."""

import hashlib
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


def extract_page_images(pdf: Path) -> Iterator[PageImage]:
    """Yield the embedded scan of each page. Every page of this book is one JPEG (spec §1.4)."""
    for number, page in enumerate(PdfReader(pdf).pages, start=1):
        if len(page.images) != 1:
            raise ValueError(
                f"page {number}: expected one embedded image, found {len(page.images)}"
            )
        image = page.images[0]
        width, height = image.image.size if image.image else (0, 0)
        yield PageImage(number, image.data, width, height)
