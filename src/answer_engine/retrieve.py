"""Retrieval (spec §6.4): embed each (sub-)query, take the top-k from every active document
index, merge and de-duplicate, then rerank all candidates once with Cohere and keep the best."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import cohere

from core.config import Settings


class SearchHit(Protocol):
    @property
    def chunk_id(self) -> str: ...
    @property
    def distance(self) -> float: ...
    @property
    def document(self) -> str: ...
    @property
    def metadata(self) -> dict[str, Any]: ...


class SearchableIndex(Protocol):
    @property
    def doc_id(self) -> str: ...
    @property
    def index_version(self) -> str: ...
    @property
    def embed_model(self) -> str: ...

    def query(self, embedding: list[float], k: int) -> Sequence[SearchHit]: ...


class IndexSource(Protocol):
    def current(self) -> Sequence[SearchableIndex]: ...


class QueryEmbedder(Protocol):
    model: str

    def embed_query(self, text: str) -> list[float]: ...


class Reranker(Protocol):
    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        """(index into `documents`, relevance score), best first."""
        ...


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    index_version: str
    text: str  # what was embedded: heading path, side-notes, body, figure descriptions
    metadata: dict[str, Any]
    distance: float  # best cosine distance over the (sub-)queries
    score: float = 0.0  # rerank relevance, 0 to 1


class CohereQueryEmbedder:
    def __init__(self, model: str, client: cohere.ClientV2) -> None:
        self.model = model
        self.client = client

    def embed_query(self, text: str) -> list[float]:
        response = self.client.embed(
            model=self.model,
            input_type="search_query",
            texts=[text],
            embedding_types=["float"],
        )
        return (response.embeddings.float_ or [[]])[0]


class CohereReranker:
    def __init__(self, model: str, client: cohere.ClientV2) -> None:
        self.model = model
        self.client = client

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        response = self.client.rerank(
            model=self.model, query=query, documents=documents, top_n=top_n
        )
        return [(r.index, r.relevance_score) for r in response.results]


class Retriever:
    def __init__(
        self,
        indexes: IndexSource,
        embedder: QueryEmbedder,
        reranker: Reranker,
        top_k: int,
        final_k: int,
    ) -> None:
        self.indexes = indexes
        self.embedder = embedder
        self.reranker = reranker
        self.top_k = top_k
        self.final_k = final_k

    def candidates(self, queries: Sequence[str]) -> list[RetrievedChunk]:
        """Top-k per query per index, de-duplicated by (doc_id, chunk_id), closest first."""
        # Take the indexes once, so a swap in the middle of a request can't mix versions.
        indexes = [i for i in self.indexes.current() if i.embed_model == self.embedder.model]
        found: dict[tuple[str, str], RetrievedChunk] = {}
        for text in queries:
            embedding = self.embedder.embed_query(text)
            for index in indexes:
                for hit in index.query(embedding, self.top_k):
                    key = (index.doc_id, hit.chunk_id)
                    if key not in found or hit.distance < found[key].distance:
                        found[key] = RetrievedChunk(
                            chunk_id=hit.chunk_id,
                            doc_id=index.doc_id,
                            index_version=index.index_version,
                            text=hit.document,
                            metadata=hit.metadata,
                            distance=hit.distance,
                        )
        return sorted(found.values(), key=lambda c: c.distance)

    def retrieve(self, query: str, extra_queries: Sequence[str] = ()) -> list[RetrievedChunk]:
        """The `final_k` best chunks for `query`; `extra_queries` (sub-queries, rewrites) widen
        the candidate pool, and everything is reranked against `query`."""
        pool = self.candidates([query, *extra_queries])
        if not pool:
            return []
        ranked = self.reranker.rerank(query, [c.text for c in pool], top_n=self.final_k)
        return [
            RetrievedChunk(**{**pool[i].__dict__, "score": score})
            for i, score in ranked[: self.final_k]
        ]


def retriever_from_settings(settings: Settings, indexes: IndexSource) -> Retriever:
    client = cohere.ClientV2(
        api_key=settings.cohere_api_key.get_secret_value() if settings.cohere_api_key else None
    )
    return Retriever(
        indexes,
        CohereQueryEmbedder(settings.models.embed, client),
        CohereReranker(settings.models.rerank, client),
        top_k=settings.retrieval.top_k,
        final_k=settings.retrieval.final_k,
    )
