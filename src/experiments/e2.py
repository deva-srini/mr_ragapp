"""E2: chunking strategy x search type (pre-registered in
docs/experiments/E2-chunking-and-search.md).

For each chunking strategy the chunks are embedded (cached), searched in memory with exact
cosine and BM25, fused, reranked by Cohere and scored against the golden evidence quotes.
Cohere scores each document against the query on its own, so each (strategy, query) pair is
reranked once over the union of all candidate pools, and every score is cached."""

import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import product

import cohere
import numpy as np

from answer_engine.lexical import BM25, rrf, weighted
from core.config import Settings
from core.llm import client_from_settings
from core.models import Chunk, CleanDocument
from core.prompts import load_prompt
from core.storage.object_store import ObjectStore, make_object_store
from core.storage.snapshot import Manifest, active_pointer
from evaluation.golden import GOLDEN_PATH, RetrievalTurn, load_golden, retrieval_turns
from experiments.metrics import quote_found, recall, reciprocal_rank
from experiments.tracking import ItemScore, record_run
from ingestion.chunking.common import estimate_tokens
from ingestion.chunking.section import chunk_section
from ingestion.chunking.strategies import (
    chunk_fixed,
    chunk_hierarchical,
    chunk_paragraph,
    chunk_section_ctx,
    chunk_semantic,
)
from ingestion.claude import ClaudeContextWriter
from ingestion.embed import CohereEmbedder, embed_chunks, embed_texts
from ingestion.profile import load_profile

EXPERIMENT = "E2"
STRATEGIES = ("section", "paragraph", "fixed", "hierarchical", "semantic", "section_ctx")
SEARCHES = ("dense", "bm25", "rrf", "w0.3", "w0.5", "w0.7")
POOLS = (20, 40)
FINAL_K = 8
FUSION_DEPTH = 100  # weighted fusion normalises each list over its own top 100


@dataclass(frozen=True)
class ChunkSet:
    """What a strategy searches, and what the model receives for each search hit."""

    strategy: str
    search_units: list[Chunk]
    context_of: dict[str, list[Chunk]]  # search unit id -> chunks sent to the model


@dataclass
class TurnResult:
    quote_recall: float
    page_recall: float
    mrr: float
    pool_quote_recall: float
    tokens: int
    norerank_quote_recall: float
    final_ids: list[str]


class CachedCohere:
    def __init__(self, settings: Settings, store: ObjectStore) -> None:
        key = settings.cohere_api_key
        self.client = cohere.ClientV2(api_key=key.get_secret_value() if key else None)
        self.store = store
        self.embed_model = settings.models.embed
        self.rerank_model = settings.models.rerank
        self.rerank_calls = 0

    def embed_query(self, text: str) -> np.ndarray:
        key = f"cache/query_embeddings/{self.embed_model}/{_digest(text)}.json"
        if not self.store.exists(key):
            response = self.client.embed(
                model=self.embed_model,
                input_type="search_query",
                texts=[text],
                embedding_types=["float"],
            )
            self.store.put_bytes(key, json.dumps((response.embeddings.float_ or [[]])[0]).encode())
        return _unit(np.array(json.loads(self.store.get_bytes(key))))

    def rerank(self, query: str, documents: Sequence[str]) -> list[float]:
        """Relevance of each document to the query; only uncached pairs are sent."""
        keys = [
            f"cache/rerank/{self.rerank_model}/{_digest(query + '\n' + d)}.json" for d in documents
        ]
        missing = [i for i, k in enumerate(keys) if not self.store.exists(k)]
        if missing:
            self.rerank_calls += 1
            response = self.client.rerank(
                model=self.rerank_model,
                query=query,
                documents=[documents[i] for i in missing],
                top_n=len(missing),
            )
            for result in response.results:
                self.store.put_bytes(
                    keys[missing[result.index]], json.dumps(result.relevance_score).encode()
                )
        return [json.loads(self.store.get_bytes(k)) for k in keys]


def build_chunk_sets(
    doc: CleanDocument, settings: Settings, store: ObjectStore, embedder: CohereEmbedder
) -> list[ChunkSet]:
    indexable = frozenset(load_profile(doc.doc_id).chunking.indexable_sections)

    def flat(strategy: str, chunks: list[Chunk]) -> ChunkSet:
        return ChunkSet(strategy, chunks, {c.chunk_id: [c] for c in chunks})

    children, parents = chunk_hierarchical(doc, indexable)
    parent_of = {p.chunk_id: p for p in parents}
    writer = ClaudeContextWriter(
        settings.models.metadata,
        load_prompt("chunk_context.v1"),
        store,
        client_from_settings(settings),
    )
    return [
        flat("section", chunk_section(doc, indexable_sections=indexable)),
        flat("paragraph", chunk_paragraph(doc, indexable)),
        flat("fixed", chunk_fixed(doc, indexable)),
        ChunkSet(
            "hierarchical",
            children,
            {c.chunk_id: [parent_of[c.parent_id] if c.parent_id else c] for c in children},
        ),
        flat(
            "semantic",
            chunk_semantic(doc, lambda texts: embed_texts(texts, store, embedder), indexable),
        ),
        flat("section_ctx", chunk_section_ctx(doc, writer, indexable)),
    ]


def candidate_pools(
    dense: np.ndarray, bm25: list[tuple[int, float]]
) -> dict[tuple[str, int], list[int]]:
    """Candidate ids (indexes into the chunk list), best first, per (search, pool size)."""
    dense_order = [int(i) for i in np.argsort(-dense)]
    bm25_order = [i for i, _ in bm25]
    dense_top = {i: float(dense[i]) for i in dense_order[:FUSION_DEPTH]}
    bm25_top = dict(bm25[:FUSION_DEPTH])
    orders = {
        "dense": dense_order,
        "bm25": bm25_order,
        "rrf": rrf([dense_order, bm25_order]),
        **{f"w{w}": weighted(dense_top, bm25_top, w) for w in (0.3, 0.5, 0.7)},
    }
    return {(s, pool): orders[s][:pool] for s, pool in product(SEARCHES, POOLS)}


def score_turn(
    turn: RetrievalTurn, chunk_set: ChunkSet, pool: list[int], rerank: dict[int, float]
) -> TurnResult:
    units = chunk_set.search_units
    final = sorted(pool, key=lambda i: -rerank[i])[:FINAL_K]
    no_rerank = pool[:FINAL_K]

    def context(ids: Sequence[int]) -> list[Chunk]:
        seen: dict[str, Chunk] = {}
        for i in ids:
            for chunk in chunk_set.context_of[units[i].chunk_id]:
                seen.setdefault(chunk.chunk_id, chunk)
        return list(seen.values())

    def quote_hits(chunks: Sequence[Chunk]) -> list[bool]:
        texts = [t for c in chunks for t in c.quotable_texts()]
        return [quote_found(e.quote, texts) for e in turn.evidence]

    sent = context(final)
    pages = {e.pdf_page for e in turn.evidence}
    covered = [set(range(c.pdf_page_start, c.pdf_page_end + 1)) for c in sent]
    return TurnResult(
        quote_recall=recall(quote_hits(sent)),
        page_recall=len(pages & set().union(*covered)) / len(pages) if covered else 0.0,
        mrr=reciprocal_rank([bool(pages & c) for c in covered]),
        pool_quote_recall=recall(quote_hits(context(pool))),
        tokens=sum(estimate_tokens(c.text) for c in sent),
        norerank_quote_recall=recall(quote_hits(context(no_rerank))),
        final_ids=[c.chunk_id for c in sent],
    )


def run(settings: Settings, doc_id: str, log: Callable[[str], None] = print) -> list[str]:
    store = make_object_store(settings)
    manifest = Manifest.model_validate_json(store.get_bytes(active_pointer(doc_id)))
    doc = CleanDocument.model_validate_json(
        store.get_bytes(f"parsed/{doc_id}/{manifest.doc_version}/document.json")
    )
    golden = load_golden()
    turns = retrieval_turns(golden)
    cohere_cache = CachedCohere(settings, store)
    embedder = CohereEmbedder(settings.models.embed, cohere_cache.client)
    queries = {t.turn_id: cohere_cache.embed_query(t.query) for t in turns}
    run_ids: list[str] = []
    for chunk_set in build_chunk_sets(doc, settings, store, embedder):
        started = time.monotonic()
        units = chunk_set.search_units
        matrix = np.array([_unit(np.array(v)) for v in embed_chunks(units, store, embedder)])
        bm25 = BM25([c.text for c in units])
        results: dict[tuple[str, int], dict[str, TurnResult]] = {}
        for turn in turns:
            pools = candidate_pools(matrix @ queries[turn.turn_id], bm25.rank(turn.query))
            union = sorted({i for ids in pools.values() for i in ids})
            scores = cohere_cache.rerank(turn.query, [units[i].text for i in union])
            rerank = dict(zip(union, scores, strict=True))
            for config, pool in pools.items():
                results.setdefault(config, {})[turn.turn_id] = score_turn(
                    turn, chunk_set, pool, rerank
                )
        elapsed = time.monotonic() - started
        for (search, pool_size), per_turn in results.items():
            arm = f"{chunk_set.strategy}|{search}|{pool_size}"
            run_ids.append(
                _record(
                    arm,
                    chunk_set,
                    search,
                    pool_size,
                    per_turn,
                    golden.status,
                    manifest.index_version,
                    elapsed / len(results),
                    settings,
                )
            )
        log(f"{chunk_set.strategy}: {len(units)} search units, {elapsed:.1f}s")
    log(f"rerank calls sent to Cohere this run: {cohere_cache.rerank_calls}")
    return run_ids


def _record(
    arm: str,
    chunk_set: ChunkSet,
    search: str,
    pool_size: int,
    per_turn: dict[str, TurnResult],
    golden_status: str,
    index_version: str,
    duration_s: float,
    settings: Settings,
) -> str:
    def mean(field: str) -> float:
        return float(np.mean([getattr(r, field) for r in per_turn.values()]))

    metrics = {
        name: mean(name)
        for name in (
            "quote_recall",
            "page_recall",
            "mrr",
            "pool_quote_recall",
            "tokens",
            "norerank_quote_recall",
        )
    }
    metrics["search_units"] = float(len(chunk_set.search_units))
    items = [
        ItemScore(
            turn_id, name, float(getattr(r, name)), r.final_ids if name == "quote_recall" else ()
        )
        for turn_id, r in per_turn.items()
        for name in ("quote_recall", "page_recall", "mrr", "tokens")
    ]
    config = {
        "strategy": chunk_set.strategy,
        "search": search,
        "pool": pool_size,
        "final_k": FINAL_K,
        "rerank": settings.models.rerank,
        "embed": settings.models.embed,
        "golden": str(GOLDEN_PATH),
    }
    return record_run(
        EXPERIMENT, arm, config, metrics, items, golden_status, index_version, duration_s
    )


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / np.linalg.norm(vector)
