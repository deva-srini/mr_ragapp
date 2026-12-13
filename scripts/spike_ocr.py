"""Throwaway spike (T2): run Docling + RapidOCR on the hardest pages and dump what comes out.

Usage: uv run --extra ingest python scripts/spike_ocr.py raw/principles_of_public_health.pdf out_dir
"""

import json
import sys
import time
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

SPIKE_PAGES = [6, 8, 21, 22, 40, 83]


def build_converter(ocr_scale: float) -> DocumentConverter:
    options = PdfPipelineOptions(
        do_ocr=True,
        do_table_structure=False,
        generate_picture_images=True,
        images_scale=2.0,
        ocr_options=RapidOcrOptions(lang=["en"], mode=OcrMode.FULL_PAGE, scale=ocr_scale),
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


def dump_page(pdf: Path, page: int, converter: DocumentConverter, out: Path) -> dict:
    start = time.perf_counter()
    result = converter.convert(pdf, page_range=(page, page))
    seconds = time.perf_counter() - start
    doc = result.document
    items = []
    for item, _level in doc.iterate_items():
        prov = getattr(item, "prov", None) or []
        bbox = prov[0].bbox.as_tuple() if prov else None
        items.append(
            {
                "label": str(getattr(item, "label", "")),
                "text": getattr(item, "text", ""),
                "bbox": [round(v) for v in bbox] if bbox else None,
            }
        )
    (out / f"p{page:03d}.json").write_text(json.dumps(items, indent=1))
    (out / f"p{page:03d}.md").write_text(doc.export_to_markdown())
    for i, picture in enumerate(doc.pictures):
        image = picture.get_image(doc)
        if image is not None:
            image.save(out / f"p{page:03d}_fig{i}.png")
    return {
        "page": page,
        "seconds": round(seconds, 1),
        "items": len(items),
        "pictures": len(doc.pictures),
    }


def main() -> None:
    pdf, out_root = Path(sys.argv[1]), Path(sys.argv[2])
    for scale in (1.0, 2.0):
        out = out_root / f"rapidocr_scale{scale:g}"
        out.mkdir(parents=True, exist_ok=True)
        converter = build_converter(scale)
        stats = [dump_page(pdf, page, converter, out) for page in SPIKE_PAGES]
        (out / "stats.json").write_text(json.dumps(stats, indent=1))
        print(scale, stats)


if __name__ == "__main__":
    main()
