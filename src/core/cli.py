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
) -> None:
    """OCR the PDF and store parsed pages (needs the `ingest` extra)."""
    from ingestion.flow import ingest_flow  # imported lazily: the API image has no Docling

    run_id = ingest_flow(source, force_ocr=force_ocr)
    console.print(f"Run [bold]{run_id}[/bold] finished.")
