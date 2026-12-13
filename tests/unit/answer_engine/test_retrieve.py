"""Retriever (spec §6.4): search every active document index, merge, de-duplicate, rerank once."""

from dataclasses import dataclass, field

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


class FakeSource:
    def __init__(self, *indexes: FakeIndex) -> None:
        self.indexes = list(indexes)

    def current(self) -> list[FakeIndex]:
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
