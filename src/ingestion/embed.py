"""Chunk embeddings with Cohere embed-v4.0 (spec §3), cached by text so unchanged chunks are
never embedded twice."""

import hashlib
import json
from collections.abc import Sequence
from typing import Protocol

import cohere

from core.models import Chunk
from core.storage.object_store import ObjectStore

BATCH_SIZE = 96  # Cohere's limit on texts per embed request


class DocumentEmbedder(Protocol):
    model: str

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class CohereEmbedder:
    def __init__(self, model: str, client: cohere.ClientV2):
        self.model = model
        self.client = client

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            response = self.client.embed(
                model=self.model,
                input_type="search_document",
                texts=texts[start : start + BATCH_SIZE],
                embedding_types=["float"],
            )
            vectors.extend(response.embeddings.float_ or [])
        return vectors


def embed_chunks(
    chunks: Sequence[Chunk], store: ObjectStore, embedder: DocumentEmbedder
) -> list[list[float]]:
    return embed_texts([c.text for c in chunks], store, embedder)


def embed_texts(
    texts: Sequence[str], store: ObjectStore, embedder: DocumentEmbedder
) -> list[list[float]]:
    keys = [
        f"cache/embeddings/{embedder.model}/{hashlib.sha256(t.encode()).hexdigest()[:32]}.json"
        for t in texts
    ]
    missing = list(dict.fromkeys(i for i, key in enumerate(keys) if not store.exists(key)))
    if missing:
        fresh = embedder.embed_documents([texts[i] for i in missing])
        for i, vector in zip(missing, fresh, strict=True):
            store.put_bytes(keys[i], json.dumps(vector).encode())
    return [json.loads(store.get_bytes(key)) for key in keys]
