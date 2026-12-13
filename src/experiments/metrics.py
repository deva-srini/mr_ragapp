"""Retrieval metrics and the paired bootstrap (spec §9.1). Own code, no library."""

import random
import re
from collections.abc import Sequence
from difflib import SequenceMatcher

_NON_WORD = re.compile(r"[^a-z0-9]+")
FUZZY_MIN = 0.90


def normalise(text: str) -> str:
    """Lower case, punctuation and whitespace collapsed to single spaces."""
    return _NON_WORD.sub(" ", text.lower()).strip()


def quote_found(quote: str, texts: Sequence[str]) -> bool:
    """The quote is in one of the texts: as a normalised substring, or as a fuzzy match of at
    least FUZZY_MIN over a window of the same number of words (absorbs OCR misreads such as
    "carbon dioxid" or a dropped hyphen)."""
    needle = normalise(quote)
    if not needle:
        return False
    haystacks = [normalise(t) for t in texts]
    if any(needle in h for h in haystacks):
        return True
    words = needle.split()
    anchors = {" ".join(words[i : i + 2]) for i in range(max(1, len(words) - 1))}
    for haystack in haystacks:
        if not any(a in haystack for a in anchors):
            continue  # cheap filter: no word pair of the quote occurs at all
        tokens = haystack.split()
        width = len(words)
        for start in range(max(1, len(tokens) - width + 1)):
            window = " ".join(tokens[start : start + width])
            if SequenceMatcher(None, needle, window).ratio() >= FUZZY_MIN:
                return True
    return False


def recall(found: Sequence[bool]) -> float:
    return sum(found) / len(found) if found else 0.0


def reciprocal_rank(relevant: Sequence[bool]) -> float:
    for rank, hit in enumerate(relevant, start=1):
        if hit:
            return 1 / rank
    return 0.0


def paired_bootstrap(
    a: Sequence[float], b: Sequence[float], resamples: int = 10_000, seed: int = 7
) -> tuple[float, float, float]:
    """Mean of (a - b) over paired items, with a 95% interval from resampling the items."""
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(resamples))
    return sum(diffs) / n, means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]
