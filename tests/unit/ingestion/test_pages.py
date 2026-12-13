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


@pytest.mark.parametrize(
    ("left", "width", "height", "expected"),
    [
        (809, 119, 29, True),  # "The loss of sight", PDF page 40
        (800, 134, 42, True),  # two-line boxed note
        (139, 153, 264, False),  # figure in the text column
        (809, 119, 120, False),  # tall item in the margin: a real picture
    ],
)
def test_margin_note_shape(left: float, width: float, height: float, expected: bool) -> None:
    from core.models import BBox
    from ingestion.ocr import is_margin_note_box
    from ingestion.profile import load_profile

    rules = load_profile("principles_of_public_health").sidenotes
    box = BBox(left=left, top=100, right=left + width, bottom=100 + height)
    assert is_margin_note_box(box, page_width=991, rules=rules) is expected
    assert not is_margin_note_box(box, page_width=991, rules=None)  # no side-note column


def test_items_spanning_pages_are_split_by_character_range() -> None:
    from ingestion.ocr import split_by_provenance

    text = "(7) By disease in the cow small, but it is there"
    pieces = split_by_provenance(text, [(24, "box24", (0, 25)), (25, "box25", (26, len(text)))])

    assert pieces == [
        (24, "box24", "(7) By disease in the cow"),
        (25, "box25", "small, but it is there"),
    ]


def test_single_page_item_keeps_its_text() -> None:
    from ingestion.ocr import split_by_provenance

    assert split_by_provenance("whole", [(3, "b", (0, 0))]) == [(3, "b", "whole")]
