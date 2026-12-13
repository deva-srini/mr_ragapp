"""Layout + OCR with Docling and RapidOCR.

Spec §5.2; settings come from docs/experiments/spike-ocr.md.
"""

import io
from collections import defaultdict
from collections.abc import Callable
from functools import cache
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.node import DocItem
from docling_core.types.doc.items.picture.picture import PictureItem
from PIL import Image
from rapidocr import RapidOCR

from core.models import BBox, LayoutItem

OCR_ENGINE = "docling+rapidocr"

SaveCrop = Callable[[int, int, bytes], str]  # (pdf_page, picture_index, png) -> object key

# Boxed side-notes ("The loss of sight") are sometimes detected as pictures: small boxes in the
# right margin. See docs/experiments/spike-ocr.md, adjustment 1.
MARGIN_LEFT_RATIO = 0.75
MARGIN_NOTE_MAX_WIDTH_RATIO = 0.2
MARGIN_NOTE_MAX_HEIGHT = 60


def is_margin_note_box(box: BBox, page_width: float) -> bool:
    return (
        box.left >= MARGIN_LEFT_RATIO * page_width
        and box.width <= MARGIN_NOTE_MAX_WIDTH_RATIO * page_width
        and box.height <= MARGIN_NOTE_MAX_HEIGHT
    )


def split_by_provenance[B](
    text: str, provs: list[tuple[int, B, tuple[int, int]]]
) -> list[tuple[int, B, str]]:
    """Docling joins text that it thinks runs on across a page break into one item, with one
    provenance entry (page, box, character range) per page. Split it back into per-page pieces."""
    if len(provs) == 1:
        page_no, box, _ = provs[0]
        return [(page_no, box, text)]
    return [(page_no, box, text[start:end].strip()) for page_no, box, (start, end) in provs]


def _png(image: Image.Image | None) -> bytes:
    if image is None:
        return b""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@cache
def _rapidocr() -> RapidOCR:
    return RapidOCR()


def read_text(png: bytes) -> str:
    result = _rapidocr()(Image.open(io.BytesIO(png)))
    return " ".join(
        getattr(result, "txts", None) or ()
    )  # union return type; only full OCR has txts


def build_converter() -> DocumentConverter:
    options = PdfPipelineOptions(
        do_ocr=True,
        do_table_structure=False,
        generate_picture_images=True,
        images_scale=2.0,
        ocr_options=RapidOcrOptions(lang=["en"], mode=OcrMode.FULL_PAGE),
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def convert(pdf: Path, converter: DocumentConverter | None = None) -> DoclingDocument:
    return (converter or build_converter()).convert(pdf).document


def page_sizes(doc: DoclingDocument) -> dict[int, tuple[float, float]]:
    return {no: (page.size.width, page.size.height) for no, page in doc.pages.items()}


def layout_items_by_page(doc: DoclingDocument, save_crop: SaveCrop) -> dict[int, list[LayoutItem]]:
    """Body items in reading order, grouped by page. Page furniture (header/footer) is skipped."""
    sizes = page_sizes(doc)
    items: dict[int, list[LayoutItem]] = defaultdict(list)
    picture_counts: dict[int, int] = defaultdict(int)
    for item, _level in doc.iterate_items():
        if not isinstance(item, DocItem) or not item.prov:
            continue
        label = str(item.label.value)
        if not isinstance(item, PictureItem):
            pieces = split_by_provenance(
                getattr(item, "text", "") or "",
                [(p.page_no, p.bbox, (p.charspan[0], p.charspan[1])) for p in item.prov],
            )
            for page_no, box, text in pieces:
                box = box.to_top_left_origin(sizes[page_no][1])
                bbox = BBox(left=box.l, top=box.t, right=box.r, bottom=box.b)
                items[page_no].append(LayoutItem(label=label, text=text, bbox=bbox))
            continue
        page_no = item.prov[0].page_no
        page_width, page_height = sizes[page_no]
        box = item.prov[0].bbox.to_top_left_origin(page_height)
        bbox = BBox(left=box.l, top=box.t, right=box.r, bottom=box.b)
        png = _png(item.get_image(doc))
        image_key = save_crop(page_no, picture_counts[page_no], png) if png else None
        picture_counts[page_no] += 1
        if png and is_margin_note_box(bbox, page_width):
            text = read_text(png)
            if text:
                items[page_no].append(
                    LayoutItem(label="text", text=text, bbox=bbox, image_key=image_key)
                )
            continue
        items[page_no].append(LayoutItem(label=label, text="", bbox=bbox, image_key=image_key))
    return dict(items)
