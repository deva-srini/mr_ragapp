"""Index loader (spec §5.7): reads every document's active pointer, downloads and verifies the
snapshot into the API's own data folder, and swaps in new versions without failing queries.

Real local Chroma and real snapshots in temp folders; ingestion and the API use different data
folders, as on Fly."""

import threading
from datetime import UTC, datetime
from pathlib import Path

import chromadb
import pytest

from answer_engine.index_loader import IndexLoader
from core.config import Settings
from core.models import Chunk
from core.storage.chroma import create_index
from core.storage.object_store import LocalObjectStore
from core.storage.snapshot import (
    Manifest,
    active_pointer,
    manifest_key,
    pack,
    snapshot_key,
)


def chunk(doc_id: str, n: int, text: str) -> Chunk:
    return Chunk(
        chunk_id=f"p{n:03d}_s_01",
        doc_id=doc_id,
        doc_version="v",
        strategy="section",
        chunk_type="text",
        body=text,
        pdf_page_start=n,
        pdf_page_end=n,
        printed_pages=[],
        section_kind="chapter",
        heading_path="H",
        content_hash=str(n),
    )


def publish(
    store: LocalObjectStore, work: Path, doc_id: str, version: str, texts: list[str], live: bool
) -> Manifest:
    """What ingestion + approval leave in the object store."""
    chunks = [chunk(doc_id, i + 1, t) for i, t in enumerate(texts)]
    vectors = [[1.0, float(i), 0.5] for i in range(len(chunks))]
    index_dir = work / "chroma" / version
    create_index(index_dir, doc_id, chunks, vectors)
    archive = work / f"{version}.tar.gz"
    manifest = Manifest(
        index_version=version,
        doc_id=doc_id,
        doc_version="v",
        strategy="section",
        embed_model="fake-embed",
        chunk_count=len(chunks),
        chromadb_version=chromadb.__version__,
        sha256=pack(index_dir, archive),
        run_id=version,
        created_at=datetime.now(UTC).isoformat(),
    )
    store.put_file(snapshot_key(version), archive)
    store.put_bytes(manifest_key(version), manifest.model_dump_json().encode())
    if live:
        store.put_bytes(active_pointer(doc_id), manifest.model_dump_json().encode())
    return manifest


@pytest.fixture
def env(tmp_path: Path) -> tuple[LocalObjectStore, Path, IndexLoader]:
    store = LocalObjectStore(tmp_path / "bucket")
    api = Settings(data_dir=tmp_path / "api")  # the API machine's own volume
    return store, tmp_path / "ingest", IndexLoader(api, store)


def test_loads_every_documents_live_index(env) -> None:
    store, work, loader = env
    publish(store, work, "book", "book--section-1", ["germs", "air"], live=True)
    publish(store, work, "notes", "notes--section-1", ["water"], live=True)
    publish(store, work, "notes", "notes--section-2", ["staged"], live=False)

    loader.refresh()

    loaded = {i.doc_id: i for i in loader.current()}
    assert {d: i.index_version for d, i in loaded.items()} == {
        "book": "book--section-1",
        "notes": "notes--section-1",
    }
    assert [h.chunk_id for h in loaded["book"].query([1.0, 0.0, 0.5], k=1)] == ["p001_s_01"]


def test_a_corrupt_snapshot_is_refused_and_the_old_index_kept(env) -> None:
    store, work, loader = env
    publish(store, work, "book", "book--section-1", ["germs"], live=True)
    loader.refresh()
    bad = publish(store, work, "book", "book--section-2", ["new"], live=True)
    store.put_bytes(snapshot_key(bad.index_version), b"not the archive")

    loader.refresh()

    assert [i.index_version for i in loader.current()] == ["book--section-1"]
    assert "book" in loader.errors


def test_swapping_versions_never_fails_a_query(env) -> None:
    store, work, loader = env
    publish(store, work, "book", "book--section-1", ["one", "two"], live=True)
    publish(store, work, "book", "book--section-2", ["three", "four"], live=False)
    loader.refresh()
    failures: list[BaseException] = []
    stop = threading.Event()

    def query_forever() -> None:
        while not stop.is_set():
            try:
                for index in loader.current():
                    assert len(index.query([1.0, 0.0, 0.5], k=2)) == 2
            except BaseException as error:
                failures.append(error)

    readers = [threading.Thread(target=query_forever) for _ in range(4)]
    for reader in readers:
        reader.start()
    for n in range(10):  # flip the live version back and forth while queries run
        version = f"book--section-{1 + n % 2}"
        store.put_bytes(active_pointer("book"), store.get_bytes(manifest_key(version)))
        loader.refresh()
    stop.set()
    for reader in readers:
        reader.join()

    assert failures == []
    assert [i.index_version for i in loader.current()] == ["book--section-2"]


def test_a_document_whose_pointer_is_removed_is_unloaded(env) -> None:
    store, work, loader = env
    publish(store, work, "book", "book--section-1", ["germs"], live=True)
    loader.refresh()

    store.delete(active_pointer("book"))
    loader.refresh()

    assert loader.current() == []


def test_a_staged_version_can_be_opened_for_checking_without_going_live(env) -> None:
    store, work, loader = env
    publish(store, work, "book", "book--section-9", ["staged"], live=False)

    staged = loader.open_version("book--section-9")

    assert staged.index_version == "book--section-9"
    assert loader.current() == []


def test_hierarchical_index_serves_keyword_search_and_parents(env) -> None:
    store, work, loader = env
    version = "book--hierarchical-1"
    parent = chunk(
        "book", 9, "Windows. A window tent lets a sick person sleep outside."
    ).model_copy(update={"chunk_id": "p009_s_01_P", "chunk_level": "parent"})
    children = [
        chunk("book", i + 1, text).model_copy(
            update={"chunk_level": "child", "parent_id": parent.chunk_id}
        )
        for i, text in enumerate(["Windows.", "A window tent lets a sick person sleep outside."])
    ]
    index_dir = work / "chroma" / version
    create_index(index_dir, "book", children, [[1.0, 0.0, 0.5], [1.0, 1.0, 0.5]], [parent])
    archive = work / f"{version}.tar.gz"
    manifest = Manifest(
        index_version=version,
        doc_id="book",
        doc_version="v",
        strategy="hierarchical",
        embed_model="fake-embed",
        chunk_count=2,
        parent_count=1,
        chromadb_version=chromadb.__version__,
        sha256=pack(index_dir, archive),
        run_id="1",
        created_at=datetime.now(UTC).isoformat(),
    )
    store.put_file(snapshot_key(version), archive)
    store.put_bytes(manifest_key(version), manifest.model_dump_json().encode())
    store.put_bytes(active_pointer("book"), manifest.model_dump_json().encode())

    loader.refresh()
    [index] = loader.current()

    assert index.keyword("window tent", 1)[0][0].chunk_id == children[1].chunk_id
    assert index.parents([parent.chunk_id])[parent.chunk_id].body == parent.body
    assert index.chunk(parent.chunk_id) is not None and index.chunk("missing") is None
