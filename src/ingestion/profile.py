"""Document profiles (spec §5.0): everything about one document's layout that the generic
pipeline needs to know, as data. One YAML file per document in `config/documents/`."""

import re
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from core.config import DEFAULT_CONFIG_DIR
from core.models import INDEXABLE_SECTIONS, BlockKind, SectionKind

PROFILES_DIR = DEFAULT_CONFIG_DIR / "documents"


class OcrRules(BaseModel):
    # force: OCR every page (scans); auto: use the PDF's text layer, OCR only where it has none
    mode: Literal["force", "auto"] = "force"
    lang: list[str] = ["en"]
    images_scale: float = 2.0


class SideNoteRules(BaseModel):
    """Notes printed in a side column, kept apart from the body text and attached to the
    paragraph beside them."""

    min_left_ratio: float  # an item starting right of this share of the page width
    # small boxed notes that layout detects as pictures are OCR'd as text instead
    box_max_width_ratio: float = 0.2
    box_max_height: float = 60.0


class HeadingRules(BaseModel):
    """With no patterns set, every heading Docling finds starts a new `body` section."""

    chapter: str | None = None  # e.g. "^CHAPTER\\s*([IVXL]+)$"; chapters are numbered in order
    part: str | None = None  # group 1 is the part's number
    contents_heading: str | None = None  # the contents page's heading, e.g. "CONTENTS"
    contents_entry: str | None = None  # group 1: chapter number (digits or roman), group 2: title
    contents_title_min_similarity: float = 0.85
    introduction: list[str] = []  # headings (upper case) that open the introduction
    back_matter: dict[str, SectionKind] = {}  # heading prefix (upper case) -> section kind
    start_section: SectionKind = "body"  # section kind before the first heading that sets one


class FigureRules(BaseModel):
    caption_start: str = r"(?i)^fig(?:ure)?s?\.?\s*\d"
    numbers: str = r"(?i)^fig(?:ure)?s?\.?\s*([\d\s,and]+?)[.:]"  # group 1: the figure numbers
    mention: str = r"(?i)\bFig(?:ure)?s?\.?\s+(\d+)(?:\s*(?:and|,)\s*(\d+))?"


class ChunkingRules(BaseModel):
    strategy: Literal["section", "hierarchical"] = "section"
    max_tokens: int = 512  # `section` chunk size
    child_tokens: int = 150  # `hierarchical`: searched children
    parent_tokens: int = 1500  # `hierarchical`: parents sent to the model
    indexable_sections: list[SectionKind] = sorted(INDEXABLE_SECTIONS)  # pyright: ignore


class DocumentProfile(BaseModel):
    doc_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_]{1,62}[a-z0-9]$")
    title: str
    display_name: str | None = None  # how the assistant names the book to users
    description: str = ""
    year: int | None = None
    example_questions: list[str] = []
    source: Path
    ocr: OcrRules = OcrRules()
    clutter: list[str] = []  # lines to drop: browser headers, running titles, page counters
    page_label: str | None = None  # printed page label at the start of an item; group 1 = label
    inline_page_label: str | None = None  # the same inside a paragraph
    page_label_max_step: int = 6
    sidenotes: SideNoteRules | None = None
    paragraph_kinds: dict[str, BlockKind] = {}  # paragraph prefix -> kind, e.g. "Questions."
    headings: HeadingRules = HeadingRules()
    figures: FigureRules = FigureRules()
    chunking: ChunkingRules = ChunkingRules()


@cache
def rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def load_profile(doc_id: str, profiles_dir: Path = PROFILES_DIR) -> DocumentProfile:
    path = profiles_dir / f"{doc_id}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"no document profile at {path}")
    profile = DocumentProfile.model_validate(yaml.safe_load(path.read_text()))
    if profile.doc_id != doc_id:
        raise ValueError(f"{path} declares doc_id {profile.doc_id!r}")
    return profile


def profile_ids(profiles_dir: Path = PROFILES_DIR) -> list[str]:
    return sorted(p.stem for p in profiles_dir.glob("*.yaml"))
