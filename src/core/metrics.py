"""Run metrics: one `record()` call per metric, a `timer()` per stage, a rich summary at the end."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rich.console import Console
from rich.table import Table

METRICS_DDL = """
CREATE TABLE IF NOT EXISTS stage_metrics (
    run_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    name TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Metric:
    stage: str
    name: str
    value: float
    unit: str
    ts: str


@dataclass
class MetricsCollector:
    run_id: str
    rows: list[Metric] = field(default_factory=list)

    def record(self, name: str, value: float, stage: str, unit: str = "") -> None:
        self.rows.append(Metric(stage, name, value, unit, datetime.now(UTC).isoformat()))

    @contextmanager
    def timer(self, stage: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        except BaseException:
            self.record("errors", 1, stage)
            raise
        finally:
            self.record("duration_s", round(time.perf_counter() - start, 3), stage, "s")

    def total(self, name: str, stage: str) -> float:
        return sum(m.value for m in self.rows if m.name == name and m.stage == stage)

    def persist(self, conn: sqlite3.Connection) -> None:
        conn.executemany(
            "INSERT INTO stage_metrics (run_id, stage, name, value, unit, ts)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(self.run_id, m.stage, m.name, m.value, m.unit, m.ts) for m in self.rows],
        )

    def print_summary(self, console: Console | None = None) -> None:
        console = console or Console()
        timings = Table(title=f"Run {self.run_id} — stage timings")
        timings.add_column("Stage")
        timings.add_column("Seconds", justify="right")
        stages = dict.fromkeys(m.stage for m in self.rows if m.name == "duration_s")
        for stage in stages:
            timings.add_row(stage, f"{self.total('duration_s', stage):.1f}")
        console.print(timings)

        totals = Table(title="Metrics")
        for column in ("Stage", "Metric", "Value", "Unit"):
            totals.add_column(column, justify="right" if column == "Value" else "left")
        seen: dict[tuple[str, str], str] = {}
        for m in self.rows:
            if m.name != "duration_s":
                seen.setdefault((m.stage, m.name), m.unit)
        for (stage, name), unit in seen.items():
            totals.add_row(stage, name, f"{self.total(name, stage):g}", unit)
        console.print(totals)
