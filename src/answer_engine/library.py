"""What the assistant can tell users about its own knowledge base (spec §5.0, §6.2).

Fixed replies (refusals, off-topic redirects, help) and the output safety note name the books
that are live and give example questions. That information belongs to each document, so it is
read from the documents' profiles (`config/documents/<doc_id>.yaml`: `display_name`,
`description`, `year`, `example_questions`), not written into code. Only those descriptive
fields are read, so the answer engine does not depend on the ingestion package."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

from core.config import DEFAULT_CONFIG_DIR

PROFILES_DIR = DEFAULT_CONFIG_DIR / "documents"


@dataclass(frozen=True)
class Book:
    title: str
    display_name: str  # e.g. "Principles of Public Health (Thomas D. Tuttle, 1910)"
    description: str = ""  # e.g. "a school book on hygiene and disease prevention"
    year: int | None = None
    example_questions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Library:
    """The live books. With none (or unknown profiles) every text falls back to neutral wording."""

    books: tuple[Book, ...] = ()

    @property
    def subject(self) -> str:
        if len(self.books) == 1:
            return self.books[0].display_name
        if self.books:
            return (
                "the books in this library (" + "; ".join(b.display_name for b in self.books) + ")"
            )
        return "the documents in this library"

    @property
    def _described(self) -> str:
        if len(self.books) == 1 and self.books[0].description:
            return f"{self.subject}, {self.books[0].description}"
        return self.subject

    def _examples(self, start: int, count: int = 2) -> str:
        questions = [q for b in self.books for q in b.example_questions][start : start + count]
        return "".join(f"\n- {q}" for q in questions)

    def replies(self) -> dict[str, str]:
        """Fixed reply per input category (spec §6.2)."""
        ask = self._examples(0)
        try_asking = self._examples(2) or ask
        return {
            "prompt_injection": (
                f"Sorry, I can't help with that. I answer questions about {self.subject}, "
                "using only what it says."
            ),
            "toxic": (
                "Sorry, I can't help with that. If you have a question about "
                f"{self.subject}, I'm happy to help."
            ),
            "off_topic": (
                f"I can only answer questions about {self._described}."
                + (f" You could ask, for example:{ask}" if ask else "")
            ),
            "non_english": (
                "Sorry, I can only answer in English for now. Please ask your question in English."
            ),
            "chit_chat": (
                f"Hello! I answer questions about {self._described}. Each answer quotes the "
                "text and gives the page numbers."
                + (f" Try asking:{try_asking}" if try_asking else "")
            ),
        }

    def safety_note(self) -> str:
        years = sorted({b.year for b in self.books if b.year})
        source = (
            f"a book written in {years[0]}"
            if len(years) == 1 and len(self.books) == 1
            else "historical material"
        )
        return (
            f"Note: this comes from {source}. Some of its advice is out of date and may not be "
            "safe today. For health decisions, please follow current advice from a doctor or "
            "your public health service."
        )


def book_from_profile(path: Path) -> Book | None:
    data = yaml.safe_load(path.read_text()) or {}
    title = data.get("title")
    if not title:
        return None
    return Book(
        title=title,
        display_name=data.get("display_name") or title,
        description=data.get("description") or "",
        year=data.get("year"),
        example_questions=tuple(data.get("example_questions") or ()),
    )


def library_for(doc_ids: Iterable[str], profiles_dir: Path = PROFILES_DIR) -> Library:
    """The library for the live documents; documents without a readable profile are skipped."""
    books: list[Book] = []
    for doc_id in sorted(set(doc_ids)):
        path = profiles_dir / f"{doc_id}.yaml"
        if path.exists() and (book := book_from_profile(path)):
            books.append(book)
    return Library(tuple(books))


def library_of(indexes: Sequence[object]) -> Library:
    """The library for a set of loaded indexes (anything with a `doc_id`)."""
    return library_for(getattr(i, "doc_id", "") for i in indexes)
