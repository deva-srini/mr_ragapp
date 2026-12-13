"""`section` strategy (spec §5.5): follow the book's sections, pack whole paragraphs up to
MAX_TOKENS, prefix the heading path, keep side-notes, add figure descriptions to the paragraph
that refers to the figure, and give each figure its own chunk.

Implemented over the cleaned blocks rather than Docling's HybridChunker, because the cleaning
(side-notes, page markers, page-break merges) happens after Docling (spec v1.2)."""

import hashlib
import re
from collections.abc import Iterator
from itertools import groupby

from core.models import INDEXABLE_SECTIONS, Block, Chunk, CleanDocument, Figure

STRATEGY = "section"
MAX_TOKENS = 512
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")


def estimate_tokens(text: str) -> int:
    """About four characters per token for English prose; close enough for sizing chunks."""
    return max(1, len(text) // 4)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


def chunk_section(
    doc: CleanDocument,
    max_tokens: int = MAX_TOKENS,
    indexable_sections: frozenset[str] = INDEXABLE_SECTIONS,
) -> list[Chunk]:
    figures_by_block: dict[str, list[Figure]] = {}
    for figure in doc.figures:
        if figure.linked_block_id:
            figures_by_block.setdefault(figure.linked_block_id, []).append(figure)

    chunks: list[Chunk] = []
    units = [
        b
        for b in doc.blocks
        if b.section_kind in indexable_sections and b.kind in ("paragraph", "remember")
    ]
    for _, section_blocks in groupby(units, key=lambda b: (b.section_kind, b.chapter, b.section)):
        blocks = list(section_blocks)
        name = slug(blocks[0].chapter_title or blocks[0].section or blocks[0].section_kind)
        for n, group in enumerate(_pack(blocks, max_tokens), start=1):
            chunks.append(_text_chunk(doc, group, name, n, figures_by_block))
    blocks_by_id = {b.block_id: b for b in doc.blocks}
    for figure in doc.figures:
        if figure.section_kind in indexable_sections and figure.description:
            chunks.append(_figure_chunk(doc, figure, blocks_by_id))
    return chunks


def _pack(blocks: list[Block], max_tokens: int) -> Iterator[list[Block]]:
    """Whole paragraphs, in order, up to `max_tokens`. A paragraph longer than that is split at
    sentence ends into pieces that keep the original block's identity."""
    group: list[Block] = []
    for block in blocks:
        for piece in _split_long(block, max_tokens):
            joined = "\n\n".join([*(b.text for b in group), piece.text])
            if group and estimate_tokens(joined) > max_tokens:
                yield group
                group = []
            group.append(piece)
    if group:
        yield group


def _split_long(block: Block, max_tokens: int) -> list[Block]:
    if estimate_tokens(block.text) <= max_tokens:
        return [block]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(block.text):
        if current and estimate_tokens(current + " " + sentence) > max_tokens:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    pieces.append(current)
    return [block.model_copy(update={"text": text}) for text in pieces]


def _text_chunk(
    doc: CleanDocument,
    group: list[Block],
    name: str,
    n: int,
    figures_by_block: dict[str, list[Figure]],
) -> Chunk:
    first = group[0]
    pages = sorted({p for b in group for p in b.pdf_pages})
    sidenotes = [note for b in group for note in b.sidenotes]
    figures = [
        f for b in dict.fromkeys(b.block_id for b in group) for f in figures_by_block.get(b, [])
    ]
    body = "\n\n".join(b.text for b in group)
    parts = [first.heading_path]
    if sidenotes:
        parts.append("Side-notes: " + "; ".join(sidenotes))
    parts.append(body)
    parts.extend(f"Figure — {f.caption} {f.description}" for f in figures)
    return Chunk(
        chunk_id=f"p{pages[0]:03d}_{name}_{n:02d}",
        doc_id=doc.doc_id,
        doc_version=doc.doc_version,
        strategy=STRATEGY,
        chunk_type="text",
        text="\n\n".join(parts),
        body=body,
        pdf_page_start=pages[0],
        pdf_page_end=pages[-1],
        printed_pages=list(dict.fromkeys(p for b in group for p in b.printed_pages)),
        section_kind=first.section_kind,
        part=first.part,
        chapter=first.chapter,
        chapter_title=first.chapter_title,
        section=first.section,
        heading_path=first.heading_path,
        sidenotes=sidenotes,
        figure_ids=[f.figure_id for f in figures],
        block_ids=list(dict.fromkeys(b.block_id for b in group)),
        block_hashes=list(dict.fromkeys(b.content_hash for b in group)),
        content_hash=hashlib.sha256(body.lower().encode()).hexdigest()[:16],
        ocr_engine=doc.ocr_engine,
    )


def _figure_chunk(doc: CleanDocument, figure: Figure, blocks: dict[str, Block]) -> Chunk:
    linked = blocks.get(figure.linked_block_id or "")
    visible = ", ".join(figure.visible_elements)
    body = f"{figure.caption}\n\n{figure.description}" + (
        f"\n\nVisible: {visible}" if visible else ""
    )
    name = slug(linked.chapter_title or linked.section or "") if linked else ""
    return Chunk(
        chunk_id=f"p{figure.pdf_page:03d}_{name or 'figure'}_{figure.figure_id}",
        doc_id=doc.doc_id,
        doc_version=doc.doc_version,
        strategy=STRATEGY,
        chunk_type="figure",
        text=f"{figure.heading_path}\n\n{body}",
        body=body,
        pdf_page_start=figure.pdf_page,
        pdf_page_end=figure.pdf_page,
        printed_pages=figure.printed_pages,
        section_kind=figure.section_kind,
        part=linked.part if linked else None,
        chapter=figure.chapter,
        chapter_title=linked.chapter_title if linked else None,
        section=linked.section if linked else None,
        heading_path=figure.heading_path,
        figure_ids=[figure.figure_id],
        block_ids=[figure.linked_block_id] if figure.linked_block_id else [],
        content_hash=hashlib.sha256(body.lower().encode()).hexdigest()[:16],
        ocr_engine=doc.ocr_engine,
    )
