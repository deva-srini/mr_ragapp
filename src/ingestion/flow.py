"""Ingestion run (spec §5.1). `run_ingestion` is the plain pipeline; `ingest_flow` is the same
pipeline as a Prefect flow, which adds run history and the local Prefect UI."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from prefect import flow

from core.config import Settings, load_settings
from core.metrics import METRICS_DDL, MetricsCollector
from core.models import ParsedPage
from core.storage.object_store import ObjectStore, make_object_store
from core.storage.sqlite import connect
from ingestion import ocr
from ingestion.pages import doc_id_from_path, doc_version_of, extract_page_images
from ingestion.structure import build_document, to_markdown

INGESTION_DDL = (
    """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    doc_version TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    summary TEXT
);
"""
    + METRICS_DDL
)


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"


def run_ingestion(source: Path, settings: Settings | None = None) -> str:
    settings = settings or load_settings()
    store = make_object_store(settings)
    doc_id, doc_version = doc_id_from_path(source), doc_version_of(source)
    prefix = f"parsed/{doc_id}/{doc_version}"
    run_id = new_run_id()
    metrics = MetricsCollector(run_id)
    db_path = settings.data_dir / "ingestion.db"
    started = datetime.now(UTC).isoformat()
    with connect(db_path, INGESTION_DDL) as conn:
        conn.execute(
            "INSERT INTO runs (run_id, doc_id, doc_version, source, status, started_at)"
            " VALUES (?, ?, ?, ?, 'running', ?)",
            (run_id, doc_id, doc_version, str(source), started),
        )

    status = "failed"
    try:
        with metrics.timer("source"):
            store.put_file(f"raw/{doc_id}/{doc_version}.pdf", source)

        with metrics.timer("pages"):
            page_images = list(extract_page_images(source))
            for page in page_images:
                store.put_bytes(f"{prefix}/pages/{page.pdf_page:03d}.jpg", page.jpeg)
        metrics.record("pages_total", len(page_images), stage="pages", unit="pages")

        with metrics.timer("ocr"):
            pages = _ocr_pages(source, store, prefix, doc_id, doc_version)
        metrics.record("layout_items", sum(len(p.items) for p in pages), stage="ocr")
        metrics.record(
            "pictures",
            sum(1 for p in pages for i in p.items if i.label == "picture"),
            stage="ocr",
        )

        with metrics.timer("structure"):
            document = build_document(pages)
            store.put_bytes(f"{prefix}/document.json", document.model_dump_json().encode())
            store.put_bytes(f"{prefix}/document.md", to_markdown(document).encode())
        metrics.record("chapters", len(document.chapters), stage="structure")
        metrics.record("blocks", len(document.blocks), stage="structure")
        metrics.record(
            "sidenotes", sum(len(b.sidenotes) for b in document.blocks), stage="structure"
        )
        metrics.record(
            "indexable_blocks", sum(1 for b in document.blocks if b.indexable), stage="structure"
        )
        status = "succeeded"
    finally:
        summary = {
            "pages_total": metrics.total("pages_total", "pages"),
            "layout_items": metrics.total("layout_items", "ocr"),
            "pictures": metrics.total("pictures", "ocr"),
            "chapters": metrics.total("chapters", "structure"),
            "blocks": metrics.total("blocks", "structure"),
        }
        with connect(db_path, INGESTION_DDL) as conn:
            conn.execute(
                "UPDATE runs SET status = ?, finished_at = ?, summary = ? WHERE run_id = ?",
                (status, datetime.now(UTC).isoformat(), json.dumps(summary), run_id),
            )
            metrics.persist(conn)
        metrics.print_summary()
    return run_id


def _ocr_pages(
    source: Path, store: ObjectStore, prefix: str, doc_id: str, doc_version: str
) -> list[ParsedPage]:
    def save_crop(pdf_page: int, index: int, png: bytes) -> str:
        key = f"{prefix}/pictures/{pdf_page:03d}_{index}.png"
        store.put_bytes(key, png)
        return key

    doc = ocr.convert(source)
    sizes = ocr.page_sizes(doc)
    items = ocr.layout_items_by_page(doc, save_crop)
    pages = []
    for pdf_page in sorted(sizes):
        width, height = sizes[pdf_page]
        page = ParsedPage(
            doc_id=doc_id,
            doc_version=doc_version,
            pdf_page=pdf_page,
            width=width,
            height=height,
            image_key=f"{prefix}/pages/{pdf_page:03d}.jpg",
            items=items.get(pdf_page, []),
            ocr_engine=ocr.OCR_ENGINE,
        )
        store.put_bytes(f"{prefix}/pages/{pdf_page:03d}.json", page.model_dump_json().encode())
        pages.append(page)
    return pages


@flow(name="ingest")
def ingest_flow(source: Path) -> str:
    return run_ingestion(source)
