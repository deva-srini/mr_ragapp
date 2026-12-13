"""The generic ingestion pipeline (spec §5.0, §5.1).

`IngestionPipeline` runs every stage for one document, driven by its `DocumentProfile`. Each
stage is a method, so a document whose layout needs more than a profile can say subclasses the
pipeline and overrides just that stage (see `ingestion/documents/`)."""

import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import chromadb

from core.config import Settings, load_settings
from core.metrics import MetricsCollector
from core.models import Chunk, CleanDocument, Figure, ParsedPage
from core.prompts import load_prompt
from core.storage.chroma import create_index
from core.storage.object_store import ObjectStore, make_object_store
from core.storage.snapshot import (
    Manifest,
    index_version_for,
    manifest_key,
    pack,
    snapshot_key,
)
from core.storage.sqlite import connect
from ingestion.chunking.section import chunk_section
from ingestion.chunking.strategies import chunk_hierarchical
from ingestion.embed import CohereEmbedder, DocumentEmbedder, embed_chunks
from ingestion.enrich import ChunkEnricher, enrich_chunks
from ingestion.figures import (
    FigureDescriber,
    collect_figures,
    describe_figures,
    document_context,
)
from ingestion.pages import PageImage, doc_version_of, extract_page_images
from ingestion.profile import DocumentProfile
from ingestion.review import approve
from ingestion.runs import INGESTION_DDL, ReviewError
from ingestion.structure import build_document, to_markdown

FIGURE_PROMPT = "figure_description.v1"
METADATA_PROMPT = "chunk_metadata.v1"


@dataclass(frozen=True)
class IngestionServices:
    """External services the pipeline calls; tests pass fakes so no paid API is used."""

    describer: FigureDescriber
    enricher: ChunkEnricher
    embedder: DocumentEmbedder

    @classmethod
    def from_settings(cls, settings: Settings) -> "IngestionServices":
        import cohere

        from core.llm import client_from_settings
        from ingestion.claude import ClaudeChunkEnricher, ClaudeFigureDescriber

        client = client_from_settings(settings)
        return cls(
            describer=ClaudeFigureDescriber(
                settings.models.figure, load_prompt(FIGURE_PROMPT), client
            ),
            enricher=ClaudeChunkEnricher(
                settings.models.metadata, load_prompt(METADATA_PROMPT), client
            ),
            embedder=CohereEmbedder(
                settings.models.embed,
                cohere.ClientV2(
                    api_key=settings.cohere_api_key.get_secret_value()
                    if settings.cohere_api_key
                    else None
                ),
            ),
        )


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:6]}"


class IngestionPipeline:
    """Ingest one document into a new, staged index version that waits for human review."""

    def __init__(
        self,
        profile: DocumentProfile,
        settings: Settings | None = None,
        services: IngestionServices | None = None,
    ) -> None:
        self.profile = profile
        self.settings = settings or load_settings()
        self._services = services

    @property
    def services(self) -> IngestionServices:
        if self._services is None:
            self._services = IngestionServices.from_settings(self.settings)
        return self._services

    # ---- stages: override in a document subclass when the profile is not enough ----

    def page_images(self, source: Path) -> list[PageImage]:
        return list(extract_page_images(source))

    def ocr(
        self, source: Path, store: ObjectStore, prefix: str, doc_version: str
    ) -> list[ParsedPage]:
        from ingestion import ocr  # needs Docling (the `ingest` extra)

        def save_crop(pdf_page: int, index: int, png: bytes) -> str:
            key = f"{prefix}/pictures/{pdf_page:03d}_{index}.png"
            store.put_bytes(key, png)
            return key

        doc = ocr.convert(source, self.profile.ocr)
        sizes = ocr.page_sizes(doc)
        items = ocr.layout_items_by_page(doc, save_crop, self.profile.sidenotes)
        pages = []
        for pdf_page in sorted(sizes):
            width, height = sizes[pdf_page]
            page = ParsedPage(
                doc_id=self.profile.doc_id,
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

    def normalise_caption(self, text: str) -> str:
        return text.strip()

    def build_structure(self, pages: list[ParsedPage]) -> CleanDocument:
        return build_document(pages, self.profile, self.normalise_caption)

    def collect_figures(self, document: CleanDocument) -> list[Figure]:
        return collect_figures(document, self.profile.figures)

    def chunk(self, document: CleanDocument) -> list[Chunk]:
        """Searched chunks first, then (for `hierarchical`) the parents they point to."""
        rules = self.profile.chunking
        indexable = frozenset(rules.indexable_sections)
        if rules.strategy == "hierarchical":
            children, parents = chunk_hierarchical(
                document, indexable, rules.child_tokens, rules.parent_tokens
            )
            return children + parents
        return chunk_section(document, rules.max_tokens, indexable)

    # ---- the run ----

    def run(self, source: Path | None = None, force_ocr: bool = False, review: bool = True) -> str:
        """OCR output depends only on the PDF bytes, so pages already OCR'd for the same
        doc_version are reused unless `force_ocr` is set. `review=False` (local development only)
        approves the new index straight away."""
        settings, profile = self.settings, self.profile
        if not review and settings.env == "prod":
            raise ReviewError("every knowledge update needs review in prod (spec §5.9)")
        source = source or profile.source
        services = self.services
        store = make_object_store(settings)
        doc_id, doc_version = profile.doc_id, doc_version_of(source)
        prefix = f"parsed/{doc_id}/{doc_version}"
        strategy = profile.chunking.strategy
        run_id = new_run_id()
        metrics = MetricsCollector(run_id)
        db_path = settings.data_dir / "ingestion.db"
        with connect(db_path, INGESTION_DDL) as conn:
            conn.execute(
                "INSERT INTO runs (run_id, doc_id, doc_version, source, status, started_at)"
                " VALUES (?, ?, ?, ?, 'running', ?)",
                (run_id, doc_id, doc_version, str(source), datetime.now(UTC).isoformat()),
            )

        status = "failed"
        index_version = ""
        try:
            with metrics.timer("source"):
                store.put_file(f"raw/{doc_id}/{doc_version}.pdf", source)

            with metrics.timer("pages"):
                page_images = self.page_images(source)
                for page in page_images:
                    store.put_bytes(f"{prefix}/pages/{page.pdf_page:03d}.jpg", page.jpeg)
            metrics.record("pages_total", len(page_images), stage="pages", unit="pages")

            with metrics.timer("ocr"):
                pages = None if force_ocr else _stored_pages(store, prefix, len(page_images))
                metrics.record("pages_reused", len(pages or []), stage="ocr")
                if pages is None:
                    pages = self.ocr(source, store, prefix, doc_version)
            metrics.record("layout_items", sum(len(p.items) for p in pages), stage="ocr")
            metrics.record(
                "pictures",
                sum(1 for p in pages for i in p.items if i.label == "picture"),
                stage="ocr",
            )

            with metrics.timer("structure"):
                document = self.build_structure(pages)
                store.put_bytes(f"{prefix}/document.json", document.model_dump_json().encode())
                store.put_bytes(f"{prefix}/document.md", to_markdown(document).encode())
            metrics.record("chapters", len(document.chapters), stage="structure")
            metrics.record("blocks", len(document.blocks), stage="structure")
            metrics.record(
                "sidenotes", sum(len(b.sidenotes) for b in document.blocks), stage="structure"
            )
            indexable = set(profile.chunking.indexable_sections)
            metrics.record(
                "indexable_blocks",
                sum(
                    1
                    for b in document.blocks
                    if b.section_kind in indexable and b.kind != "questions"
                ),
                stage="structure",
            )

            with metrics.timer("figures"):
                figures = describe_figures(
                    self.collect_figures(document),
                    store,
                    services.describer,
                    prompt_version=FIGURE_PROMPT,
                    model=settings.models.figure,
                    context_by_block=document_context(document),
                )
                document = document.model_copy(update={"figures": figures})
                store.put_bytes(f"{prefix}/document.json", document.model_dump_json().encode())
            metrics.record("figures", len(figures), stage="figures")

            with metrics.timer("chunk"):
                chunks = self.chunk(document)
            metrics.record("chunks", len(chunks), stage="chunk", unit="chunks")
            metrics.record(
                "figure_chunks", sum(1 for c in chunks if c.chunk_type == "figure"), stage="chunk"
            )

            with metrics.timer("metadata"):
                chunks = enrich_chunks(
                    chunks,
                    store,
                    services.enricher,
                    prompt_version=METADATA_PROMPT,
                    model=settings.models.metadata,
                )

            searched = [c for c in chunks if c.chunk_level != "parent"]
            parents = [c for c in chunks if c.chunk_level == "parent"]
            with metrics.timer("embed"):
                embeddings = embed_chunks(searched, store, services.embedder)
            metrics.record("embeddings", len(embeddings), stage="embed")
            metrics.record("parents", len(parents), stage="chunk")

            with metrics.timer("index"):
                index_version = index_version_for(doc_id, strategy, run_id)
                chunks = [c.model_copy(update={"index_version": index_version}) for c in chunks]
                searched = [c for c in chunks if c.chunk_level != "parent"]
                parents = [c for c in chunks if c.chunk_level == "parent"]
                store.put_bytes(
                    f"{prefix}/chunks/{strategy}.jsonl",
                    "\n".join(c.model_dump_json() for c in chunks).encode(),
                )
                index_dir = settings.data_dir / "chroma" / index_version
                shutil.rmtree(index_dir, ignore_errors=True)
                create_index(index_dir, doc_id, searched, embeddings, parents)
                archive = settings.data_dir / "snapshots" / f"{index_version}.tar.gz"
                manifest = Manifest(
                    index_version=index_version,
                    doc_id=doc_id,
                    doc_version=doc_version,
                    strategy=strategy,
                    embed_model=services.embedder.model,
                    chunk_count=len(searched),
                    parent_count=len(parents),
                    chromadb_version=chromadb.__version__,
                    sha256=pack(index_dir, archive),
                    run_id=run_id,
                    created_at=datetime.now(UTC).isoformat(),
                )
                store.put_file(snapshot_key(index_version), archive)
                store.put_bytes(manifest_key(index_version), manifest.model_dump_json().encode())
            metrics.record("snapshot_bytes", archive.stat().st_size, stage="index", unit="bytes")
            status = "awaiting_review"
        finally:
            summary = {
                "pages_total": metrics.total("pages_total", "pages"),
                "layout_items": metrics.total("layout_items", "ocr"),
                "pictures": metrics.total("pictures", "ocr"),
                "chapters": metrics.total("chapters", "structure"),
                "blocks": metrics.total("blocks", "structure"),
                "figures": metrics.total("figures", "figures"),
                "chunks": metrics.total("chunks", "chunk"),
                "index_version": index_version,
            }
            with connect(db_path, INGESTION_DDL) as conn:
                conn.execute(
                    "UPDATE runs SET status = ?, finished_at = ?, summary = ? WHERE run_id = ?",
                    (status, datetime.now(UTC).isoformat(), json.dumps(summary), run_id),
                )
                metrics.persist(conn)
            metrics.print_summary()
        if not review:
            approve(run_id, settings)
        return run_id


def _stored_pages(store: ObjectStore, prefix: str, count: int) -> list[ParsedPage] | None:
    keys = [f"{prefix}/pages/{n:03d}.json" for n in range(1, count + 1)]
    if not all(store.exists(k) for k in keys):
        return None
    return [ParsedPage.model_validate_json(store.get_bytes(k)) for k in keys]
