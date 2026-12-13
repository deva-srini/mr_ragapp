"""Runs the real OCR (Docling + RapidOCR, local models) on 5 real pages.

Needs the `ingest` extra.
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("docling")

from core.config import Settings
from core.models import ParsedPage
from core.storage.object_store import LocalObjectStore
from core.storage.sqlite import connect
from ingestion.documents import pipeline_for
from ingestion.enrich import ChunkMetadata
from ingestion.figures import FigureDescription
from ingestion.pipeline import IngestionServices
from ingestion.profile import load_profile
from ingestion.runs import INGESTION_DDL

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pdf" / "sample_pages_6_8_22_40_83.pdf"
# The book's pipeline and profile, pointed at five of its pages.
SAMPLE = load_profile("principles_of_public_health").model_copy(
    update={"doc_id": "sample_pages_6_8_22_40_83", "source": FIXTURE}
)


class FakeDescriber:
    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription:
        return FigureDescription(description=f"Figure: {caption}", visible_elements=[])


class FakeEmbedder:
    model = "fake-embed"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t) % 7), 1.0, 0.5] for t in texts]


class FakeEnricher:
    def enrich(self, chunk: object) -> ChunkMetadata:
        return ChunkMetadata(summary="summary", keywords=["k"], questions=["q?"])


@pytest.fixture(scope="module")
def ingested(tmp_path_factory: pytest.TempPathFactory) -> tuple[Settings, str]:
    data_dir = tmp_path_factory.mktemp("data")
    settings = Settings(data_dir=data_dir)
    services = IngestionServices(
        describer=FakeDescriber(), enricher=FakeEnricher(), embedder=FakeEmbedder()
    )
    run_id = pipeline_for("principles_of_public_health", settings, services, profile=SAMPLE).run()
    return settings, run_id


def load_pages(settings: Settings) -> list[ParsedPage]:
    store = LocalObjectStore(settings.data_dir / "bucket")
    keys = [k for k in store.list("parsed/") if k.endswith(".json") and "/pages/" in k]
    return [ParsedPage.model_validate_json(store.get_bytes(k)) for k in keys]


def test_one_parsed_page_and_image_per_pdf_page(ingested: tuple[Settings, str]) -> None:
    settings, _ = ingested
    pages = load_pages(settings)
    store = LocalObjectStore(settings.data_dir / "bucket")

    assert [p.pdf_page for p in pages] == [1, 2, 3, 4, 5]
    assert all(store.exists(p.image_key) for p in pages)
    assert all(p.doc_id == "sample_pages_6_8_22_40_83" for p in pages)


def test_layout_items_keep_headings_text_and_picture_crops(ingested: tuple[Settings, str]) -> None:
    settings, _ = ingested
    chapter_one = load_pages(settings)[1]  # PDF page 8 of the book
    store = LocalObjectStore(settings.data_dir / "bucket")

    headings = [i.text for i in chapter_one.items if i.label == "section_header"]
    assert "CHAPTER I" in headings
    assert any("three principal ways" in i.text for i in chapter_one.items)
    pictures = [i for i in chapter_one.items if i.label == "picture"]
    assert len(pictures) == 2
    assert all(i.image_key and store.exists(i.image_key) for i in pictures)
    # top-left origin: the chapter heading sits above the body text
    body = next(i for i in chapter_one.items if "three principal ways" in i.text)
    heading = next(i for i in chapter_one.items if i.text == "CHAPTER I")
    assert heading.bbox.top < body.bbox.top


def test_run_and_metrics_are_recorded(ingested: tuple[Settings, str]) -> None:
    settings, run_id = ingested

    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        run = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        stages = {
            r["stage"]
            for r in conn.execute(
                "SELECT stage FROM stage_metrics WHERE run_id = ? AND name = 'duration_s'",
                (run_id,),
            )
        }

    assert run["status"] == "awaiting_review"
    assert run["doc_version"]
    assert {"source", "pages", "ocr"} <= stages
    assert json.loads(run["summary"])["pages_total"] == 5


def test_boxed_margin_note_is_read_as_text_not_kept_as_picture(
    ingested: tuple[Settings, str],
) -> None:
    settings, _ = ingested
    eye_chapter = load_pages(settings)[3]  # PDF page 40: "The loss of sight" is a dashed box

    texts = [i.text for i in eye_chapter.items if i.label == "text"]
    assert "The loss of sight" in texts
    assert sum(1 for i in eye_chapter.items if i.label == "picture") == 2


def test_clean_document_is_stored(ingested: tuple[Settings, str]) -> None:
    from core.models import CleanDocument

    settings, _ = ingested
    store = LocalObjectStore(settings.data_dir / "bucket")
    doc_key = next(k for k in store.list("parsed/") if k.endswith("/document.json"))

    document = CleanDocument.model_validate_json(store.get_bytes(doc_key))
    assert any("three principal ways" in b.text for b in document.blocks)
    assert store.exists(doc_key.replace("document.json", "document.md"))


def test_figures_are_described_and_stored(ingested: tuple[Settings, str]) -> None:
    from core.models import CleanDocument

    settings, _ = ingested
    store = LocalObjectStore(settings.data_dir / "bucket")
    doc_key = next(k for k in store.list("parsed/") if k.endswith("/document.json"))
    document = CleanDocument.model_validate_json(store.get_bytes(doc_key))

    towel = next(f for f in document.figures if f.figure_id == "fig30-31")
    assert towel.description and towel.description.startswith("Figure: FIGS. 30 and 31.")


def test_chunks_with_metadata_are_stored(ingested: tuple[Settings, str]) -> None:
    from core.models import Chunk

    settings, _ = ingested
    store = LocalObjectStore(settings.data_dir / "bucket")
    key = next(k for k in store.list("parsed/") if "/chunks/" in k and k.endswith(".jsonl"))
    chunks = [Chunk.model_validate_json(line) for line in store.get_bytes(key).splitlines()]

    # hierarchical (the book's strategy): children are searched, parents carry the metadata
    child = next(c for c in chunks if c.chunk_level == "child" and "three principal ways" in c.body)
    parent = next(c for c in chunks if c.chunk_id == child.parent_id)
    assert parent.chunk_level == "parent" and "three principal ways" in parent.body
    assert parent.summary == "summary" and parent.keywords == ["k"]
    assert child.summary == ""
    assert any(c.chunk_type == "figure" for c in chunks)
