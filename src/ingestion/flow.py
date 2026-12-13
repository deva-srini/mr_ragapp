"""One Prefect flow per document (spec §5.0, D-5): `ingest-<doc_id>`, built from the registry.
Tasks are plain methods of the pipeline, so flows run from the CLI with no Prefect server."""

from pathlib import Path

from prefect import Flow, flow

from ingestion.documents import pipeline_for


def ingest_flow_for(doc_id: str) -> Flow[..., str]:
    @flow(name=f"ingest-{doc_id}")
    def ingest(source: Path | None = None, force_ocr: bool = False, review: bool = True) -> str:
        return pipeline_for(doc_id).run(source, force_ocr=force_ocr, review=review)

    return ingest
