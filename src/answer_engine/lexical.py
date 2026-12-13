"""Keyword search and hybrid fusion (spec §6.4). BM25 is built in-process from a document's
chunks: the corpus is small (hundreds of chunks), so no search engine or library is needed."""

import math
import re
from collections import Counter
from collections.abc import Hashable, Mapping, Sequence

_WORD = re.compile(r"[a-z0-9]+")
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "me",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "should",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
    }
)


def tokenize(text: str) -> list[str]:
    """Lower-case words without stop words; a plural "s" is stripped ("germs" → "germ",
    "flies" → "fly")."""
    tokens = []
    for word in _WORD.findall(text.lower()):
        if word in STOP_WORDS:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.append(word)
    return tokens


class BM25:
    """Okapi BM25 over a fixed list of documents."""

    def __init__(self, documents: Sequence[str], k1: float = 1.2, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs = [Counter(tokenize(d)) for d in documents]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg_length = sum(self.lengths) / max(1, len(self.lengths))
        frequency = Counter(term for doc in self.docs for term in doc)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in frequency.items()}

    def rank(self, query: str) -> list[tuple[int, float]]:
        """(document index, score) for every document, best first."""
        terms = [t for t in tokenize(query) if t in self.idf]
        scores = []
        for i, doc in enumerate(self.docs):
            norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_length)
            score = sum(
                self.idf[t] * doc[t] * (self.k1 + 1) / (doc[t] + norm) for t in terms if doc[t]
            )
            scores.append((i, score))
        return sorted(scores, key=lambda s: -s[1])


def rrf[K: Hashable](rankings: Sequence[Sequence[K]], k: int = 60) -> list[K]:
    """Reciprocal rank fusion: ids ordered by the sum of 1 / (k + rank) over the rankings."""
    scores: dict[K, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    return [item for item, _ in sorted(scores.items(), key=lambda s: (-s[1], str(s[0])))]


def weighted[K: Hashable](
    dense: Mapping[K, float], keyword: Mapping[K, float], dense_weight: float
) -> list[K]:
    """`w · dense + (1 - w) · keyword`, each min-max normalised over the scores given (pass
    each list's own top candidates); ids missing from one list score 0 there."""
    a, b = _normalise(dense), _normalise(keyword)
    combined = {
        i: dense_weight * a.get(i, 0.0) + (1 - dense_weight) * b.get(i, 0.0)
        for i in a.keys() | b.keys()
    }
    return [item for item, _ in sorted(combined.items(), key=lambda s: (-s[1], str(s[0])))]


def _normalise[K: Hashable](scores: Mapping[K, float]) -> dict[K, float]:
    if not scores:
        return {}
    low, high = min(scores.values()), max(scores.values())
    span = high - low
    return {i: (s - low) / span if span else 1.0 for i, s in scores.items()}
