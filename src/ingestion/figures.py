"""Figures: pair captions with their pictures, link them to text, describe them (spec §5.4)."""

import hashlib
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

from pydantic import BaseModel

from core.models import Block, CleanDocument, Figure
from core.storage.object_store import ObjectStore
from ingestion.profile import FigureRules, rx

CAPTION_BELOW_TOLERANCE = 20.0  # points; a caption sits just under its picture


class FigureDescription(BaseModel):
    description: str  # two to four plain sentences
    visible_elements: list[str]  # short labels of what can be seen, for search


class FigureDescriber(Protocol):
    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription: ...


def figure_numbers(caption: str, rules: FigureRules) -> list[int]:
    match = rx(rules.numbers).match(caption)
    return [int(n) for n in re.findall(r"\d+", match.group(1))] if match else []


def collect_figures(doc: CleanDocument, rules: FigureRules | None = None) -> list[Figure]:
    """One Figure per numbered caption, with the pictures above it on the same page."""
    rules = rules or FigureRules()
    figures: list[Figure] = []
    claimed: set[str] = set()
    pictures = [b for b in doc.blocks if b.kind == "picture" and b.image_key]
    for caption in _merged_captions(doc.blocks, rules):
        numbers = figure_numbers(caption.text, rules)
        if not numbers:
            continue
        page = caption.pdf_pages[0]
        candidates = [p for p in pictures if p.pdf_pages[0] == page and p.block_id not in claimed]
        chosen = sorted(candidates, key=lambda p: _distance(p, caption))[: len(numbers)]
        if not chosen:
            continue
        claimed.update(p.block_id for p in chosen)
        figures.append(
            Figure(
                figure_id="fig" + "-".join(str(n) for n in numbers),
                numbers=numbers,
                caption=caption.text,
                pdf_page=page,
                printed_pages=caption.printed_pages,
                chapter=caption.chapter,
                section_kind=caption.section_kind,
                heading_path=caption.heading_path,
                image_keys=[
                    p.image_key for p in sorted(chosen, key=lambda p: p.bbox.left) if p.image_key
                ],
                linked_block_id=_linked_block(doc.blocks, caption, numbers, rules),
            )
        )
    return figures


def describe_figures(
    figures: Sequence[Figure],
    store: ObjectStore,
    describer: FigureDescriber,
    prompt_version: str,
    model: str,
    context_by_block: dict[str, str] | None = None,
    workers: int = 4,
) -> list[Figure]:
    """Describe each figure, reusing a cached description when images, caption, context, prompt
    and model are unchanged (re-runs and incremental updates cost nothing)."""
    context_by_block = context_by_block or {}

    def one(figure: Figure) -> Figure:
        images = [store.get_bytes(key) for key in figure.image_keys]
        context = context_by_block.get(figure.linked_block_id or "", "")
        digest = hashlib.sha256()
        for part in [
            *images,
            figure.caption.encode(),
            context.encode(),
            prompt_version.encode(),
            model.encode(),
        ]:
            digest.update(hashlib.sha256(part).digest())
        cache_key = f"cache/figures/{digest.hexdigest()[:32]}.json"
        if store.exists(cache_key):
            result = FigureDescription.model_validate_json(store.get_bytes(cache_key))
        else:
            result = describer.describe(images, figure.caption, context)
            store.put_bytes(cache_key, result.model_dump_json().encode())
        return figure.model_copy(
            update={"description": result.description, "visible_elements": result.visible_elements}
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, figures))


def _merged_captions(blocks: list[Block], rules: FigureRules) -> list[Block]:
    """A caption line without a figure number continues the caption before it on the same page."""
    merged: list[Block] = []
    for block in blocks:
        if block.kind != "caption":
            continue
        previous = merged[-1] if merged else None
        if (
            previous
            and not figure_numbers(block.text, rules)
            and previous.pdf_pages == block.pdf_pages
        ):
            merged[-1] = previous.model_copy(update={"text": f"{previous.text} {block.text}"})
        else:
            merged.append(block)
    return merged


def _distance(picture: Block, caption: Block) -> tuple[bool, bool, float]:
    """Prefer pictures above the caption that overlap it horizontally, then the closest."""
    above = picture.bbox.bottom <= caption.bbox.top + CAPTION_BELOW_TOLERANCE
    overlap = min(picture.bbox.right, caption.bbox.right) - max(
        picture.bbox.left, caption.bbox.left
    )
    gap = abs(caption.bbox.top - picture.bbox.bottom)
    return (not above, overlap <= 0, gap)


def _linked_block(
    blocks: list[Block], caption: Block, numbers: list[int], rules: FigureRules
) -> str | None:
    """The paragraph that names the figure ("In Figure 13 we see…"), else the paragraph closest
    to the caption on the same page."""
    text_blocks = [b for b in blocks if b.kind in ("paragraph", "remember")]
    for block in text_blocks:
        if block.chapter != caption.chapter:
            continue
        for match in rx(rules.mention).finditer(block.text):
            mentioned = {int(n) for n in match.groups() if n}
            if mentioned & set(numbers):
                return block.block_id
    same_page = [b for b in text_blocks if caption.pdf_pages[0] in b.pdf_pages]
    if not same_page:
        return None
    centre = (caption.bbox.top + caption.bbox.bottom) / 2
    return min(same_page, key=lambda b: abs((b.bbox.top + b.bbox.bottom) / 2 - centre)).block_id


def document_context(doc: CleanDocument) -> dict[str, str]:
    return {b.block_id: b.text for b in doc.blocks}
