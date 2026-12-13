"""Turn OCR layout items into the book's structure (spec §5.3).

1. Drop page furniture; read printed-page markers; split side-notes (right margin) from body text.
2. Attach each side-note to the paragraph beside it on the same page.
3. Follow parts, chapters (titles checked against the table of contents) and the back matter.
4. Merge paragraphs that continue across a page break or a figure; repair hyphenation.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

from core.models import BBox, Block, BlockKind, Chapter, CleanDocument, ParsedPage, SectionKind
from ingestion.clean import (
    MarkerSequence,
    extract_inline_markers,
    fix_border_characters,
    hyphenated_compounds,
    is_furniture,
    join_hyphenation,
    normalise_caption,
    restore_compound_hyphens,
    roman_to_int,
    split_marker,
    split_run_together,
    vocabulary,
)

SIDENOTE_LEFT_RATIO = 0.75
TOC_TITLE_MIN_SIMILARITY = 0.85

_CHAPTER = re.compile(r"^CHAPTER\s*([IVXL]+)$")
_PART = re.compile(r"^PART\s*(I{1,3})\b")
_CAPTION_START = re.compile(r"^F[iI][gG][sS]?\.\s*\d")
_TOC_ENTRY = re.compile(r"^([IVXL]+)\.\s+(.+)$")
# final punctuation, including curly closing quotes
_TERMINAL = re.compile("[.!?:;\"')\u201d\u2019]$")
_TEXT_KINDS = ("paragraph", "questions", "remember")
_BACK_MATTER: dict[str, SectionKind] = {
    "A SUMMARY OF ANATOMY": "appendix",
    "NOTES TO THE TEACHER": "teacher_notes",
    "INDEX": "index",
    "FOOTNOTES": "footnotes",
}
_SMALL_WORDS = {
    "a",
    "an",
    "and",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "of",
    "on",
    "or",
    "the",
    "to",
}


@dataclass(frozen=True)
class _Position:
    section_kind: SectionKind = "front_matter"
    part: str | None = None
    chapter: int | None = None
    chapter_title: str | None = None
    section: str | None = None

    def heading_path(self) -> str:
        if self.section_kind == "chapter":
            chapter = f"Chapter {self.chapter}. {self.chapter_title or ''}".strip()
            return " > ".join(p for p in (self.part, chapter) if p)
        if self.section_kind == "appendix":
            return " > ".join(p for p in ("Appendix: A Summary of Anatomy", self.section) if p)
        return self.section or title_case(self.section_kind.replace("_", " "))


@dataclass
class _Draft:
    kind: BlockKind
    text: str
    position: _Position
    bbox: BBox
    pdf_pages: list[int]
    printed_pages: list[str]
    image_key: str | None = None
    sidenotes: list[str] = field(default_factory=list)


def title_case(text: str) -> str:
    words = re.split(r"(\s+|—|-)", text.lower())
    return "".join(
        w if i and w in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)
    )


class _Builder:
    def __init__(self, pages: list[ParsedPage]) -> None:
        self.pages = sorted(pages, key=lambda p: p.pdf_page)
        texts = [item.text for page in self.pages for item in page.items]
        self.vocab = vocabulary(texts)
        self.compounds = hyphenated_compounds(texts)
        self.toc = _table_of_contents(self.pages)
        self.markers = MarkerSequence()
        self.printed = ""
        self.position = _Position()
        self.awaiting = ""  # "chapter_title" or "part_title" right after CHAPTER N / PART N
        self.drafts: list[_Draft] = []
        self.chapters: list[Chapter] = []

    def build(self) -> CleanDocument:
        for page in self.pages:
            self._read_page(page)
        blocks = self._blocks(_rejoin_orphans(_merge_continuations(self.drafts)))
        first = self.pages[0]
        return CleanDocument(
            doc_id=first.doc_id,
            doc_version=first.doc_version,
            chapters=self.chapters,
            blocks=blocks,
            ocr_engine=first.ocr_engine,
        )

    def _read_page(self, page: ParsedPage) -> None:
        paragraphs: list[_Draft] = []
        notes: list[tuple[BBox, str]] = []
        for item in page.items:
            text = re.sub(r"\s+", " ", item.text).strip()
            if is_furniture(text):
                continue
            raw_marker, text = split_marker(text)
            if raw_marker:
                self.printed = self.markers.accept(raw_marker)
            if item.label == "picture":
                self._add("picture", "", page, item.bbox, item.image_key)
            elif not text:
                continue
            elif item.label == "section_header":
                self._heading(text, page, item.bbox)
            elif item.label == "caption" or _CAPTION_START.match(text):
                self._add("caption", normalise_caption(text), page, item.bbox)
            elif item.bbox.left >= SIDENOTE_LEFT_RATIO * page.width:
                notes.append((item.bbox, fix_border_characters(text, self.vocab)))
            else:
                inline, text = extract_inline_markers(text)
                draft = self._add(_paragraph_kind(text), text, page, item.bbox)
                for raw in inline:
                    self.printed = self.markers.accept(raw)
                    if self.printed not in draft.printed_pages:
                        draft.printed_pages.append(self.printed)
                paragraphs.append(draft)
        _attach_sidenotes(paragraphs, notes)

    def _add(
        self, kind: BlockKind, text: str, page: ParsedPage, bbox: BBox, image_key: str | None = None
    ) -> _Draft:
        draft = _Draft(
            kind,
            text,
            self.position,
            bbox,
            [page.pdf_page],
            [self.printed] if self.printed else [],
            image_key,
        )
        self.drafts.append(draft)
        return draft

    def _heading(self, raw: str, page: ParsedPage, bbox: BBox) -> None:
        heading = split_run_together(raw.strip(" :"), self.vocab)
        upper = heading.upper()
        if _CHAPTER.match(upper):
            # Chapters are strictly sequential; a different numeral is an OCR misread.
            number = (self.position.chapter or 0) + 1
            self.position = _Position("chapter", self.position.part, number)
            self.awaiting = "chapter_title"
            return
        if self.awaiting == "chapter_title":
            title = title_case(_prefer_toc(heading, self.toc.get(self.position.chapter or 0)))
            self.position = replace(self.position, chapter_title=title)
            self.chapters.append(
                Chapter(
                    number=self.position.chapter or 0,
                    title=title,
                    part=self.position.part or "",
                    pdf_page=page.pdf_page,
                )
            )
            self.awaiting = ""
            return
        part = _PART.match(upper)
        if part:
            rest = heading[part.end() :].strip(" —-")
            self.position = replace(self.position, part=f"Part {part.group(1)}")
            if rest:
                self.position = replace(
                    self.position, part=f"Part {part.group(1)} — {title_case(rest)}"
                )
            else:
                self.awaiting = "part_title"
            return
        if self.awaiting == "part_title":
            self.position = replace(
                self.position, part=f"{self.position.part} — {title_case(heading)}"
            )
            self.awaiting = ""
            return
        for name, kind in _BACK_MATTER.items():
            if upper.startswith(name):
                self.position = _Position(kind, section=title_case(name))
                return
        if self.position.section_kind == "appendix":
            self.position = replace(self.position, section=title_case(heading))
        elif self.position.chapter is None:
            kind: SectionKind = "introduction" if upper == "INTRODUCTION" else "front_matter"
            self.position = _Position(kind, self.position.part, section=title_case(heading))
        self._add("heading", heading, page, bbox)

    def _blocks(self, drafts: list[_Draft]) -> list[Block]:
        blocks: list[Block] = []
        per_page: Counter[int] = Counter()
        for draft in drafts:
            text = restore_compound_hyphens(
                join_hyphenation(draft.text, self.vocab), self.compounds
            )
            first_page = draft.pdf_pages[0]
            pos = draft.position
            blocks.append(
                Block(
                    block_id=f"{first_page:03d}-{per_page[first_page]:02d}",
                    kind=draft.kind,
                    text=text,
                    pdf_pages=draft.pdf_pages,
                    printed_pages=draft.printed_pages,
                    section_kind=pos.section_kind,
                    part=pos.part,
                    chapter=pos.chapter,
                    chapter_title=pos.chapter_title,
                    section=pos.section,
                    heading_path=pos.heading_path(),
                    sidenotes=draft.sidenotes,
                    image_key=draft.image_key,
                    bbox=draft.bbox,
                    content_hash=hashlib.sha256(text.lower().encode()).hexdigest()[:16],
                )
            )
            per_page[first_page] += 1
        return blocks


def build_document(pages: list[ParsedPage]) -> CleanDocument:
    return _Builder(pages).build()


def _table_of_contents(pages: list[ParsedPage]) -> dict[int, str]:
    for page in pages:
        if any(i.text.strip().upper() == "CONTENTS" for i in page.items):
            entries = (_TOC_ENTRY.match(i.text.strip()) for i in page.items)
            return {roman_to_int(m.group(1)): m.group(2).strip() for m in entries if m}
    return {}


def _prefer_toc(heading: str, toc_title: str | None) -> str:
    """Keep the body heading unless it is badly misread compared with the table of contents."""
    if not toc_title:
        return heading
    similar = SequenceMatcher(None, heading.upper(), toc_title.upper()).ratio()
    return heading if similar >= TOC_TITLE_MIN_SIMILARITY else toc_title


def _paragraph_kind(text: str) -> BlockKind:
    if text.startswith("Questions."):
        return "questions"
    if text.startswith("Remember."):
        return "remember"
    return "paragraph"


def _attach_sidenotes(paragraphs: list[_Draft], notes: list[tuple[BBox, str]]) -> None:
    """Each side-note goes to the paragraph it overlaps most, else the nearest one."""
    for box, text in notes:
        if not paragraphs:
            continue

        def score(p: _Draft, box: BBox = box) -> tuple[float, float]:
            overlap = min(p.bbox.bottom, box.bottom) - max(p.bbox.top, box.top)
            distance = abs((p.bbox.top + p.bbox.bottom) - (box.top + box.bottom)) / 2
            return (max(overlap, 0), -distance)

        max(paragraphs, key=score).sidenotes.append(text)


def _merge_continuations(drafts: list[_Draft]) -> list[_Draft]:
    """A paragraph that starts lower-case continues the previous one when that one has no final
    punctuation; figures and captions in between (a paragraph wrapping round a figure) are fine."""
    merged: list[_Draft] = []
    for draft in drafts:
        target = _continuation_target(merged)
        if (
            draft.kind == "paragraph"
            and target is not None
            and target.position.section_kind == draft.position.section_kind
            and draft.text[:1].islower()
            and not _TERMINAL.search(target.text)
        ):
            target.text = f"{target.text} {draft.text}"
            target.sidenotes.extend(draft.sidenotes)
            target.pdf_pages += [p for p in draft.pdf_pages if p not in target.pdf_pages]
            target.printed_pages += [
                p for p in draft.printed_pages if p not in target.printed_pages
            ]
            continue
        merged.append(draft)
    return merged


def _continuation_target(merged: list[_Draft]) -> _Draft | None:
    for draft in reversed(merged):
        if draft.kind in _TEXT_KINDS:
            return draft
        if draft.kind not in ("picture", "caption"):
            return None
    return None


def to_markdown(doc: CleanDocument) -> str:
    """Readable export with `<!-- page:N -->` markers; side-notes shown before their paragraph."""
    lines: list[str] = []
    page, heading = 0, ""
    for block in doc.blocks:
        if block.pdf_pages[0] != page:
            page = block.pdf_pages[0]
            lines.append(f"<!-- page:{page} -->")
        if block.heading_path != heading:
            heading = block.heading_path
            lines.append(f"\n## {heading}\n")
        if block.kind == "heading":
            lines.append(f"### {block.text}\n")
        elif block.kind == "picture":
            lines.append(f"![figure]({block.image_key})\n")
        elif block.kind == "caption":
            lines.append(f"*{block.text}*\n")
        else:
            lines.extend(f"> **{note}**" for note in block.sidenotes)
            lines.append(f"{block.text}\n")
    return "\n".join(lines)


ORPHAN_WINDOW = 4


def _rejoin_orphans(drafts: list[_Draft]) -> list[_Draft]:
    """Reading order sometimes slips where text wraps round a figure, so a paragraph's last words
    come before its start. Join each lower-case-starting paragraph to the nearest unfinished
    paragraph (no final punctuation) within a few blocks on the same or an adjacent page."""
    consumed: set[int] = set()
    for i, orphan in enumerate(drafts):
        if orphan.kind != "paragraph" or not orphan.text[:1].islower():
            continue
        candidates = [
            j
            for j in range(max(0, i - ORPHAN_WINDOW), min(len(drafts), i + ORPHAN_WINDOW + 1))
            if j != i
            and j not in consumed
            and drafts[j].kind in _TEXT_KINDS
            and not _TERMINAL.search(drafts[j].text)
            and abs(drafts[j].pdf_pages[-1] - orphan.pdf_pages[0]) <= 1
            and drafts[j].position.section_kind == orphan.position.section_kind
        ]
        if not candidates:
            continue
        target = drafts[min(candidates, key=lambda j: abs(j - i))]
        target.text = f"{target.text} {orphan.text}"
        target.sidenotes.extend(orphan.sidenotes)
        target.pdf_pages += [p for p in orphan.pdf_pages if p not in target.pdf_pages]
        target.printed_pages += [p for p in orphan.printed_pages if p not in target.printed_pages]
        consumed.add(i)
    return [d for i, d in enumerate(drafts) if i not in consumed]
