"""`section` chunking over the real book structure (spec §5.5 and §5.6)."""

from functools import cache
from pathlib import Path

from core.models import Chunk, CleanDocument, ParsedPage
from core.storage.object_store import LocalObjectStore
from ingestion.chunking.section import MAX_TOKENS, chunk_section, estimate_tokens
from ingestion.documents import pipeline_for
from ingestion.enrich import ChunkMetadata, enrich_chunks

FIXTURES = Path(__file__).parents[2] / "fixtures" / "ocr_pages"
BOOK = pipeline_for("principles_of_public_health", settings=object())  # type: ignore[arg-type]


@cache
def document() -> CleanDocument:
    pages = [ParsedPage.model_validate_json(p.read_text()) for p in sorted(FIXTURES.glob("*.json"))]
    doc = BOOK.build_structure(pages)
    figures = [
        f.model_copy(
            update={"description": f"Drawing for {f.figure_id}", "visible_elements": ["x"]}
        )
        for f in BOOK.collect_figures(doc)
    ]
    return doc.model_copy(update={"figures": figures})


@cache
def chunks() -> tuple[Chunk, ...]:
    return tuple(
        chunk_section(
            document(), indexable_sections=frozenset(BOOK.profile.chunking.indexable_sections)
        )
    )


def test_chunk_ids_are_stable_and_unique() -> None:
    again = chunk_section(
        document(), indexable_sections=frozenset(BOOK.profile.chunking.indexable_sections)
    )

    assert [c.chunk_id for c in chunks()] == [c.chunk_id for c in again]
    assert len({c.chunk_id for c in chunks()}) == len(chunks())
    assert chunks()[0].chunk_id.startswith("p004_introduction_")


def test_chunks_respect_size_and_section_boundaries() -> None:
    blocks = {b.block_id: b for b in document().blocks}
    for chunk in chunks():
        sections = {
            (blocks[i].section_kind, blocks[i].chapter, blocks[i].section) for i in chunk.block_ids
        }
        assert len(sections) == 1, chunk.chunk_id
        if chunk.chunk_type == "text" and len(chunk.block_ids) > 1:
            assert estimate_tokens(chunk.body) <= MAX_TOKENS, chunk.chunk_id


def test_acceptance_question_one_sentence_is_in_one_chunk_on_page_8() -> None:
    chunk = next(
        c for c in chunks() if "three principal ways by which we fight disease germs" in c.body
    )

    assert chunk.pdf_page_start == 8
    assert chunk.chapter == 1
    assert "killing as many of them as possible" in chunk.body
    assert chunk.text.startswith("Part I — The Fight for Health > Chapter 1.")
    assert "How to fight germs" in chunk.sidenotes


def test_only_indexable_content_is_chunked() -> None:
    bodies = " ".join(c.body for c in chunks())

    assert "Adenoids, 49, 50" not in bodies  # the index
    assert "Questions. 1." not in bodies
    assert any(c.section_kind == "appendix" for c in chunks())


def test_figures_become_chunks_and_enrich_their_paragraph() -> None:
    towel = next(c for c in chunks() if c.chunk_type == "figure" and "fig30-31" in c.figure_ids)
    linked = next(c for c in chunks() if c.chunk_type == "text" and "fig30-31" in c.figure_ids)

    assert towel.pdf_page_start == 40
    assert "roller towel" in towel.body.lower()
    assert "Drawing for fig30-31" in linked.text


def test_chroma_metadata_is_flat_scalars() -> None:
    metadata = chunks()[5].chroma_metadata()

    assert all(isinstance(v, (str, int, float, bool)) for v in metadata.values())
    assert {
        "chunk_id",
        "pdf_page_start",
        "heading_path",
        "chunk_type",
        "content_hash",
    } <= metadata.keys()


class FakeEnricher:
    def __init__(self) -> None:
        self.calls = 0

    def enrich(self, chunk: Chunk) -> ChunkMetadata:
        self.calls += 1
        return ChunkMetadata(summary="s", keywords=["k1", "k2"], questions=["q?"])


def test_enrichment_is_cached_by_chunk_content(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path)
    sample = list(chunks()[:3])
    enricher = FakeEnricher()

    first = enrich_chunks(sample, store, enricher, prompt_version="v1", model="m")
    enrich_chunks(sample, store, enricher, prompt_version="v1", model="m")

    assert enricher.calls == 3
    assert first[0].keywords == ["k1", "k2"]
    assert first[0].chroma_metadata()["keywords"] == '["k1", "k2"]'  # lists stored as JSON


def test_body_holds_only_the_books_words() -> None:
    figure = next(c for c in chunks() if c.chunk_type == "figure")
    with_figure = next(c for c in chunks() if c.chunk_type == "text" and c.figure_ids)

    assert figure.body == figure.figure_captions[0]  # the caption, never the description
    assert all("Drawing for" not in q for q in figure.quotable_texts())
    assert all("Drawing for" not in q for q in with_figure.quotable_texts())
    assert "Drawing for" in with_figure.text  # descriptions still help search


def test_a_chunk_survives_the_round_trip_through_chroma_metadata() -> None:
    from core.models import Chunk

    for chunk in chunks()[:20]:
        restored = Chunk.from_chroma(chunk.body, chunk.chroma_metadata())
        assert restored == chunk and restored.text == chunk.text
