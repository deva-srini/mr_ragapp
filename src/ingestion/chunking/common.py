"""Building blocks shared by the chunking strategies (spec §5.5): sections, sentences, packing,
and turning groups of blocks into `Chunk`s. Every strategy respects section boundaries, never
splits a sentence, and keeps one chunk per captioned figure."""

import hashlib
import re
from collections.abc import Iterable, Iterator
from itertools import groupby

from core.models import Block, Chunk, CleanDocument, Figure

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(])")
TEXT_KINDS = ("paragraph", "remember")


def estimate_tokens(text: str) -> int:
    """About four characters per token for English prose; close enough for sizing chunks."""
    return max(1, len(text) // 4)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


def sections(doc: CleanDocument, indexable: frozenset[str]) -> Iterator[tuple[str, list[Block]]]:
    """(name slug, text blocks) per section, in reading order."""
    units = [b for b in doc.blocks if b.section_kind in indexable and b.kind in TEXT_KINDS]
    for _, group in groupby(units, key=lambda b: (b.section_kind, b.chapter, b.section)):
        blocks = list(group)
        yield slug(blocks[0].chapter_title or blocks[0].section or blocks[0].section_kind), blocks


def sentence_pieces(block: Block) -> list[Block]:
    """One piece per sentence, each keeping the block's identity (pages, side-notes, id)."""
    return [block.model_copy(update={"text": s}) for s in SENTENCE_END.split(block.text) if s]


def split_long(block: Block, max_tokens: int) -> list[Block]:
    """The block itself, or sentence groups of at most `max_tokens` when it is longer."""
    if estimate_tokens(block.text) <= max_tokens:
        return [block]
    return list(pack_sentences(sentence_pieces(block), max_tokens))


def pack_sentences(pieces: Iterable[Block], max_tokens: int) -> Iterator[Block]:
    """Join consecutive sentences of the same block up to `max_tokens`."""
    current: Block | None = None
    for piece in pieces:
        if current is None:
            current = piece
        elif current.block_id == piece.block_id and (
            estimate_tokens(f"{current.text} {piece.text}") <= max_tokens
        ):
            current = current.model_copy(update={"text": f"{current.text} {piece.text}"})
        else:
            yield current
            current = piece
    if current is not None:
        yield current


def pack(blocks: Iterable[Block], max_tokens: int) -> Iterator[list[Block]]:
    """Whole paragraphs, in order, up to `max_tokens`; a longer paragraph is split at sentence
    ends into pieces that keep the original block's identity."""
    group: list[Block] = []
    for block in blocks:
        for piece in split_long(block, max_tokens):
            joined = "\n\n".join([*(b.text for b in group), piece.text])
            if group and estimate_tokens(joined) > max_tokens:
                yield group
                group = []
            group.append(piece)
    if group:
        yield group


def merge_pieces(pieces: list[Block]) -> list[Block]:
    """Consecutive pieces of the same block become one (sentences joined by a space), so a
    chunk's body keeps the book's paragraph breaks."""
    merged: list[Block] = []
    for piece in pieces:
        if merged and merged[-1].block_id == piece.block_id:
            merged[-1] = merged[-1].model_copy(update={"text": f"{merged[-1].text} {piece.text}"})
        else:
            merged.append(piece)
    return merged


def figures_by_block(doc: CleanDocument) -> dict[str, list[Figure]]:
    linked: dict[str, list[Figure]] = {}
    for figure in doc.figures:
        if figure.linked_block_id:
            linked.setdefault(figure.linked_block_id, []).append(figure)
    return linked


def text_chunk(
    doc: CleanDocument,
    pieces: list[Block],
    chunk_id: str,
    strategy: str,
    figures: dict[str, list[Figure]],
    **extra: object,
) -> Chunk:
    group = merge_pieces(pieces)
    first = group[0]
    pages = sorted({p for b in group for p in b.pdf_pages})
    sidenotes = [note for b in group for note in b.sidenotes]
    linked = [f for b in dict.fromkeys(b.block_id for b in group) for f in figures.get(b, [])]
    body = "\n\n".join(b.text for b in group)
    return Chunk.model_validate(
        {
            "chunk_id": chunk_id,
            "doc_id": doc.doc_id,
            "doc_version": doc.doc_version,
            "strategy": strategy,
            "chunk_type": "text",
            "body": body,
            "pdf_page_start": pages[0],
            "pdf_page_end": pages[-1],
            "printed_pages": list(dict.fromkeys(p for b in group for p in b.printed_pages)),
            "section_kind": first.section_kind,
            "part": first.part,
            "chapter": first.chapter,
            "chapter_title": first.chapter_title,
            "section": first.section,
            "heading_path": first.heading_path,
            "sidenotes": sidenotes,
            "figure_ids": [f.figure_id for f in linked],
            "figure_captions": [f.caption for f in linked],
            "figure_descriptions": [f.description or "" for f in linked],
            "block_ids": list(dict.fromkeys(b.block_id for b in group)),
            "block_hashes": list(dict.fromkeys(b.content_hash for b in group)),
            "content_hash": hashlib.sha256(body.lower().encode()).hexdigest()[:16],
            "ocr_engine": doc.ocr_engine,
            **extra,
        }
    )


def figure_chunks(doc: CleanDocument, strategy: str, indexable: frozenset[str]) -> list[Chunk]:
    blocks = {b.block_id: b for b in doc.blocks}
    return [
        _figure_chunk(doc, figure, blocks, strategy)
        for figure in doc.figures
        if figure.section_kind in indexable and figure.description
    ]


def _figure_chunk(
    doc: CleanDocument, figure: Figure, blocks: dict[str, Block], strategy: str
) -> Chunk:
    linked = blocks.get(figure.linked_block_id or "")
    visible = ", ".join(figure.visible_elements)
    description = f"{figure.description}" + (f"\n\nVisible: {visible}" if visible else "")
    name = slug(linked.chapter_title or linked.section or "") if linked else ""
    return Chunk(
        chunk_id=f"p{figure.pdf_page:03d}_{name or 'figure'}_{figure.figure_id}",
        doc_id=doc.doc_id,
        doc_version=doc.doc_version,
        strategy=strategy,
        chunk_type="figure",
        body=figure.caption,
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
        figure_captions=[figure.caption],
        figure_descriptions=[description],
        block_ids=[figure.linked_block_id] if figure.linked_block_id else [],
        content_hash=hashlib.sha256(
            f"{figure.caption}\n\n{description}".lower().encode()
        ).hexdigest()[:16],
        ocr_engine=doc.ocr_engine,
    )
