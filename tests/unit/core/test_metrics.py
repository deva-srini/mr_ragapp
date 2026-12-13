import io
from pathlib import Path

from rich.console import Console

from core.metrics import METRICS_DDL, MetricsCollector
from core.storage.sqlite import connect


def test_record_and_timer_collect_rows() -> None:
    metrics = MetricsCollector(run_id="r1")

    metrics.record("pages_ocr", 3, stage="ocr")
    metrics.record("pages_ocr", 2, stage="ocr")
    with metrics.timer("embed"):
        pass

    assert metrics.total("pages_ocr", stage="ocr") == 5
    durations = [m for m in metrics.rows if m.name == "duration_s"]
    assert [m.stage for m in durations] == ["embed"]
    assert durations[0].value >= 0


def test_timer_records_duration_even_when_stage_fails() -> None:
    metrics = MetricsCollector(run_id="r1")

    try:
        with metrics.timer("ocr"):
            raise RuntimeError("boom")
    except RuntimeError:
        pass

    assert metrics.total("duration_s", stage="ocr") >= 0
    assert metrics.total("errors", stage="ocr") == 1


def test_persist_writes_rows_to_sqlite(tmp_path: Path) -> None:
    metrics = MetricsCollector(run_id="r1")
    metrics.record("chunks_created", 42, stage="chunk", unit="chunks")

    with connect(tmp_path / "ingestion.db", METRICS_DDL) as conn:
        metrics.persist(conn)
        row = conn.execute("SELECT * FROM stage_metrics").fetchone()

    assert (row["run_id"], row["stage"], row["name"], row["value"], row["unit"]) == (
        "r1",
        "chunk",
        "chunks_created",
        42,
        "chunks",
    )


def test_summary_prints_stage_timings_and_metrics() -> None:
    metrics = MetricsCollector(run_id="r1")
    metrics.record("pages_total", 123, stage="pages")
    with metrics.timer("ocr"):
        pass
    buffer = io.StringIO()

    metrics.print_summary(Console(file=buffer, width=120))

    output = buffer.getvalue()
    assert "r1" in output
    assert "ocr" in output
    assert "pages_total" in output
    assert "123" in output
