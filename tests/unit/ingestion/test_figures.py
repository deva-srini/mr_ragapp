"""Figure pairing, linking and description, on the real book structure with a fake describer."""

from functools import cache
from pathlib import Path

import pytest

from core.models import CleanDocument, Figure, ParsedPage
from core.storage.object_store import LocalObjectStore
from ingestion.documents import pipeline_for
from ingestion.figures import FigureDescription, describe_figures, figure_numbers

FIXTURES = Path(__file__).parents[2] / "fixtures" / "ocr_pages"
BOOK = pipeline_for("principles_of_public_health", settings=object())  # type: ignore[arg-type]


@cache
def document() -> CleanDocument:
    pages = [ParsedPage.model_validate_json(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))]
    return BOOK.build_structure(pages)


@cache
def figures() -> dict[str, Figure]:
    return {f.figure_id: f for f in BOOK.collect_figures(document())}


def block_text(block_id: str | None) -> str:
    return next(b.text for b in document().blocks if b.block_id == block_id)


@pytest.mark.parametrize(
    ("caption", "numbers"),
    [
        ("FIG. 13. Polluted milk is sure to come", [13]),
        ("FIGS. 30 and 31. The roller towel", [30, 31]),
        ("FIGS. 7 and 8. If you keep your overcoat on", [7, 8]),
        ("A caption without a number", []),
    ],
)
def test_figure_numbers(caption: str, numbers: list[int]) -> None:
    assert figure_numbers(caption, BOOK.profile.figures) == numbers


def test_each_captioned_figure_gets_its_pictures() -> None:
    figs = figures()

    assert figs["fig30-31"].pdf_page == 40 and len(figs["fig30-31"].image_keys) == 2
    assert figs["fig26"].pdf_page == 34 and len(figs["fig26"].image_keys) == 1
    assert figs["fig27"].caption.endswith("wrong position for sleeping.")  # two-line caption
    assert figs["fig43"].pdf_page == 55
    assert figs["fig62"].pdf_page == 83
    assert len(figs) >= 70
    assert all(f.image_keys for f in figs.values())


def test_figure_is_linked_to_the_paragraph_that_names_it() -> None:
    assert "In Figure 13 we see a man milking" in block_text(figures()["fig13"].linked_block_id)
    assert "culture plate" in block_text(figures()["fig43"].linked_block_id)


def test_unnamed_figure_is_linked_to_a_paragraph_on_its_page() -> None:
    towel = figures()["fig30-31"]
    linked = next(b for b in document().blocks if b.block_id == towel.linked_block_id)

    assert 40 in linked.pdf_pages
    assert linked.chapter == 13


class FakeDescriber:
    def __init__(self) -> None:
        self.calls = 0

    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription:
        self.calls += 1
        return FigureDescription(description=f"Shows: {caption}", visible_elements=["towel"])


def test_descriptions_are_cached_by_content(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    sample = [figures()["fig30-31"], figures()["fig43"]]
    for figure in sample:
        for key in figure.image_keys:
            store.put_bytes(key, b"png-bytes-" + key.encode())
    describer = FakeDescriber()

    first = describe_figures(sample, store, describer, prompt_version="v1", model="m")
    second = describe_figures(sample, store, describer, prompt_version="v1", model="m")

    assert describer.calls == 2
    assert first[0].description and first[0].description.startswith("Shows: FIGS. 30 and 31.")
    assert [f.description for f in second] == [f.description for f in first]
