"""A document laid out nothing like the book runs through the generic pipeline with a minimal
profile (spec §5.0): born-digital, numbered headings, running header, no side-notes or labels.

Needs the `ingest` extra. The PDF is written by scripts/make_generic_sample.py."""

from pathlib import Path

import pytest

pytest.importorskip("docling")

from core.config import Settings
from core.models import Chunk, CleanDocument
from core.storage.object_store import LocalObjectStore
from ingestion.documents import pipeline_for
from ingestion.enrich import ChunkMetadata
from ingestion.figures import FigureDescription
from ingestion.pipeline import IngestionPipeline, IngestionServices

PROFILES = Path(__file__).parents[1] / "fixtures" / "documents"


class FakeDescriber:
    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription:
        return FigureDescription(description=caption, visible_elements=[])


class FakeEnricher:
    def enrich(self, chunk: Chunk) -> ChunkMetadata:
        return ChunkMetadata(summary="s", keywords=[], questions=[])


class FakeEmbedder:
    model = "fake-embed"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, float(len(t) % 5), 0.5] for t in texts]


@pytest.fixture(scope="module")
def ingested(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[IngestionPipeline, LocalObjectStore]:
    settings = Settings(data_dir=tmp_path_factory.mktemp("data"))
    services = IngestionServices(FakeDescriber(), FakeEnricher(), FakeEmbedder())
    pipeline = pipeline_for("generic_sample", settings, services, profiles_dir=PROFILES)
    pipeline.run()
    return pipeline, LocalObjectStore(settings.data_dir / "bucket")


def stored[T](store: LocalObjectStore, suffix: str, model: type[T]) -> list[T]:
    key = next(k for k in store.list("parsed/generic_sample/") if k.endswith(suffix))
    return [model.model_validate_json(line) for line in store.get_bytes(key).splitlines()]  # type: ignore[attr-defined]


def test_documents_without_a_subclass_use_the_base_pipeline(ingested) -> None:
    pipeline, _ = ingested
    assert type(pipeline) is IngestionPipeline


def test_headings_become_body_sections_and_page_clutter_is_gone(ingested) -> None:
    _, store = ingested
    [document] = stored(store, "/document.json", CleanDocument)

    assert {b.section_kind for b in document.blocks} == {"body"}
    paths = [b.heading_path for b in document.blocks if b.kind == "paragraph"]
    assert paths[0] == "1 Sources of Water" and paths[-1] == "3 Storage"
    texts = " ".join(b.text for b in document.blocks)
    assert "Field Notes - draft" not in texts  # running header


def test_chunks_cite_the_right_pages(ingested) -> None:
    _, store = ingested
    chunks = stored(store, "/chunks/section.jsonl", Chunk)

    by_heading = {c.heading_path: c for c in chunks}
    assert by_heading["2 Boiling"].pdf_page_start == 1
    assert by_heading["3 Storage"].pdf_page_start == 2
    assert "Boiling water for five minutes" in by_heading["2 Boiling"].body
    assert all(c.doc_id == "generic_sample" for c in chunks)
