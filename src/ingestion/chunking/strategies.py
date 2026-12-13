"""The other chunking strategies compared in experiment E2 (spec §5.5); `section` lives in
`section.py`. All take the cleaned document and return chunks in reading order."""

from collections.abc import Callable, Sequence
from typing import Protocol

import numpy as np

from core.models import INDEXABLE_SECTIONS, Block, Chunk, CleanDocument
from ingestion.chunking.common import (
    estimate_tokens,
    figure_chunks,
    figures_by_block,
    pack,
    sections,
    sentence_pieces,
    split_long,
    text_chunk,
)
from ingestion.chunking.section import chunk_section

ALL = frozenset(INDEXABLE_SECTIONS)


def _chunk_id(group: list[Block], name: str, n: int) -> str:
    return f"p{group[0].pdf_pages[0]:03d}_{name}_{n:02d}"


def chunk_paragraph(
    doc: CleanDocument, indexable: frozenset[str] = ALL, min_tokens: int = 80, max_tokens: int = 512
) -> list[Chunk]:
    """One chunk per paragraph with its side-notes; short paragraphs join the next one in the
    same section."""
    figures = figures_by_block(doc)
    chunks: list[Chunk] = []
    for name, blocks in sections(doc, indexable):
        groups: list[list[Block]] = []
        pending: list[Block] = []
        for block in blocks:
            for piece in split_long(block, max_tokens):
                pending.append(piece)
                if estimate_tokens("\n\n".join(b.text for b in pending)) >= min_tokens:
                    groups.append(pending)
                    pending = []
        if pending:  # a short tail joins the previous paragraph
            if groups:
                groups[-1] += pending
            else:
                groups.append(pending)
        chunks += [
            text_chunk(doc, g, _chunk_id(g, name, n), "paragraph", figures)
            for n, g in enumerate(groups, start=1)
        ]
    return chunks + figure_chunks(doc, "paragraph", indexable)


def chunk_fixed(
    doc: CleanDocument, indexable: frozenset[str] = ALL, size: int = 400, overlap: int = 60
) -> list[Chunk]:
    """Windows of whole sentences of about `size` tokens, overlapping by about `overlap` tokens,
    ignoring paragraph structure but not section boundaries."""
    figures = figures_by_block(doc)
    chunks: list[Chunk] = []
    for name, blocks in sections(doc, indexable):
        sentences = [s for b in blocks for s in sentence_pieces(b)]
        start, n = 0, 1
        while start < len(sentences):
            end, tokens = start, 0
            while end < len(sentences) and (tokens == 0 or tokens < size):
                tokens += estimate_tokens(sentences[end].text)
                end += 1
            window = sentences[start:end]
            chunks.append(text_chunk(doc, window, _chunk_id(window, name, n), "fixed", figures))
            if end >= len(sentences):
                break
            back, carried = end, 0  # step back over about `overlap` tokens of sentences
            while back - 1 > start and carried < overlap:
                back -= 1
                carried += estimate_tokens(sentences[back].text)
            start, n = back, n + 1
    return chunks + figure_chunks(doc, "fixed", indexable)


def chunk_hierarchical(
    doc: CleanDocument,
    indexable: frozenset[str] = ALL,
    child_tokens: int = 150,
    parent_tokens: int = 1500,
) -> tuple[list[Chunk], list[Chunk]]:
    """Small children (searched) and their parents (sent to the model). Returns
    (children + figure chunks, parents)."""
    figures = figures_by_block(doc)
    children: list[Chunk] = []
    parents: list[Chunk] = []
    for name, blocks in sections(doc, indexable):
        for n, group in enumerate(pack(blocks, parent_tokens), start=1):
            parent_id = f"{_chunk_id(group, name, n)}_P"
            parents.append(
                text_chunk(doc, group, parent_id, "hierarchical", figures, chunk_level="parent")
            )
            children += [
                text_chunk(
                    doc,
                    piece,
                    f"{parent_id}_c{c:02d}",
                    "hierarchical",
                    figures,
                    chunk_level="child",
                    parent_id=parent_id,
                )
                for c, piece in enumerate(pack(group, child_tokens), start=1)
            ]
    return children + figure_chunks(doc, "hierarchical", indexable), parents


class TextEmbedder(Protocol):
    def __call__(self, texts: list[str]) -> list[list[float]]: ...


def chunk_semantic(
    doc: CleanDocument,
    embed: TextEmbedder,
    indexable: frozenset[str] = ALL,
    window: int = 3,
    percentile: float = 90.0,
    min_tokens: int = 100,
    max_tokens: int = 512,
) -> list[Chunk]:
    """Cut where the meaning changes most: embed a window of `window` sentences around each
    sentence, and cut after a sentence when the distance to the next window is above the
    document's `percentile`, once the chunk has `min_tokens` (and always at `max_tokens`)."""
    figures = figures_by_block(doc)
    per_section = [
        (name, [s for b in blocks for s in sentence_pieces(b)])
        for name, blocks in sections(doc, indexable)
    ]
    texts = []
    for _, sentences in per_section:
        for i in range(len(sentences)):
            lo, hi = max(0, i - window // 2), min(len(sentences), i + window // 2 + 1)
            texts.append(" ".join(s.text for s in sentences[lo:hi]))
    if not texts:
        return figure_chunks(doc, "semantic", indexable)
    vectors = np.array(embed(texts), dtype=float)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    distances: list[np.ndarray] = []
    offset = 0
    for _, sentences in per_section:
        block = vectors[offset : offset + len(sentences)]
        distances.append(1 - np.sum(block[:-1] * block[1:], axis=1))
        offset += len(sentences)
    joined = (
        np.concatenate([d for d in distances if len(d)])
        if any(len(d) for d in distances)
        else np.array([0.0])
    )
    threshold = float(np.percentile(joined, percentile))

    chunks: list[Chunk] = []
    for (name, sentences), gaps in zip(per_section, distances, strict=True):
        groups: list[list[Block]] = [[]]
        for i, sentence in enumerate(sentences):
            current = groups[-1]
            if current and _tokens([*current, sentence]) > max_tokens:
                current = []
                groups.append(current)
            current.append(sentence)
            if i < len(gaps) and gaps[i] > threshold and _tokens(current) >= min_tokens:
                groups.append([])
        groups = [g for g in groups if g]
        if (  # a short section tail joins the chunk before it
            len(groups) > 1
            and _tokens(groups[-1]) < min_tokens // 2
            and _tokens(groups[-2] + groups[-1]) <= max_tokens
        ):
            tail = groups.pop()
            groups[-1] += tail
        chunks += [
            text_chunk(doc, g, _chunk_id(g, name, n), "semantic", figures)
            for n, g in enumerate(groups, start=1)
        ]
    return chunks + figure_chunks(doc, "semantic", indexable)


def _tokens(pieces: list[Block]) -> int:
    return estimate_tokens(" ".join(p.text for p in pieces))


ContextWriter = Callable[[str, Chunk], str]  # (section text, chunk) -> one or two sentences


def chunk_section_ctx(
    doc: CleanDocument, write_context: ContextWriter, indexable: frozenset[str] = ALL
) -> list[Chunk]:
    """`section` chunks with a model-written context line (Anthropic's "contextual retrieval")."""
    chunks = chunk_section(doc, indexable_sections=indexable)
    section_text: dict[str, str] = {}
    for _, blocks in sections(doc, indexable):
        text = "\n\n".join(b.text for b in blocks)
        for block in blocks:
            section_text[block.block_id] = text
    result: list[Chunk] = []
    for chunk in chunks:
        if chunk.chunk_type == "text":
            context = write_context(section_text[chunk.block_ids[0]], chunk)
            chunk = chunk.model_copy(update={"context": context})
        result.append(chunk.model_copy(update={"strategy": "section_ctx"}))
    return result


def parents_by_id(parents: Sequence[Chunk]) -> dict[str, Chunk]:
    return {p.chunk_id: p for p in parents}
