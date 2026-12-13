"""Human review of knowledge updates (spec §5.9): a run that builds a new index stops in
`awaiting_review`; `approve` makes its snapshot the live index, `reject` discards it."""

import json
import shutil
from datetime import UTC, datetime

from core.config import Settings
from core.storage.object_store import make_object_store
from core.storage.snapshot import ACTIVE_POINTER, manifest_key, snapshot_key
from core.storage.sqlite import connect
from ingestion.runs import INGESTION_DDL, ReviewError

__all__ = ["ReviewError", "approve", "reject"]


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


def approve(run_id: str, settings: Settings) -> str:
    status, summary = _run(settings, run_id)
    if status != "awaiting_review":
        raise ReviewError(f"run {run_id} is {status}, not awaiting_review")
    version = summary["index_version"]
    store = make_object_store(settings)
    store.put_bytes(ACTIVE_POINTER, store.get_bytes(manifest_key(version)))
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
