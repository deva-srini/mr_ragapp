"""Retriever (spec §6.4): search every active document index, merge, de-duplicate, rerank once."""

from dataclasses import dataclass, field
from typing import Any

from answer_engine.retrieve import Retriever
from core.models import Chunk


@dataclass
class FakeHit:
    chunk: Chunk
    distance: float


@dataclass
class FakeIndex:
    doc_id: str
    index_version: str
    hits: list[FakeHit]
    embed_model: str = "fake-embed"
    queried_with: list[list[float]] = field(default_factory=list)

    def query(self, embedding: list[float], k: int) -> list[FakeHit]:
        self.queried_with.append(embedding)
        return self.hits[:k]

    def keyword(self, text: str, k: int) -> list[tuple[Chunk, float]]:
        return []

    def parents(self, ids: object) -> dict[str, Chunk]:
        return {}


class FakeSource:
    def __init__(self, *indexes: Any) -> None:
        self.indexes = list(indexes)

    def current(self) -> list[Any]:
        return self.indexes


class FakeEmbedder:
    model = "fake-embed"

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text))]


class WordOverlapReranker:
    """Scores a document by how many query words it contains."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        self.calls.append((query, documents))
        words = set(query.lower().split())
        scored = [(i, len(words & set(d.lower().split())) / 10) for i, d in enumerate(documents)]
        return sorted(scored, key=lambda s: -s[1])[:top_n]


def hit(chunk_id: str, text: str, distance: float = 0.5) -> FakeHit:
    chunk = Chunk(
        chunk_id=chunk_id,
        doc_id="any",
        doc_version="v",
        strategy="section",
        chunk_type="text",
        body=text,
        pdf_page_start=1,
        pdf_page_end=1,
        printed_pages=[],
        section_kind="chapter",
        heading_path="",
        content_hash=chunk_id,
    )
    return FakeHit(chunk, distance)


def test_searches_every_document_and_reranks_once_over_all_of_them() -> None:
    book = FakeIndex("book", "book--section-1", [hit("b1", "fresh air in the bedroom")])
    notes = FakeIndex("notes", "notes--section-1", [hit("n1", "boil the water")])
    reranker = WordOverlapReranker()
    retriever = Retriever(FakeSource(book, notes), FakeEmbedder(), reranker, top_k=20, final_k=6)

    results = retriever.retrieve("why boil the water")

    assert [r.chunk_id for r in results] == ["n1", "b1"]
    assert results[0].index_version == "notes--section-1"
    assert results[0].score > results[1].score
    assert len(reranker.calls) == 1 and len(reranker.calls[0][1]) == 2


def test_sub_queries_are_merged_and_duplicates_kept_once() -> None:
    book = FakeIndex(
        "book", "v1", [hit("a", "germs in milk", 0.4), hit("b", "germs in water", 0.6)]
    )
    retriever = Retriever(FakeSource(book), FakeEmbedder(), WordOverlapReranker(), 20, 6)

    results = retriever.retrieve("germs in milk", extra_queries=["milk germs"])

    assert sorted(r.chunk_id for r in results) == ["a", "b"]
    assert len(book.queried_with) == 2  # one search per (sub-)query


def test_keeps_only_final_k_and_passes_top_k_to_each_index() -> None:
    hits = [hit(f"c{i}", f"chunk number {i}") for i in range(30)]
    book = FakeIndex("book", "v1", hits)
    retriever = Retriever(
        FakeSource(book), FakeEmbedder(), WordOverlapReranker(), top_k=20, final_k=6
    )

    results = retriever.retrieve("chunk")

    assert len(results) == 6
    assert len({r.chunk_id for r in results}) == 6
    assert all(int(r.chunk_id[1:]) < 20 for r in results)  # only the top 20 were candidates


def test_an_index_built_with_another_embedding_model_is_skipped() -> None:
    good = FakeIndex("book", "v1", [hit("a", "germs")])
    stale = FakeIndex("old", "v0", [hit("x", "germs")], embed_model="other-model")
    retriever = Retriever(FakeSource(good, stale), FakeEmbedder(), WordOverlapReranker(), 20, 6)

    assert [r.chunk_id for r in retriever.retrieve("germs")] == ["a"]
    assert stale.queried_with == []


def test_no_active_index_gives_no_results() -> None:
    retriever = Retriever(FakeSource(), FakeEmbedder(), WordOverlapReranker(), 20, 6)

    assert retriever.retrieve("anything") == []


# ---- hybrid search and parent swap (spec v2.5) ----


def child(chunk_id: str, text: str, parent: str | None) -> Chunk:
    base = hit(chunk_id, text).chunk
    return base.model_copy(
        update={"parent_id": parent, "chunk_level": "child" if parent else "flat"}
    )


@dataclass
class HybridIndex:
    doc_id: str
    index_version: str
    dense: list[FakeHit]
    keyword_hits: list[tuple[Chunk, float]]
    parent_chunks: dict[str, Chunk]
    embed_model: str = "fake-embed"
    asked_parents: list[list[str]] = field(default_factory=list)

    def query(self, embedding: list[float], k: int) -> list[FakeHit]:
        return self.dense[:k]

    def keyword(self, text: str, k: int) -> list[tuple[Chunk, float]]:
        return self.keyword_hits[:k]

    def parents(self, ids) -> dict[str, Chunk]:
        self.asked_parents.append(list(ids))
        return {i: self.parent_chunks[i] for i in ids if i in self.parent_chunks}


class KeepOrderReranker:
    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        return [(i, 1 - i / 100) for i in range(len(documents))][:top_n]


def test_weighted_search_brings_in_a_chunk_only_keyword_search_finds() -> None:
    near = FakeHit(child("c1", "fresh air", None), 0.2)
    rare_word = child("c2", "a window tent for the sick", None)
    index = HybridIndex("book", "v1", [near], [(rare_word, 9.0), (near.chunk, 0.0)], {})
    dense_only = Retriever(FakeSource(index), FakeEmbedder(), KeepOrderReranker(), 20, 8)
    hybrid = Retriever(
        FakeSource(index),
        FakeEmbedder(),
        KeepOrderReranker(),
        20,
        8,
        search="weighted",
    )

    assert [r.chunk_id for r in dense_only.retrieve("window tent")] == ["c1"]
    assert {r.chunk_id for r in hybrid.retrieve("window tent")} == {"c1", "c2"}


def test_children_are_replaced_by_their_parents_once_and_in_rank_order() -> None:
    parent_a = child("A_P", "whole section A", None)
    parent_b = child("B_P", "whole section B", None)
    hits = [
        FakeHit(child("a1", "part 1 of A", "A_P"), 0.1),
        FakeHit(child("b1", "part 1 of B", "B_P"), 0.2),
        FakeHit(child("a2", "part 2 of A", "A_P"), 0.3),
        FakeHit(child("fig", "a figure", None), 0.4),
    ]
    index = HybridIndex("book", "v1", hits, [], {"A_P": parent_a, "B_P": parent_b})
    retriever = Retriever(FakeSource(index), FakeEmbedder(), KeepOrderReranker(), 20, 8)

    results = retriever.retrieve("anything")

    assert [r.chunk_id for r in results] == ["A_P", "B_P", "fig"]
    assert results[0].matched == ("a1", "a2")
    assert index.asked_parents == [["A_P", "B_P"]]  # one fetch per index


class QueryWordReranker:
    """A document containing the query's last word scores 0.8 for "air" and 0.95 otherwise
    (a strong match for a sub-question); anything else scores 0.1."""

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        word = query.split()[-1]
        match = 0.8 if word == "air" else 0.95
        scored = [(i, match if word in d else 0.1) for i, d in enumerate(documents)]
        return sorted(scored, key=lambda s: -s[1])[:top_n]


def test_rerank_each_query_lets_evidence_for_a_sub_question_through() -> None:
    hits = [hit(f"a{i}", f"about air {i}", 0.1) for i in range(3)] + [hit("w", "about wounds", 0.5)]
    index = FakeIndex("book", "v1", hits)
    plain = Retriever(FakeSource(index), FakeEmbedder(), QueryWordReranker(), 20, 3)
    each = Retriever(
        FakeSource(index), FakeEmbedder(), QueryWordReranker(), 20, 3, rerank_each_query=True
    )

    assert "w" not in [r.chunk_id for r in plain.retrieve("germs in air", ["germs in wounds"])]
    assert "w" in [r.chunk_id for r in each.retrieve("germs in air", ["germs in wounds"])]
