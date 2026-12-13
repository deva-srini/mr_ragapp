"""Human review of knowledge updates (spec §5.9): a run that builds a new index stops in
`awaiting_review`; `approve` makes its snapshot the document's live index, `reject` discards it.
Each document has its own pointer, so approving one document never touches another (D-21)."""

import json
import shutil
from datetime import UTC, datetime

from core.config import Settings
from core.storage.object_store import make_object_store
from core.storage.snapshot import Manifest, active_pointer, manifest_key, snapshot_key
from core.storage.sqlite import connect
from ingestion.runs import INGESTION_DDL, ReviewError

__all__ = ["ReviewError", "activate", "approve", "reject"]


def _run(settings: Settings, run_id: str) -> tuple[str, dict]:
    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        row = conn.execute(
            "SELECT status, summary FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    if row is None:
        raise ReviewError(f"unknown run {run_id}")
    return row["status"], json.loads(row["summary"] or "{}")


def _set_status(settings: Settings, run_id: str, status: str, summary: dict) -> None:
    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        conn.execute(
            "UPDATE runs SET status = ?, summary = ? WHERE run_id = ?",
            (status, json.dumps(summary), run_id),
        )


def _point(doc_id: str, index_version: str, settings: Settings) -> Manifest:
    store = make_object_store(settings)
    manifest = Manifest.model_validate_json(store.get_bytes(manifest_key(index_version)))
    if manifest.doc_id != doc_id:
        raise ReviewError(f"index {index_version} belongs to {manifest.doc_id}, not {doc_id}")
    if not store.exists(snapshot_key(index_version)):
        raise ReviewError(f"snapshot for {index_version} is missing")
    store.put_bytes(active_pointer(doc_id), manifest.model_dump_json().encode())
    return manifest


def activate(doc_id: str, index_version: str, settings: Settings) -> Manifest:
    """Switch `doc_id`'s live index back to a version that was approved before (rollback).
    An index that was never approved can only go live through `approve`."""
    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        approved = conn.execute(
            "SELECT 1 FROM runs WHERE doc_id = ? AND status = 'approved'"
            " AND json_extract(summary, '$.index_version') = ?",
            (doc_id, index_version),
        ).fetchone()
    if approved is None:
        raise ReviewError(f"{index_version} was never approved for {doc_id}")
    return _point(doc_id, index_version, settings)


def approve(run_id: str, settings: Settings) -> str:
    status, summary = _run(settings, run_id)
    if status != "awaiting_review":
        raise ReviewError(f"run {run_id} is {status}, not awaiting_review")
    version = summary["index_version"]
    store = make_object_store(settings)
    manifest = Manifest.model_validate_json(store.get_bytes(manifest_key(version)))
    _point(manifest.doc_id, version, settings)
    summary["reviewed_at"] = datetime.now(UTC).isoformat()
    _set_status(settings, run_id, "approved", summary)
    return version


def reject(run_id: str, settings: Settings, reason: str) -> None:
    status, summary = _run(settings, run_id)
    if status != "awaiting_review":
        raise ReviewError(f"run {run_id} is {status}, not awaiting_review")
    version = summary["index_version"]
    store = make_object_store(settings)
    store.delete(snapshot_key(version))
    store.delete(manifest_key(version))
    shutil.rmtree(settings.data_dir / "chroma" / version, ignore_errors=True)
    summary.update({"reviewed_at": datetime.now(UTC).isoformat(), "reject_reason": reason})
    _set_status(settings, run_id, "rejected", summary)
