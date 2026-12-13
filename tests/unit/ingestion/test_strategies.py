"""Chunking strategies compared in E2 (spec §5.5), on the real book structure."""

import hashlib
import itertools
from functools import cache
from pathlib import Path

import pytest

from core.models import Chunk, CleanDocument, ParsedPage
from ingestion.chunking.common import estimate_tokens
from ingestion.chunking.strategies import (
    chunk_fixed,
    chunk_hierarchical,
    chunk_paragraph,
    chunk_section_ctx,
    chunk_semantic,
)
from ingestion.documents import pipeline_for

FIXTURES = Path(__file__).parents[2] / "fixtures" / "ocr_pages"
BOOK = pipeline_for("principles_of_public_health", settings=object())  # type: ignore[arg-type]
INDEXABLE = frozenset(BOOK.profile.chunking.indexable_sections)


@cache
def document() -> CleanDocument:
    pages = [ParsedPage.model_validate_json(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))]
    doc = BOOK.build_structure(pages)
    figures = [
        f.model_copy(update={"description": f"Drawing for {f.figure_id}"})
        for f in BOOK.collect_figures(doc)
    ]
    return doc.model_copy(update={"figures": figures})


def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[float(b) for b in hashlib.sha256(t.encode()).digest()[:8]] for t in texts]


@cache
def all_strategies() -> dict[str, tuple[Chunk, ...]]:
    doc = document()
    children, parents = chunk_hierarchical(doc, INDEXABLE)
    return {
        "paragraph": tuple(chunk_paragraph(doc, INDEXABLE)),
        "fixed": tuple(chunk_fixed(doc, INDEXABLE)),
        "hierarchical": tuple(children),
        "hierarchical_parents": tuple(parents),
        "semantic": tuple(chunk_semantic(doc, fake_embed, INDEXABLE)),
        "section_ctx": tuple(chunk_section_ctx(doc, lambda section, chunk: "Context.", INDEXABLE)),
    }


@pytest.mark.parametrize("name", ["paragraph", "fixed", "hierarchical", "semantic", "section_ctx"])
def test_ids_unique_sections_respected_and_every_sentence_from_the_book(name: str) -> None:
    chunks = all_strategies()[name]
    blocks = {b.block_id: b for b in document().blocks}

    assert len({c.chunk_id for c in chunks}) == len(chunks)
    for chunk in (c for c in chunks if c.chunk_type == "text"):
        sources = [blocks[i] for i in chunk.block_ids]
        assert len({(b.chapter, b.section) for b in sources}) == 1, chunk.chunk_id
        for paragraph in chunk.body.split("\n\n"):
            assert any(paragraph in b.text for b in sources), chunk.chunk_id


@pytest.mark.parametrize(
    ("name", "max_tokens"),
    [("paragraph", 512), ("fixed", 520), ("hierarchical", 150), ("semantic", 512)],
)
def test_size_limits(name: str, max_tokens: int) -> None:
    sizes = [estimate_tokens(c.body) for c in all_strategies()[name] if c.chunk_type == "text"]
    assert max(sizes) <= max_tokens


def test_every_strategy_keeps_one_chunk_per_figure() -> None:
    figures = {f.figure_id for f in document().figures if f.section_kind in INDEXABLE}
    for name in ("paragraph", "fixed", "hierarchical", "semantic", "section_ctx"):
        got = {c.figure_ids[0] for c in all_strategies()[name] if c.chunk_type == "figure"}
        assert got == figures, name


def test_hierarchical_children_point_to_parents_that_contain_them() -> None:
    parents = {p.chunk_id: p for p in all_strategies()["hierarchical_parents"]}
    children = [c for c in all_strategies()["hierarchical"] if c.chunk_type == "text"]

    assert all(c.chunk_level == "child" and c.parent_id in parents for c in children)
    for child in children:
        assert all(part in parents[child.parent_id or ""].body for part in child.body.split("\n\n"))


def test_fixed_windows_overlap() -> None:
    chunks = [c for c in all_strategies()["fixed"] if c.chunk_type == "text"]
    same_section = [
        (a, b)
        for a, b in itertools.pairwise(chunks)
        if a.section == b.section and a.chapter == b.chapter
    ]
    last_sentence = same_section[0][0].body.split(". ")[-1]
    assert last_sentence in same_section[0][1].body


def test_context_line_is_embedded_but_never_quotable() -> None:
    chunk = next(c for c in all_strategies()["section_ctx"] if c.chunk_type == "text")

    assert chunk.context == "Context." and "Context." in chunk.text
    assert "Context." not in " ".join(chunk.quotable_texts())


def test_semantic_cuts_at_the_biggest_change_in_meaning() -> None:
    from core.models import Block

    def block(i: int, text: str) -> Block:
        chapter_paragraph = next(
            b for b in document().blocks if b.kind == "paragraph" and b.section_kind == "chapter"
        )
        return chapter_paragraph.model_copy(
            update={"block_id": f"x-{i}", "text": text, "sidenotes": []}
        )

    milk = " ".join(f"Milk sentence {i} about cows and milk pails." for i in range(30))
    air = " ".join(f"Air sentence {i} about windows and breathing." for i in range(30))
    doc = document().model_copy(update={"blocks": [block(1, milk), block(2, air)], "figures": []})

    def by_topic(texts: list[str]) -> list[list[float]]:
        return [[t.count("Milk") + 0.01, t.count("Air") + 0.01] for t in texts]

    bodies = [c.body for c in chunk_semantic(doc, by_topic, INDEXABLE, min_tokens=20)]
    # 3-sentence windows locate the change to within a sentence: no chunk mixes the two topics
    # beyond the sentence or two at the boundary.
    assert len(bodies) >= 2
    assert all(min(b.count("Milk"), b.count("Air")) <= 2 for b in bodies)
