"""Loads every document's live index for the API (spec §5.7, D-21).

For each `state/active/<doc_id>.json` pointer, the snapshot is downloaded into the API's own data
folder, checked against the manifest's sha256 and opened. New versions replace old ones by
swapping one immutable tuple, so a query that already holds the old indexes finishes on them.
A document whose new snapshot fails to load keeps its previous index."""

import logging
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from chromadb.api.models.Collection import Collection

from answer_engine.lexical import BM25
from core.config import Settings
from core.models import Chunk
from core.storage.chroma import Hit, get_chunks, open_collection, open_parents, query
from core.storage.object_store import ObjectStore, make_object_store
from core.storage.snapshot import ACTIVE_PREFIX, Manifest, manifest_key, snapshot_key, unpack

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LoadedIndex:
    """One document's live index: the searched collection, its BM25 index (built in memory
    when the index is opened) and, for the hierarchical strategy, the parents collection."""

    manifest: Manifest
    collection: Collection
    parents_collection: Collection | None = None
    chunks: tuple[Chunk, ...] = ()
    bm25: BM25 = field(default_factory=lambda: BM25([]))

    @classmethod
    def open(cls, manifest: Manifest, path: Path) -> "LoadedIndex":
        collection = open_collection(path, manifest.doc_id)
        chunks = tuple(get_chunks(collection))
        return cls(
            manifest,
            collection,
            open_parents(path, manifest.doc_id),
            chunks,
            BM25([c.text for c in chunks]),
        )

    @property
    def doc_id(self) -> str:
        return self.manifest.doc_id

    @property
    def index_version(self) -> str:
        return self.manifest.index_version

    @property
    def embed_model(self) -> str:
        return self.manifest.embed_model

    def query(self, embedding: list[float], k: int) -> list[Hit]:
        return query(self.collection, embedding, k)

    def keyword(self, text: str, k: int) -> list[tuple[Chunk, float]]:
        return [(self.chunks[i], score) for i, score in self.bm25.rank(text)[:k]]

    def parents(self, ids: Sequence[str]) -> dict[str, Chunk]:
        if self.parents_collection is None or not ids:
            return {}
        return {p.chunk_id: p for p in get_chunks(self.parents_collection, ids)}

    def chunk(self, chunk_id: str) -> Chunk | None:
        """A searched chunk or a parent, by id (for `GET /chunks/{id}`)."""
        for chunk in self.chunks:
            if chunk.chunk_id == chunk_id:
                return chunk
        return self.parents([chunk_id]).get(chunk_id)


@dataclass(frozen=True)
class FixedIndexes:
    """A fixed set of indexes, e.g. one staged version opened for checking."""

    indexes: tuple[LoadedIndex, ...]

    def current(self) -> list[LoadedIndex]:
        return list(self.indexes)


class IndexLoader:
    def __init__(self, settings: Settings, store: ObjectStore | None = None) -> None:
        self.data_dir = settings.data_dir
        self.store = store or make_object_store(settings)
        self._indexes: tuple[LoadedIndex, ...] = ()
        self._lock = threading.Lock()  # one refresh at a time; readers never wait
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.errors: dict[str, str] = {}  # doc_id -> why its latest pointer could not be loaded

    def current(self) -> list[LoadedIndex]:
        return list(self._indexes)

    def refresh(self) -> list[str]:
        """Load what the pointers say now; returns the doc_ids whose index changed."""
        with self._lock:
            loaded = {i.doc_id: i for i in self._indexes}
            fresh: dict[str, LoadedIndex] = {}
            errors: dict[str, str] = {}
            for key in self.store.list(ACTIVE_PREFIX):
                doc_id = Path(key).stem
                try:
                    manifest = Manifest.model_validate_json(self.store.get_bytes(key))
                    previous = loaded.get(doc_id)
                    if previous and previous.index_version == manifest.index_version:
                        fresh[doc_id] = previous
                    else:
                        fresh[doc_id] = self._open(manifest)
                except Exception as error:
                    log.exception("could not load the live index of %s", doc_id)
                    errors[doc_id] = str(error)
                    if doc_id in loaded:
                        fresh[doc_id] = loaded[doc_id]
            changed = sorted(
                d
                for d in fresh.keys() | loaded.keys()
                if d not in fresh
                or d not in loaded
                or fresh[d].index_version != loaded[d].index_version
            )
            self._indexes = tuple(fresh[d] for d in sorted(fresh))
            self.errors = errors
            return changed

    def open_version(self, index_version: str) -> LoadedIndex:
        """Open any published version, live or not (to check a staged index before approval)."""
        manifest = Manifest.model_validate_json(self.store.get_bytes(manifest_key(index_version)))
        return self._open(manifest)

    def start_polling(self, interval_s: float = 60.0) -> None:
        def poll() -> None:
            while not self._stop.wait(interval_s):
                self.refresh()

        self._stop.clear()
        self._thread = threading.Thread(target=poll, name="index-loader", daemon=True)
        self._thread.start()

    def stop_polling(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()

    def _open(self, manifest: Manifest) -> LoadedIndex:
        target = self.data_dir / "chroma" / manifest.index_version
        if not target.exists():  # not built on this machine: fetch and verify the snapshot
            archive = self.data_dir / "snapshots" / f"{manifest.index_version}.tar.gz"
            archive.parent.mkdir(parents=True, exist_ok=True)
            self.store.get_file(snapshot_key(manifest.index_version), archive)
            unpack(archive, target, expected_sha256=manifest.sha256)
            archive.unlink()
        return LoadedIndex.open(manifest, target)
