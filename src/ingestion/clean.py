"""Text-level cleaning rules (spec §5.3; findings in docs/experiments/spike-ocr.md)."""

import re
from collections import Counter
from dataclasses import dataclass

_FURNITURE = re.compile(
    r"\*\*\*\s*(START|END) OF THE PROJECT GUTENBERG"
    r"|gutenberg\.org/"
    r"|^\d{1,3}/123$"
    r"|^\d{1,2}/\d{1,2}/\d{2},\s*\d{1,2}:\d{2}"
    r"|^The Project Gutenberg eBook of",
    re.IGNORECASE,
)
# Digits, roman numerals, or a digit run with one misread letter ("[s6]" for "[96]").
_MARKER = re.compile(
    r"^\[\s*(?:Pg\s*)?([0-9]{1,3}|[a-z][0-9]{1,2}|[0-9]{1,2}[a-z]|[ivxlc]{1,6})\s*[\]|]\s*",
    re.IGNORECASE,
)
_CAPTION = re.compile(r"^F[iI][gG]([sS])?\.")
_HYPHEN = re.compile(r"\b([A-Za-z]+)- ([A-Za-z]+)\b")
_BORDER_CHARS = "i|l!¡:;'("
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
# The vocabulary is the OCR'd book itself, so a one-off misread ("igerm") must not count as a word.
MIN_KNOWN_COUNT = 2


def _known(word: str, vocab: Counter[str]) -> bool:
    return vocab[word.lower()] >= MIN_KNOWN_COUNT


def is_furniture(text: str) -> bool:
    return bool(_FURNITURE.search(text.strip()))


def split_marker(text: str) -> tuple[str | None, str]:
    """`[57] Many boys…` → ("57", "Many boys…"). Only a marker at the very start counts."""
    match = _MARKER.match(text.strip())
    if not match:
        return None, text
    return match.group(1), text.strip()[match.end() :]


@dataclass
class MarkerSequence:
    """Printed page numbers only go forward, by small steps; anything else is an OCR misread."""

    last: int | None = None
    max_step: int = 6

    def accept(self, raw: str) -> str:
        if not raw.isdigit():
            if any(c.isdigit() for c in raw) and self.last is not None:
                self.last += 1  # digits with a misread letter
                return str(self.last)
            return raw  # roman numerals in the front matter
        value = int(raw)
        if self.last is not None and not (self.last < value <= self.last + self.max_step):
            value = self.last + 1
        self.last = value
        return str(value)


def normalise_caption(text: str) -> str:
    return _CAPTION.sub(lambda m: "FIGS." if m.group(1) else "FIG.", text.strip(), count=1)


def join_hyphenation(text: str, vocab: Counter[str]) -> str:
    """Rejoin words split across lines when the joined word occurs elsewhere in the book."""

    def joined(match: re.Match[str]) -> str:
        left, right = match.group(1), match.group(2)
        if _known(left + right, vocab):
            return left + right
        return f"{left}-{right}"

    return _HYPHEN.sub(joined, text)


def fix_border_characters(text: str, vocab: Counter[str]) -> str:
    """Drop a stray character that a side-note's box border leaked onto a word ("a igerm")."""
    words = []
    for word in text.split():
        stripped = word.lstrip(_BORDER_CHARS)
        if (
            stripped != word
            and stripped.isalpha()
            and not _known(word, vocab)
            and _known(stripped, vocab)
        ):
            word = stripped
        words.append(word)
    return " ".join(words)


def roman_to_int(numeral: str) -> int:
    total, previous = 0, 0
    for char in reversed(numeral.upper()):
        value = _ROMAN[char]
        total += value if value >= previous else -value
        previous = max(previous, value)
    return total


def vocabulary(texts: list[str]) -> Counter[str]:
    return Counter(word.lower() for text in texts for word in re.findall(r"[A-Za-z]+", text))


def split_run_together(text: str, vocab: Counter[str], min_part: int = 2) -> str:
    """Split words OCR ran together ("ENEMIESOF" → "ENEMIES OF") when both halves are book words
    and the whole is not."""
    words = []
    for word in text.split():
        if word.isalpha() and not _known(word, vocab):
            for cut in range(min_part, len(word) - min_part + 1):
                if _known(word[:cut], vocab) and _known(word[cut:], vocab):
                    word = f"{word[:cut]} {word[cut:]}"
                    break
        words.append(word)
    return " ".join(words)


_INLINE_MARKER = re.compile(r"\s*\[\s*(?:Pg\s*)?([0-9]{1,3})\s*\]\s*")


def extract_inline_markers(text: str) -> tuple[list[str], str]:
    """Page markers in the middle of a paragraph (the printed page turns mid-paragraph)."""
    labels = _INLINE_MARKER.findall(text)
    return labels, _INLINE_MARKER.sub(" ", text).strip()


_COMPOUND = re.compile(r"\b[A-Za-z]+(?:-[A-Za-z]+)+\b")


def hyphenated_compounds(texts: list[str]) -> dict[str, str]:
    """Hyphenated words seen in the book, keyed by their letters only ("coldair" → "cold-air")."""
    return {
        word.lower().replace("-", ""): word.lower()
        for text in texts
        for word in _COMPOUND.findall(text)
    }


def restore_compound_hyphens(text: str, compounds: dict[str, str]) -> str:
    """OCR sometimes drops the hyphen of a compound split across lines ("coldair")."""

    def restore(match: re.Match[str]) -> str:
        word = match.group(0)
        known = compounds.get(word.lower().replace("-", ""))
        if not known or known == word.lower():
            return word
        return known if word.islower() else word

    return re.sub(r"\b[A-Za-z]+(?:-[A-Za-z]+)*\b", restore, text)
