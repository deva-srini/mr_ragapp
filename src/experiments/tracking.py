"""Experiment tracking in SQLite (spec §9.1): one row per arm run, aggregate metrics, and
per-turn scores for paired comparisons. Each run is also appended to `runs.jsonl`."""

import hashlib
import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from core.storage.sqlite import connect

EXPERIMENTS_DIR = Path("experiments")

DDL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, experiment TEXT NOT NULL, arm TEXT NOT NULL,
    config_json TEXT NOT NULL, config_hash TEXT NOT NULL, golden_version TEXT,
    index_version TEXT, git_sha TEXT, started_at TEXT NOT NULL, duration_s REAL,
    cost_usd REAL, notes TEXT
);
CREATE TABLE IF NOT EXISTS metrics (run_id TEXT NOT NULL, metric TEXT NOT NULL, value REAL);
CREATE TABLE IF NOT EXISTS items (
    run_id TEXT NOT NULL, turn_id TEXT NOT NULL, metric TEXT NOT NULL, value REAL,
    retrieved_ids TEXT
);
"""


@dataclass(frozen=True)
class ItemScore:
    turn_id: str
    metric: str
    value: float
    retrieved_ids: Sequence[str] = ()


def git_sha() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
    )
    return result.stdout.strip()


def record_run(
    experiment: str,
    arm: str,
    config: Mapping[str, object],
    metrics: Mapping[str, float],
    items: Sequence[ItemScore],
    golden_version: str,
    index_version: str = "",
    duration_s: float = 0.0,
    cost_usd: float = 0.0,
    notes: str = "",
    directory: Path = EXPERIMENTS_DIR,
) -> str:
    config_json = json.dumps(config, sort_keys=True)
    config_hash = hashlib.sha256(config_json.encode()).hexdigest()[:12]
    started = datetime.now(UTC)
    run_id = f"{experiment}-{started:%Y%m%d%H%M%S%f}-{config_hash[:6]}"
    directory.mkdir(parents=True, exist_ok=True)
    sha = git_sha()
    with connect(directory / "experiments.db", DDL) as conn:
        conn.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                experiment,
                arm,
                config_json,
                config_hash,
                golden_version,
                index_version,
                sha,
                started.isoformat(),
                duration_s,
                cost_usd,
                notes,
            ),
        )
        conn.executemany(
            "INSERT INTO metrics VALUES (?,?,?)", [(run_id, k, v) for k, v in metrics.items()]
        )
        conn.executemany(
            "INSERT INTO items VALUES (?,?,?,?,?)",
            [
                (run_id, i.turn_id, i.metric, i.value, json.dumps(list(i.retrieved_ids)))
                for i in items
            ],
        )
    with (directory / "runs.jsonl").open("a") as log:
        log.write(
            json.dumps(
                {
                    "run_id": run_id,
                    "experiment": experiment,
                    "arm": arm,
                    "config": config,
                    "metrics": metrics,
                    "git_sha": sha,
                }
            )
            + "\n"
        )
    return run_id
