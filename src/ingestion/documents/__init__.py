"""Document registry (spec §5.0): each profile in `config/documents/` is a document with its own
workflow. Documents listed in `PIPELINES` use their own pipeline subclass; the rest use the
generic `IngestionPipeline`."""

from pathlib import Path

from core.config import Settings
from ingestion.documents.principles_of_public_health import PrinciplesOfPublicHealthPipeline
from ingestion.pipeline import IngestionPipeline, IngestionServices
from ingestion.profile import PROFILES_DIR, DocumentProfile, load_profile

PIPELINES: dict[str, type[IngestionPipeline]] = {
    "principles_of_public_health": PrinciplesOfPublicHealthPipeline,
}


def pipeline_class(doc_id: str) -> type[IngestionPipeline]:
    return PIPELINES.get(doc_id, IngestionPipeline)


def pipeline_for(
    doc_id: str,
    settings: Settings | None = None,
    services: IngestionServices | None = None,
    profile: DocumentProfile | None = None,
    profiles_dir: Path = PROFILES_DIR,
) -> IngestionPipeline:
    """The pipeline for `doc_id`. Pass `profile` to run a document's pipeline with an edited
    profile (tests use this to point the book's pipeline at a small sample PDF)."""
    profile = profile or load_profile(doc_id, profiles_dir)
    return pipeline_class(doc_id)(profile, settings, services)
