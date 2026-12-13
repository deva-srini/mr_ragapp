"""Data models shared across modules."""

from pydantic import BaseModel


class BBox(BaseModel):
    """Box in page points, top-left origin (top < bottom)."""

    left: float
    top: float
    right: float
    bottom: float

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def height(self) -> float:
        return self.bottom - self.top


class LayoutItem(BaseModel):
    """One item found by the layout model + OCR, before cleaning (spec §5.2)."""

    label: str  # Docling label: section_header, text, list_item, caption, picture, ...
    text: str
    bbox: BBox
    image_key: str | None = None  # object-store key of the crop, for pictures


class ParsedPage(BaseModel):
    doc_id: str
    doc_version: str
    pdf_page: int  # 1-based page number in the PDF
    width: float  # page size in points
    height: float
    image_key: str  # the page's embedded scan
    items: list[LayoutItem]
    ocr_engine: str
