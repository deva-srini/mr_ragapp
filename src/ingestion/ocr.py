"""Layout + OCR with Docling and RapidOCR.

Spec §5.2; settings come from docs/experiments/spike-ocr.md.
"""

import io
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.node import DocItem
from docling_core.types.doc.items.picture.picture import PictureItem

from core.models import BBox, LayoutItem

OCR_ENGINE = "docling+rapidocr"

SaveCrop = Callable[[int, int, bytes], str]  # (pdf_page, picture_index, png) -> object key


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
    heights = {no: size[1] for no, size in page_sizes(doc).items()}
    items: dict[int, list[LayoutItem]] = defaultdict(list)
    picture_counts: dict[int, int] = defaultdict(int)
    for item, _level in doc.iterate_items():
        if not isinstance(item, DocItem) or not item.prov:
            continue
        prov = item.prov
        page_no = prov[0].page_no
        box = prov[0].bbox.to_top_left_origin(heights[page_no])
        image_key = None
        if isinstance(item, PictureItem):
            image = item.get_image(doc)
            if image is not None:
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                image_key = save_crop(page_no, picture_counts[page_no], buffer.getvalue())
            picture_counts[page_no] += 1
        items[page_no].append(
            LayoutItem(
                label=str(item.label.value),
                text=getattr(item, "text", "") or "",
                bbox=BBox(left=box.l, top=box.t, right=box.r, bottom=box.b),
                image_key=image_key,
            )
        )
    return dict(items)
