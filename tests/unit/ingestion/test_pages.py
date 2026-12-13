import hashlib
from pathlib import Path

import pytest

pytest.importorskip("pypdf")

from ingestion.pages import doc_id_from_path, doc_version_of, extract_page_images

FIXTURE = Path(__file__).parents[2] / "fixtures" / "pdf" / "sample_pages_6_8_22_40_83.pdf"


def test_doc_version_is_short_sha256_of_file(tmp_path: Path) -> None:
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")

    assert doc_version_of(pdf) == hashlib.sha256(b"%PDF-1.4 test").hexdigest()[:12]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("raw/principles_of_public_health.pdf", "principles_of_public_health"),
        ("raw/Principles of Public Health.pdf", "principles_of_public_health"),
        ("incoming/Book-2 (final).PDF", "book_2_final"),
    ],
)
def test_doc_id_is_a_slug_of_the_file_name(name: str, expected: str) -> None:
    assert doc_id_from_path(Path(name)) == expected


def test_extracts_one_embedded_jpeg_per_page() -> None:
    pages = list(extract_page_images(FIXTURE))

    assert [p.pdf_page for p in pages] == [1, 2, 3, 4, 5]
    assert all(p.jpeg[:2] == b"\xff\xd8" for p in pages)  # JPEG magic bytes
    assert (pages[0].width, pages[0].height) == (991, 1403)
