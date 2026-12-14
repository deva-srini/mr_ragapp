"""Retrieval (spec §6.4). Per (sub-)query and live document index: vector search, plus BM25
keyword search fused with it (`weighted`), keeping the best `top_k` candidates. All candidates
are reranked once by Cohere; the best `final_k` are kept and, for the hierarchical strategy,
replaced by their parents (de-duplicated, best first), which are what the model reads."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

import cohere

from answer_engine.lexical import weighted
from core import tracing
from core.config import Settings
from core.models import Chunk

Search = Literal["dense", "weighted"]


class SearchHit(Protocol):
    @property
    def chunk(self) -> Chunk: ...
    @property
    def distance(self) -> float: ...


class SearchableIndex(Protocol):
    @property
    def doc_id(self) -> str: ...
    @property
    def index_version(self) -> str: ...
    @property
    def embed_model(self) -> str: ...

    def query(self, embedding: list[float], k: int) -> Sequence[SearchHit]: ...

    def keyword(self, text: str, k: int) -> Sequence[tuple[Chunk, float]]:
        """BM25 over the searched chunks: (chunk, score), best first."""
        ...

    def parents(self, ids: Sequence[str]) -> dict[str, Chunk]: ...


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
    chunk: Chunk  # for the hierarchical strategy: the parent sent to the model
    index_version: str
    distance: float  # best cosine distance over the (sub-)queries (1.0 if found by BM25 only)
    score: float = 0.0  # rerank relevance, 0 to 1
    matched: tuple[str, ...] = ()  # ids of the searched chunks that led here (children)

    @property
    def chunk_id(self) -> str:
        return self.chunk.chunk_id

    @property
    def doc_id(self) -> str:
        return self.chunk.doc_id


class CohereQueryEmbedder:
    def __init__(self, model: str, client: cohere.ClientV2) -> None:
        self.model = model
        self.client = client

    def embed_query(self, text: str) -> list[float]:
        with tracing.observation(
            "embed-query", as_type="embedding", model=self.model, input=text
        ) as embedding:
            response = self.client.embed(
                model=self.model,
                input_type="search_query",
                texts=[text],
                embedding_types=["float"],
            )
            tokens = _billed(response, "input_tokens")
            embedding.update(usage_details={"input": tokens} if tokens is not None else None)
        return (response.embeddings.float_ or [[]])[0]


class CohereReranker:
    def __init__(self, model: str, client: cohere.ClientV2) -> None:
        self.model = model
        self.client = client

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        with tracing.observation(
            "rerank-passages",
            as_type="retriever",
            input={"query": query, "documents": len(documents), "top_n": top_n},
            metadata={"model": self.model},
        ) as rerank:
            response = self.client.rerank(
                model=self.model, query=query, documents=documents, top_n=top_n
            )
            ranked = [(r.index, r.relevance_score) for r in response.results]
            rerank.update(
                output=[{"document": i, "relevance": round(s, 4)} for i, s in ranked],
                metadata={"model": self.model, "search_units": _billed(response, "search_units")},
            )
        return ranked


def _billed(response: object, unit: str) -> int | None:
    """Units Cohere billed for a call (embed: input_tokens, rerank: search_units)."""
    value = getattr(getattr(getattr(response, "meta", None), "billed_units", None), unit, None)
    return int(value) if value is not None else None


@dataclass(frozen=True)
class _Candidate:
    chunk: Chunk
    index: SearchableIndex
    distance: float


class Retriever:
    def __init__(
        self,
        indexes: IndexSource,
        embedder: QueryEmbedder,
        reranker: Reranker,
        top_k: int,
        final_k: int,
        search: Search = "dense",
        dense_weight: float = 0.7,
        fusion_depth: int = 100,
        rerank_each_query: bool = False,
    ) -> None:
        self.indexes = indexes
        self.embedder = embedder
        self.reranker = reranker
        self.top_k = top_k
        self.final_k = final_k
        self.search = search
        self.dense_weight = dense_weight
        self.fusion_depth = fusion_depth
        self.rerank_each_query = rerank_each_query

    def _candidates(self, queries: Sequence[str]) -> list[_Candidate]:
        # Take the indexes once, so a swap in the middle of a request can't mix versions.
        indexes = [i for i in self.indexes.current() if i.embed_model == self.embedder.model]
        found: dict[tuple[str, str], _Candidate] = {}
        for text in queries:
            embedding = self.embedder.embed_query(text)
            for index in indexes:
                for chunk, distance in self._search(index, text, embedding):
                    key = (index.doc_id, chunk.chunk_id)
                    if key not in found or distance < found[key].distance:
                        found[key] = _Candidate(chunk, index, distance)
        return sorted(found.values(), key=lambda c: c.distance)

    def _search(
        self, index: SearchableIndex, text: str, embedding: list[float]
    ) -> list[tuple[Chunk, float]]:
        if self.search == "dense":
            return [(h.chunk, h.distance) for h in index.query(embedding, self.top_k)]
        hits = index.query(embedding, self.fusion_depth)
        keyword = index.keyword(text, self.fusion_depth)
        chunks = {h.chunk.chunk_id: h.chunk for h in hits} | {c.chunk_id: c for c, _ in keyword}
        distance = {h.chunk.chunk_id: h.distance for h in hits}
        order = weighted(
            {h.chunk.chunk_id: 1 - h.distance for h in hits},
            {c.chunk_id: score for c, score in keyword},
            self.dense_weight,
        )
        return [(chunks[i], distance.get(i, 1.0)) for i in order[: self.top_k]]

    def retrieve(self, query: str, extra_queries: Sequence[str] = ()) -> list[RetrievedChunk]:
        """The best chunks for `query` (parents, for the hierarchical strategy). `extra_queries`
        (sub-queries, rewrites) widen the candidate pool; everything is reranked against
        `query`."""
        pool = self._candidates([query, *extra_queries])
        if not pool:
            return []
        documents = [c.chunk.text for c in pool]
        if self.rerank_each_query and extra_queries:
            scores: dict[int, float] = {}
            for text in [query, *extra_queries]:
                for i, score in self.reranker.rerank(text, documents, top_n=len(documents)):
                    scores[i] = max(scores.get(i, 0.0), score)
            ranked = sorted(scores.items(), key=lambda s: -s[1])
        else:
            ranked = self.reranker.rerank(query, documents, top_n=self.final_k)
        best = [(pool[i], score) for i, score in ranked[: self.final_k]]
        parents = _parents(best)
        results: dict[tuple[str, str], RetrievedChunk] = {}
        for candidate, score in best:
            key_id = candidate.chunk.parent_id or candidate.chunk.chunk_id
            shown = parents.get((candidate.index.index_version, key_id), candidate.chunk)
            key = (candidate.index.doc_id, shown.chunk_id)
            if key in results:  # a sibling already brought this parent in at a higher rank
                earlier = results[key]
                results[key] = RetrievedChunk(
                    earlier.chunk,
                    earlier.index_version,
                    min(earlier.distance, candidate.distance),
                    earlier.score,
                    (*earlier.matched, candidate.chunk.chunk_id),
                )
                continue
            results[key] = RetrievedChunk(
                shown,
                candidate.index.index_version,
                candidate.distance,
                score,
                (candidate.chunk.chunk_id,),
            )
        return list(results.values())


def _parents(best: Sequence[tuple[_Candidate, float]]) -> dict[tuple[str, str], Chunk]:
    """Fetch each index's parents once."""
    wanted: dict[str, tuple[SearchableIndex, list[str]]] = {}
    for candidate, _ in best:
        if candidate.chunk.parent_id:
            index = candidate.index
            wanted.setdefault(index.index_version, (index, []))[1].append(candidate.chunk.parent_id)
    return {
        (version, parent_id): parent
        for version, (index, ids) in wanted.items()
        for parent_id, parent in index.parents(list(dict.fromkeys(ids))).items()
    }


def retriever_from_settings(settings: Settings, indexes: IndexSource) -> Retriever:
    client = cohere.ClientV2(
        api_key=settings.cohere_api_key.get_secret_value() if settings.cohere_api_key else None
    )
    r = settings.retrieval
    return Retriever(
        indexes,
        CohereQueryEmbedder(settings.models.embed, client),
        CohereReranker(settings.models.rerank, client),
        top_k=r.top_k,
        final_k=r.final_k,
        search=r.search,
        dense_weight=r.dense_weight,
        fusion_depth=r.fusion_depth,
        rerank_each_query=r.rerank_each_query,
    )
