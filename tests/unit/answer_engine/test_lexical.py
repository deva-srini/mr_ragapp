"""Keyword search (BM25) and the two fusion methods for hybrid search (spec §6.4)."""

import pytest

from answer_engine.lexical import BM25, rrf, tokenize, weighted


def test_tokenize_lowercases_drops_stop_words_and_plural_s() -> None:
    assert tokenize("The Germs of Typhoid fever, and FLIES!") == ["germ", "typhoid", "fever", "fly"]
    assert tokenize("glass class") == ["glass", "class"]  # "ss" is not a plural


def test_bm25_prefers_documents_with_rare_query_words() -> None:
    docs = [
        "germs in milk and germs in water",
        "a window tent lets a sick person sleep in fresh air",
        "milk should be kept cold and covered",
    ]
    index = BM25(docs)

    ranked = index.rank("what is a window tent")
    assert ranked[0][0] == 1
    assert dict(ranked)[0] == 0.0  # no query word at all


def test_bm25_length_normalisation() -> None:
    index = BM25(["adenoids", "adenoids " + "filler words here " * 30])
    scores = dict(index.rank("adenoids"))
    assert scores[0] > scores[1]


def test_rrf_rewards_agreement_between_lists() -> None:
    dense = [0, 1, 2, 3]
    keyword = [2, 0, 4, 5]
    fused = rrf([dense, keyword], k=60)
    assert fused[:2] == [0, 2]


@pytest.mark.parametrize(("w", "first"), [(1.0, 0), (0.0, 2), (0.5, 1)])
def test_weighted_fusion_moves_with_the_weight(w: float, first: int) -> None:
    dense = {0: 0.9, 1: 0.8, 2: 0.1}
    keyword = {0: 0.0, 1: 5.0, 2: 6.0}
    assert weighted(dense, keyword, dense_weight=w)[0] == first
