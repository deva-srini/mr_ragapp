"""`ragapp` command line. Module command groups are attached here as they are built."""

from pathlib import Path

import typer
from rich.console import Console

from core.config import load_settings

app = typer.Typer(help="Public Health Knowledge Assistant", no_args_is_help=True)
ingest_app = typer.Typer(help="Ingest the source PDF into a reviewed, versioned index.")
eval_app = typer.Typer(help="Evaluate the answer engine against the golden dataset.")
config_app = typer.Typer(help="Inspect the resolved configuration.")

app.add_typer(ingest_app, name="ingest")
app.add_typer(eval_app, name="eval")
app.add_typer(config_app, name="config")

console = Console()


@app.command()
def serve(
    host: str | None = typer.Option(None, help="Default: 0.0.0.0 in prod, 127.0.0.1 otherwise."),
    port: int = typer.Option(8000),
    reload: bool = typer.Option(False, help="Restart on code changes (development)."),
) -> None:
    """Run the API and chat UI."""
    import uvicorn

    if host is None:
        host = "0.0.0.0" if load_settings().env == "prod" else "127.0.0.1"
    uvicorn.run("answer_engine.api:create_app", factory=True, host=host, port=port, reload=reload)


@config_app.command("show")
def config_show() -> None:
    """Print the resolved settings; secrets are masked."""
    console.print_json(load_settings().model_dump_json())


@ingest_app.command("run")
def ingest_run(
    source: Path = typer.Option(..., exists=True, dir_okay=False, help="Path to the source PDF."),
    force_ocr: bool = typer.Option(False, help="Re-run OCR even if pages for this PDF exist."),
    review: bool = typer.Option(True, help="Stop for review. --no-review is refused in prod."),
) -> None:
    """Build a new index version from the PDF; it waits for review (needs the `ingest` extra)."""
    from ingestion.flow import ingest_flow  # imported lazily: the API image has no Docling

    run_id = ingest_flow(source, force_ocr=force_ocr, review=review)
    if review:
        console.print(
            f"Run [bold]{run_id}[/bold] is waiting for review. "
            f"Check it, then: ragapp ingest approve {run_id}  (or reject)"
        )
    else:
        console.print(f"Run [bold]{run_id}[/bold] finished and was activated.")


@ingest_app.command("runs")
def ingest_runs(limit: int = typer.Option(10, help="How many recent runs to show.")) -> None:
    """List recent ingestion runs."""
    import json

    from rich.table import Table

    from core.storage.sqlite import connect
    from ingestion.runs import INGESTION_DDL

    settings = load_settings()
    with connect(settings.data_dir / "ingestion.db", INGESTION_DDL) as conn:
        rows = conn.execute(
            "SELECT run_id, status, started_at, summary FROM runs ORDER BY started_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    table = Table("Run", "Status", "Started", "Index version", "Chunks")
    for row in rows:
        summary = json.loads(row["summary"] or "{}")
        table.add_row(
            row["run_id"],
            row["status"],
            row["started_at"][:19],
            summary.get("index_version", ""),
            f"{summary.get('chunks', '')}",
        )
    console.print(table)


@ingest_app.command("approve")
def ingest_approve(run_id: str) -> None:
    """Make a reviewed run's index the live index."""
    from ingestion.review import approve

    version = approve(run_id, load_settings())
    console.print(f"Activated index [bold]{version}[/bold].")


@ingest_app.command("reject")
def ingest_reject(
    run_id: str, reason: str = typer.Option(..., help="Why it was rejected.")
) -> None:
    """Discard a run's staged index."""
    from ingestion.review import reject

    reject(run_id, load_settings(), reason)
    console.print(f"Run [bold]{run_id}[/bold] rejected.")
