"""Local Chroma index, snapshot round trip, review and activation (spec §5.7, §5.9).

Real Chroma in a temp folder; a deterministic fake embedder instead of Cohere."""

import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip("docling")

from core.config import Settings
from core.models import Chunk
from core.storage.chroma import open_collection, query
from core.storage.object_store import LocalObjectStore
from core.storage.snapshot import Manifest, active_pointer, unpack
from core.storage.sqlite import connect
from ingestion.documents import pipeline_for
from ingestion.enrich import ChunkMetadata
from ingestion.figures import FigureDescription
from ingestion.pipeline import IngestionServices
from ingestion.profile import DocumentProfile, load_profile
from ingestion.review import ReviewError, activate, approve, reject
from ingestion.runs import INGESTION_DDL

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pdf" / "sample_pages_6_8_22_40_83.pdf"
BOOK = load_profile("principles_of_public_health")
SAMPLE = BOOK.model_copy(update={"doc_id": "sample_pages", "source": FIXTURE})
POINTER = active_pointer("sample_pages")


def fake_vector(text: str, dims: int = 16) -> list[float]:
    digest = hashlib.sha256(text.encode()).digest()
    return [b / 255 for b in digest[:dims]]


class FakeEmbedder:
    model = "fake-embed"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [fake_vector(t) for t in texts]


class FakeDescriber:
    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription:
        return FigureDescription(description=f"Figure: {caption}", visible_elements=[])


class FakeEnricher:
    def enrich(self, chunk: Chunk) -> ChunkMetadata:
        return ChunkMetadata(summary="s", keywords=["k"], questions=["q?"])


SERVICES = IngestionServices(
    describer=FakeDescriber(), enricher=FakeEnricher(), embedder=FakeEmbedder()
)


def ingest(settings: Settings, profile: DocumentProfile = SAMPLE, review: bool = True) -> str:
    pipeline = pipeline_for(BOOK.doc_id, settings, SERVICES, profile=profile)
    return pipeline.run(review=review)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


def run_status(settings: Settings, run_id: str) -> dict:
    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return {"status": row["status"], **json.loads(row["summary"])}


def test_run_stops_for_review_with_a_staged_snapshot(settings: Settings) -> None:
    run_id = ingest(settings)
    run = run_status(settings, run_id)
    store = LocalObjectStore(settings.data_dir / "bucket")

    assert run["status"] == "awaiting_review"
    assert run["index_version"].startswith("sample_pages--hierarchical-")
    manifest = Manifest.model_validate_json(store.get_bytes(f"indexes/{run['index_version']}.json"))
    assert manifest.chunk_count > 0 and manifest.embed_model == "fake-embed"
    assert store.exists(f"indexes/{run['index_version']}.tar.gz")
    assert not store.exists(POINTER)


def test_snapshot_round_trip_returns_the_same_results(settings: Settings, tmp_path: Path) -> None:
    run_id = ingest(settings)
    version = run_status(settings, run_id)["index_version"]
    store = LocalObjectStore(settings.data_dir / "bucket")
    vector = fake_vector("germs in milk")

    original = query(
        open_collection(settings.data_dir / "chroma" / version, "sample_pages"), vector, k=5
    )
    archive = tmp_path / "download.tar.gz"
    store.get_file(f"indexes/{version}.tar.gz", archive)
    manifest = Manifest.model_validate_json(store.get_bytes(f"indexes/{version}.json"))
    restored_dir = unpack(archive, tmp_path / "restored", expected_sha256=manifest.sha256)
    restored = query(open_collection(restored_dir, "sample_pages"), vector, k=5)

    assert [r.chunk_id for r in restored] == [r.chunk_id for r in original]
    assert len(original) == 5


def test_approve_activates_and_reject_cleans_up(settings: Settings) -> None:
    store = LocalObjectStore(settings.data_dir / "bucket")
    first = ingest(settings)
    approve(first, settings)

    pointer = Manifest.model_validate_json(store.get_bytes(POINTER))
    assert run_status(settings, first)["status"] == "approved"
    assert pointer.index_version == run_status(settings, first)["index_version"]

    second = ingest(settings)
    second_version = run_status(settings, second)["index_version"]
    reject(second, settings, reason="testing")

    assert run_status(settings, second)["status"] == "rejected"
    assert not store.exists(f"indexes/{second_version}.tar.gz")
    assert (
        Manifest.model_validate_json(store.get_bytes(POINTER)).index_version
        == pointer.index_version
    )
    with pytest.raises(ReviewError):
        approve(second, settings)  # a rejected run cannot be approved


def test_skipping_review_is_refused_in_prod(tmp_path: Path) -> None:
    prod = Settings(env="prod", data_dir=tmp_path / "data")

    with pytest.raises(ReviewError):
        ingest(prod, review=False)


def test_each_document_has_its_own_index_and_pointer(settings: Settings) -> None:
    store = LocalObjectStore(settings.data_dir / "bucket")
    other = SAMPLE.model_copy(update={"doc_id": "other_pages"})
    first = ingest(settings)
    approve(first, settings)
    live = store.get_bytes(POINTER)

    second = ingest(settings, profile=other)
    approve(second, settings)

    assert store.get_bytes(POINTER) == live  # approving another document left this one alone
    other_pointer = Manifest.model_validate_json(store.get_bytes(active_pointer("other_pages")))
    assert other_pointer.doc_id == "other_pages"
    version = other_pointer.index_version
    assert open_collection(settings.data_dir / "chroma" / version, "other_pages").count() > 0


def test_rollback_only_to_an_approved_version(settings: Settings) -> None:
    store = LocalObjectStore(settings.data_dir / "bucket")
    first = ingest(settings)
    approve(first, settings)
    first_version = run_status(settings, first)["index_version"]
    second = ingest(settings)
    second_version = run_status(settings, second)["index_version"]

    with pytest.raises(ReviewError):
        activate("sample_pages", second_version, settings)  # still awaiting review
    with pytest.raises(ReviewError):
        activate("other_pages", first_version, settings)  # another document's index

    approve(second, settings)
    activate("sample_pages", first_version, settings)
    pointer = Manifest.model_validate_json(store.get_bytes(POINTER))
    assert pointer.index_version == first_version
