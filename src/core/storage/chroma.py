"""Local (embedded) Chroma: one folder per index version, written by ingestion, read by the API
(spec §5.7, D-19). Each document has its own index; the collection is named after its `doc_id`
(D-21). Embeddings are supplied by us, so Chroma never loads an embedding model."""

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


def create_index(
    path: Path, collection_name: str, chunks: list[Chunk], embeddings: list[list[float]]
) -> None:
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


def open_collection(path: Path, collection_name: str) -> Collection:
    client = chromadb.PersistentClient(path=path, settings=_CHROMA_SETTINGS)
    return client.get_collection(collection_name, embedding_function=None)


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
