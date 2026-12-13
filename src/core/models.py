"""Data models shared across modules."""

from typing import Literal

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


SectionKind = Literal[
    "front_matter", "introduction", "chapter", "appendix", "teacher_notes", "index", "footnotes"
]
BlockKind = Literal["heading", "paragraph", "caption", "picture", "questions", "remember"]
INDEXABLE_SECTIONS: frozenset[str] = frozenset({"introduction", "chapter", "appendix"})


class Block(BaseModel):
    """A cleaned unit of the book (spec §5.3). Side-notes are attached to their paragraph."""

    block_id: str  # "<first pdf page>-<n>", e.g. "040-03"
    kind: BlockKind
    text: str
    pdf_pages: list[int]
    printed_pages: list[str]
    section_kind: SectionKind
    part: str | None = None
    chapter: int | None = None
    chapter_title: str | None = None
    section: str | None = None  # appendix or front-matter heading
    heading_path: str
    sidenotes: list[str] = []
    image_key: str | None = None
    bbox: BBox  # on the first page
    content_hash: str

    @property
    def indexable(self) -> bool:
        return self.section_kind in INDEXABLE_SECTIONS and self.kind != "questions"


class Chapter(BaseModel):
    number: int
    title: str
    part: str
    pdf_page: int


class Figure(BaseModel):
    """A captioned figure: one or more pictures sharing a caption (spec §5.4)."""

    figure_id: str  # "fig13", "fig30-31"
    numbers: list[int]
    caption: str
    pdf_page: int
    printed_pages: list[str]
    chapter: int | None
    section_kind: SectionKind
    heading_path: str
    image_keys: list[str]
    linked_block_id: str | None
    description: str | None = None
    visible_elements: list[str] = []


class CleanDocument(BaseModel):
    doc_id: str
    doc_version: str
    chapters: list[Chapter]
    blocks: list[Block]
    figures: list[Figure] = []
