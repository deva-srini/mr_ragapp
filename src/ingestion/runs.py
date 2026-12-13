"""Ingestion run records (`ingestion.db`)."""

from core.metrics import METRICS_DDL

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


class ReviewError(Exception):
    """A review rule was broken (wrong run state, or skipping review in prod)."""
