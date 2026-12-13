"""`section` strategy (spec §5.5): follow the book's sections, pack whole paragraphs up to
MAX_TOKENS, prefix the heading path, keep side-notes, add figure descriptions to the paragraph
that refers to the figure, and give each figure its own chunk.

Implemented over the cleaned blocks rather than Docling's HybridChunker, because the cleaning
(side-notes, page markers, page-break merges) happens after Docling (spec v1.2)."""

from core.models import INDEXABLE_SECTIONS, Chunk, CleanDocument
from ingestion.chunking.common import (
    estimate_tokens,
    figure_chunks,
    figures_by_block,
    pack,
    sections,
    text_chunk,
)

__all__ = ["MAX_TOKENS", "STRATEGY", "chunk_section", "estimate_tokens"]

STRATEGY = "section"
MAX_TOKENS = 512


def chunk_section(
    doc: CleanDocument,
    max_tokens: int = MAX_TOKENS,
    indexable_sections: frozenset[str] = INDEXABLE_SECTIONS,
) -> list[Chunk]:
    figures = figures_by_block(doc)
    chunks = [
        text_chunk(doc, group, f"p{group[0].pdf_pages[0]:03d}_{name}_{n:02d}", STRATEGY, figures)
        for name, blocks in sections(doc, indexable_sections)
        for n, group in enumerate(pack(blocks, max_tokens), start=1)
    ]
    return chunks + figure_chunks(doc, STRATEGY, indexable_sections)
