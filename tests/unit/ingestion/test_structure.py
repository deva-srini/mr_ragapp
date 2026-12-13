"""Structure rules checked against the stored OCR output of all 123 pages."""

import re
from functools import cache
from pathlib import Path

import pytest

from core.models import CleanDocument, ParsedPage
from ingestion.documents import pipeline_for

FIXTURES = Path(__file__).parents[2] / "fixtures" / "ocr_pages"
BOOK = pipeline_for("principles_of_public_health", settings=object())  # type: ignore[arg-type]

# Chapter start pages (PDF) and titles, read from the book's table of contents and page images.
CHAPTERS = {
    1: (8, "Constant Danger of Illness"),
    2: (10, "The Necessity of Caring for the Body"),
    6: (21, "Care of Food—Milk"),
    11: (33, "Necessity for Pure Air and How to Secure It"),
    13: (40, "Care of the Eye and Ear"),
    16: (50, "Disease Germs"),
    18: (54, "Flies as Carriers of Disease"),
    25: (73, "How Typhoid Fever Germs Are Carried"),
    33: (96, "How Consumption Is Cured"),
}


@cache
def document() -> CleanDocument:
    pages = [ParsedPage.model_validate_json(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))]
    return BOOK.build_structure(pages)


def test_all_33_chapters_in_order_with_start_pages_and_titles() -> None:
    chapters = document().chapters

    assert [c.number for c in chapters] == list(range(1, 34))
    for number, (pdf_page, title) in CHAPTERS.items():
        chapter = chapters[number - 1]
        assert chapter.pdf_page == pdf_page, number
        assert chapter.title.lower() == title.lower(), number


def test_parts_are_named() -> None:
    chapters = document().chapters

    assert chapters[0].part == "Part I — The Fight for Health"
    assert chapters[15].part == "Part II — The Enemies of Health"


@pytest.mark.parametrize(
    "pattern",
    [r"gutenberg", r"\b\d{1,3}/123\b", r"^\[\s*(Pg\s*)?\w+\s*\]", r"\d{1,2}/\d{1,2}/\d{2}, \d"],
)
def test_no_page_furniture_or_markers_in_block_text(pattern: str) -> None:
    offenders = [
        (b.block_id, b.text[:60])
        for b in document().blocks
        if re.search(pattern, b.text, re.IGNORECASE)
    ]
    assert offenders == []


def test_sidenotes_are_attached_not_merged() -> None:
    blocks = document().blocks
    eye_opening = next(b for b in blocks if b.text.startswith("Sight is one of the greatest"))

    assert "The loss of sight" in eye_opening.sidenotes
    assert not any("The loss of sight" in b.text for b in blocks)
    fight = next(b for b in blocks if "three principal ways" in b.text)
    assert "How to fight germs" in fight.sidenotes


def test_acceptance_question_one_paragraph_is_whole() -> None:
    fight = next(b for b in document().blocks if "three principal ways" in b.text)

    assert fight.pdf_pages == [8]
    assert fight.chapter == 1
    assert "keeping germs out of our bodies" in fight.text
    assert fight.text.rstrip().endswith("possible.")


def test_paragraph_continuing_on_next_page_is_merged() -> None:
    milk = next(b for b in document().blocks if b.text.startswith("Milk is another important"))

    # The milk-germs paragraph on page 21 runs onto page 22 in the scan.
    continued = [b for b in document().blocks if b.chapter == 6 and len(b.pdf_pages) > 1]
    assert milk.chapter == 6
    assert continued, "expected at least one chapter 6 paragraph spanning two pages"


def test_printed_pages_only_go_forward_in_the_body() -> None:
    numbers = [
        int(p)
        for b in document().blocks
        if b.section_kind == "chapter"
        for p in b.printed_pages
        if p.isdigit()
    ]
    assert numbers == sorted(numbers)
    assert numbers[0] in (2, 3) and numbers[-1] > 150


def test_back_matter_is_not_indexable() -> None:
    blocks = document().blocks
    index_blocks = [b for b in blocks if b.section_kind == "index"]

    assert index_blocks and not any(b.indexable for b in index_blocks)
    assert any(b.section_kind == "appendix" and b.indexable for b in blocks)
    assert not any(b.indexable for b in blocks if b.kind == "questions")


def test_figures_and_captions_are_kept() -> None:
    blocks = document().blocks
    captions = [b.text for b in blocks if b.kind == "caption"]

    assert any(c.startswith("FIGS. 30 and 31.") for c in captions)
    assert all(not c.startswith(("FiG", "Fig.")) for c in captions)
    assert sum(1 for b in blocks if b.kind == "picture") >= 70


def test_figure_caption_labelled_as_text_is_still_a_caption() -> None:
    captions = [b.text for b in document().blocks if b.kind == "caption"]

    assert any(c.startswith("FIG. 13. Polluted milk") for c in captions)


def test_out_of_order_continuation_is_rejoined() -> None:
    # Page 23: text wraps round figure 17 and reading order puts the end of a sentence first.
    blocks = document().blocks
    joined = next(b for b in blocks if "That is what a" in b.text)

    assert "That is what a dairyman once told me." in joined.text
    assert not any(b.text.startswith("dairyman once told me") for b in blocks)


def test_no_page_markers_anywhere_in_text() -> None:
    offenders = [b.block_id for b in document().blocks if re.search(r"\[\s*\d{1,3}\s*\]", b.text)]
    assert offenders == []


def test_paragraph_with_inline_marker_spans_both_printed_pages() -> None:
    barn = next(
        b
        for b in document().blocks
        if b.text.startswith("Another source of dirt and disease germs in milk is the barn")
    )

    assert barn.printed_pages == ["23", "24"]
