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


# "body": a section of a document whose profile has no chapter rules (spec §5.0)
SectionKind = Literal[
    "front_matter",
    "introduction",
    "chapter",
    "body",
    "appendix",
    "teacher_notes",
    "index",
    "footnotes",
]
BlockKind = Literal["heading", "paragraph", "caption", "picture", "questions", "remember"]
INDEXABLE_SECTIONS: frozenset[str] = frozenset({"introduction", "chapter", "body", "appendix"})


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
    ocr_engine: str = ""


ChunkType = Literal["text", "figure"]
ChunkLevel = Literal["flat", "child", "parent"]
MetadataValue = str | int | float | bool


class Chunk(BaseModel):
    """A retrievable unit (spec §5.6). `text` is what gets embedded; `body` is the book's own
    words, which answer quotes are checked against."""

    chunk_id: str  # p{first_pdf_page:03d}_{section_slug}_{n:02d}
    doc_id: str
    doc_version: str
    strategy: str
    index_version: str = ""
    chunk_type: ChunkType
    chunk_level: ChunkLevel = "flat"
    parent_id: str | None = None
    text: str
    body: str
    pdf_page_start: int
    pdf_page_end: int
    printed_pages: list[str]
    section_kind: SectionKind
    part: str | None = None
    chapter: int | None = None
    chapter_title: str | None = None
    section: str | None = None
    heading_path: str
    sidenotes: list[str] = []
    figure_ids: list[str] = []
    block_ids: list[str] = []
    block_hashes: list[str] = []
    summary: str = ""
    keywords: list[str] = []
    questions: list[str] = []
    content_hash: str
    ocr_engine: str = ""

    def chroma_metadata(self) -> dict[str, MetadataValue]:
        """Chroma metadata must be flat scalars: lists are joined, missing values dropped."""
        joined = {
            "printed_pages": "-".join(self.printed_pages[:1] + self.printed_pages[-1:])
            if len(self.printed_pages) > 1
            else "".join(self.printed_pages),
            "sidenotes": " | ".join(self.sidenotes),
            "figure_ids": ",".join(self.figure_ids),
            "block_hashes": ",".join(self.block_hashes),
            "keywords": ", ".join(self.keywords),
            "questions": " | ".join(self.questions),
        }
        scalars = self.model_dump(
            exclude={
                "text",
                "body",
                "printed_pages",
                "sidenotes",
                "figure_ids",
                "block_ids",
                "block_hashes",
                "keywords",
                "questions",
            }
        )
        return {k: v for k, v in {**scalars, **joined}.items() if v is not None}
