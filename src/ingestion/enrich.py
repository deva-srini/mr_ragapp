"""Chunk metadata from Claude Sonnet: summary, keywords, questions (spec §5.6)."""

import hashlib
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from pydantic import BaseModel

from core.models import Chunk
from core.storage.object_store import ObjectStore


class ChunkMetadata(BaseModel):
    summary: str  # at most 40 words
    keywords: list[str]  # 5 to 10 search terms
    questions: list[str]  # 2 or 3 questions this passage answers


class ChunkEnricher(Protocol):
    def enrich(self, chunk: Chunk) -> ChunkMetadata: ...


def enrich_chunks(
    chunks: Sequence[Chunk],
    store: ObjectStore,
    enricher: ChunkEnricher,
    prompt_version: str,
    model: str,
    workers: int = 6,
) -> list[Chunk]:
    """Add metadata to text chunks. Results are cached by chunk text, prompt and model, so an
    unchanged chunk is never sent again (re-runs, incremental updates)."""

    def one(chunk: Chunk) -> Chunk:
        if chunk.chunk_type != "text" or chunk.chunk_level == "child":
            return chunk  # children are never shown; their parents carry the metadata
        digest = hashlib.sha256(f"{prompt_version}\n{model}\n{chunk.text}".encode()).hexdigest()
        cache_key = f"cache/chunk_metadata/{digest[:32]}.json"
        if store.exists(cache_key):
            metadata = ChunkMetadata.model_validate_json(store.get_bytes(cache_key))
        else:
            metadata = enricher.enrich(chunk)
            store.put_bytes(cache_key, metadata.model_dump_json().encode())
        return chunk.model_copy(update=metadata.model_dump())

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, chunks))
