"""Local (embedded) Chroma: one folder per index version, written by ingestion, read by the API
(spec §5.7, D-19). Each document has its own index; the collection is named after its `doc_id`
(D-21). Embeddings are supplied by us, so Chroma never loads an embedding model."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import chromadb
from chromadb.api.models.Collection import Collection
from chromadb.config import Settings as ChromaSettings

from core.models import Chunk

_CHROMA_SETTINGS = ChromaSettings(anonymized_telemetry=False)


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    distance: float  # cosine distance: 0 = identical

    @property
    def chunk_id(self) -> str:
        return self.chunk.chunk_id


PARENTS_SUFFIX = "__parents"


def create_index(
    path: Path,
    collection_name: str,
    chunks: list[Chunk],
    embeddings: list[list[float]],
    parents: Sequence[Chunk] = (),
) -> None:
    """`chunks` are searched; `parents` (hierarchical strategy) go into a sibling collection
    that is only read by id. Chroma needs a vector per record, so parents get a 1-dimensional
    placeholder."""
    client = chromadb.PersistentClient(path=path, settings=_CHROMA_SETTINGS)
    collection = client.create_collection(
        name=collection_name, configuration={"hnsw": {"space": "cosine"}}, embedding_function=None
    )
    collection.add(
        ids=[c.chunk_id for c in chunks],
        embeddings=embeddings,  # type: ignore[arg-type]
        documents=[c.body for c in chunks],  # the book's words; `text` is rebuilt from parts
        metadatas=[c.chroma_metadata() for c in chunks],  # type: ignore[arg-type]
    )
    if parents:
        client.create_collection(
            name=collection_name + PARENTS_SUFFIX, embedding_function=None
        ).add(
            ids=[p.chunk_id for p in parents],
            embeddings=[[1.0]] * len(parents),  # type: ignore[arg-type]
            documents=[p.body for p in parents],
            metadatas=[p.chroma_metadata() for p in parents],  # type: ignore[arg-type]
        )


def open_collection(path: Path, collection_name: str) -> Collection:
    client = chromadb.PersistentClient(path=path, settings=_CHROMA_SETTINGS)
    return client.get_collection(collection_name, embedding_function=None)


def open_parents(path: Path, collection_name: str) -> Collection | None:
    client = chromadb.PersistentClient(path=path, settings=_CHROMA_SETTINGS)
    names = {c.name for c in client.list_collections()}
    name = collection_name + PARENTS_SUFFIX
    return client.get_collection(name, embedding_function=None) if name in names else None


def get_chunks(collection: Collection, ids: Sequence[str] | None = None) -> list[Chunk]:
    """Chunks by id (all of them when `ids` is None), in the order Chroma returns them."""
    result = collection.get(
        ids=list(ids) if ids is not None else None, include=["documents", "metadatas"]
    )  # type: ignore[list-item]
    documents = result["documents"] or []
    metadatas = result["metadatas"] or []
    return [
        Chunk.from_chroma(document or "", metadata or {})
        for document, metadata in zip(documents, metadatas, strict=True)
    ]


def query(collection: Collection, embedding: list[float], k: int) -> list[Hit]:
    result = collection.query(
        query_embeddings=[embedding],  # type: ignore[arg-type]
        n_results=k,
        include=["documents", "metadatas", "distances"],  # type: ignore[list-item]
    )
    documents = (result["documents"] or [[]])[0]
    metadatas = (result["metadatas"] or [[]])[0]
    distances = (result["distances"] or [[]])[0]
    return [
        Hit(Chunk.from_chroma(document or "", metadata or {}), float(distance))
        for distance, document, metadata in zip(distances, documents, metadatas, strict=True)
    ]
