"""Turn OCR layout items into a document's structure (spec §5.3).

1. Drop page clutter; read printed page labels; split side-notes (side column) from body text.
2. Attach each side-note to the paragraph beside it on the same page.
3. Follow parts, chapters (titles checked against the contents page) and the back matter.
4. Merge paragraphs that continue across a page break or a figure; repair hyphenation.

The algorithm is generic; the patterns come from the document's profile (spec §5.0). With no
heading patterns, every heading Docling finds starts a new `body` section.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher

from core.models import BBox, Block, BlockKind, Chapter, CleanDocument, ParsedPage, SectionKind
from ingestion.clean import (
    MarkerSequence,
    extract_inline_markers,
    fix_border_characters,
    hyphenated_compounds,
    is_clutter,
    join_hyphenation,
    restore_compound_hyphens,
    roman_to_int,
    split_marker,
    split_run_together,
    vocabulary,
)
from ingestion.profile import DocumentProfile, HeadingRules, rx

# final punctuation, including curly closing quotes
_TERMINAL = re.compile("[.!?:;\"')\u201d\u2019]$")
_TEXT_KINDS = ("paragraph", "questions", "remember")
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
    group: str | None = None  # e.g. "Appendix: A Summary of Anatomy", above its sections

    def heading_path(self) -> str:
        if self.section_kind == "chapter":
            chapter = f"Chapter {self.chapter}. {self.chapter_title or ''}".strip()
            return " > ".join(p for p in (self.part, chapter) if p)
        if self.group:
            return " > ".join(p for p in (self.group, self.section) if p)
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


CaptionFixer = Callable[[str], str]


class _Builder:
    def __init__(
        self, pages: list[ParsedPage], profile: DocumentProfile, fix_caption: CaptionFixer
    ) -> None:
        self.pages = sorted(pages, key=lambda p: p.pdf_page)
        self.profile = profile
        self.rules = profile.headings
        self.fix_caption = fix_caption
        texts = [item.text for page in self.pages for item in page.items]
        self.vocab = vocabulary(texts)
        self.compounds = hyphenated_compounds(texts)
        self.toc = _table_of_contents(self.pages, self.rules)
        self.markers = MarkerSequence(max_step=profile.page_label_max_step)
        self.printed = ""
        self.position = _Position(self.rules.start_section)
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
        profile = self.profile
        sidenote_left = profile.sidenotes.min_left_ratio if profile.sidenotes else None
        caption_start = rx(profile.figures.caption_start)
        paragraphs: list[_Draft] = []
        notes: list[tuple[BBox, str]] = []
        for item in page.items:
            text = re.sub(r"\s+", " ", item.text).strip()
            if is_clutter(text, profile.clutter):
                continue
            raw_marker, text = split_marker(text, profile.page_label)
            if raw_marker:
                self.printed = self.markers.accept(raw_marker)
            if item.label == "picture":
                self._add("picture", "", page, item.bbox, item.image_key)
            elif not text:
                continue
            elif item.label == "section_header":
                self._heading(text, page, item.bbox)
            elif item.label == "caption" or caption_start.match(text):
                self._add("caption", self.fix_caption(text), page, item.bbox)
            elif sidenote_left is not None and item.bbox.left >= sidenote_left * page.width:
                notes.append((item.bbox, fix_border_characters(text, self.vocab)))
            else:
                inline, text = extract_inline_markers(text, profile.inline_page_label)
                draft = self._add(self._paragraph_kind(text), text, page, item.bbox)
                for raw in inline:
                    self.printed = self.markers.accept(raw)
                    if self.printed not in draft.printed_pages:
                        draft.printed_pages.append(self.printed)
                paragraphs.append(draft)
        _attach_sidenotes(paragraphs, notes)

    def _paragraph_kind(self, text: str) -> BlockKind:
        for prefix, kind in self.profile.paragraph_kinds.items():
            if text.startswith(prefix):
                return kind
        return "paragraph"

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
        rules = self.rules
        if rules.chapter and rx(rules.chapter).match(upper):
            # Chapters are strictly sequential; a different numeral is an OCR misread.
            number = (self.position.chapter or 0) + 1
            self.position = _Position("chapter", self.position.part, number)
            self.awaiting = "chapter_title"
            return
        if self.awaiting == "chapter_title":
            title = title_case(
                _prefer_toc(
                    heading,
                    self.toc.get(self.position.chapter or 0),
                    rules.contents_title_min_similarity,
                )
            )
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
        part = rx(rules.part).match(upper) if rules.part else None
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
        for name, kind in rules.back_matter.items():
            if upper.startswith(name):
                group = f"Appendix: {title_case(name)}" if kind == "appendix" else None
                self.position = _Position(kind, section=title_case(name), group=group)
                return
        if self.position.group:
            self.position = replace(self.position, section=title_case(heading))
        elif self.position.chapter is None:
            kind: SectionKind = (
                "introduction" if upper in rules.introduction else rules.start_section
            )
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


def build_document(
    pages: list[ParsedPage],
    profile: DocumentProfile,
    fix_caption: CaptionFixer = str.strip,
) -> CleanDocument:
    return _Builder(pages, profile, fix_caption).build()


def _table_of_contents(pages: list[ParsedPage], rules: HeadingRules) -> dict[int, str]:
    if not (rules.contents_heading and rules.contents_entry):
        return {}
    entry = rx(rules.contents_entry)
    for page in pages:
        if any(i.text.strip().upper() == rules.contents_heading for i in page.items):
            entries = (entry.match(i.text.strip()) for i in page.items)
            return {_number(m.group(1)): m.group(2).strip() for m in entries if m}
    return {}


def _number(label: str) -> int:
    return int(label) if label.isdigit() else roman_to_int(label)


def _prefer_toc(heading: str, toc_title: str | None, min_similarity: float) -> str:
    """Keep the body heading unless it is badly misread compared with the contents page."""
    if not toc_title:
        return heading
    similar = SequenceMatcher(None, heading.upper(), toc_title.upper()).ratio()
    return heading if similar >= min_similarity else toc_title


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
