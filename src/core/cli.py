"""`ragapp` command line. Module command groups are attached here as they are built."""

from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console

from core.config import load_settings

if TYPE_CHECKING:
    from answer_engine.pipeline import AnswerPipeline, AnswerResponse

app = typer.Typer(help="Public Health Knowledge Assistant", no_args_is_help=True)
ingest_app = typer.Typer(
    help="Ingest documents into reviewed, versioned indexes (one per document)."
)
eval_app = typer.Typer(help="Evaluate the answer engine against the golden dataset.")
config_app = typer.Typer(help="Inspect the resolved configuration.")

app.add_typer(ingest_app, name="ingest")
app.add_typer(eval_app, name="eval")
exp_app = typer.Typer(help="Retrieval experiments (spec §9).")
app.add_typer(config_app, name="config")
app.add_typer(exp_app, name="exp")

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


@app.command()
def search(
    query: str,
    k: int | None = typer.Option(None, help="How many chunks to show. Default: retrieval.final_k."),
    index_version: str | None = typer.Option(
        None, help="Search this published version (e.g. a staged one) instead of the live indexes."
    ),
) -> None:
    """Show the chunks retrieval finds for a question, after reranking (debugging aid)."""
    from rich.table import Table

    from answer_engine.index_loader import FixedIndexes, IndexLoader
    from answer_engine.retrieve import IndexSource, retriever_from_settings

    settings = load_settings()
    if k:
        settings.retrieval.final_k = k
    loader = IndexLoader(settings)
    if index_version:
        source: IndexSource = FixedIndexes((loader.open_version(index_version),))
    else:
        loader.refresh()
        source = loader
    if not source.current():
        console.print("No live index. Approve an ingestion run first (ragapp ingest approve).")
        raise typer.Exit(1)
    results = retriever_from_settings(settings, source).retrieve(query)
    table = Table("#", "Score", "Chunk", "PDF pages", "Section", "Start of text")
    for rank, chunk in enumerate(results, start=1):
        found = chunk.chunk
        table.add_row(
            str(rank),
            f"{chunk.score:.2f}",
            found.chunk_id,
            f"{found.pdf_page_start}-{found.pdf_page_end}",
            found.heading_path,
            found.body.replace("\n", " ")[:70],
        )
    console.print(table)


def acceptance_questions(golden_file: Path | None = None) -> list[str]:
    """The first turn of every golden conversation tagged `acceptance` (AQ1-AQ3)."""
    import yaml

    from evaluation.golden import GOLDEN_PATH

    golden = yaml.safe_load((golden_file or GOLDEN_PATH).read_text())
    return [
        c["turns"][0]["user"]
        for c in golden["conversations"]
        if "acceptance" in c.get("categories", [])
    ]


def _open_pipeline(index_version: str | None = None) -> "AnswerPipeline":
    """The answer pipeline over the live indexes, or over one published version."""
    from answer_engine.index_loader import FixedIndexes, IndexLoader
    from answer_engine.pipeline import pipeline_from_settings
    from answer_engine.retrieve import IndexSource

    settings = load_settings()
    loader = IndexLoader(settings)
    if index_version:
        source: IndexSource = FixedIndexes((loader.open_version(index_version),))
    else:
        loader.refresh()
        source = loader
    if not source.current():
        console.print("No live index. Approve an ingestion run first (ragapp ingest approve).")
        raise typer.Exit(1)
    return pipeline_from_settings(settings, source)


def _print_evidence(response: "AnswerResponse", seconds: float) -> None:
    """Verified quotes, uncertainty and confidence of one answer."""
    from rich.table import Table

    if response.supporting_chunks:
        table = Table("Chunk", "PDF page", "Printed", "Relevance", "Verified quote")
        for chunk in response.supporting_chunks:
            table.add_row(
                chunk.chunk_id,
                str(chunk.page),
                chunk.printed_page or "",
                f"{chunk.relevance:.2f}",
                chunk.quote,
            )
        console.print(table)
    if response.uncertainty:
        console.print(f"[italic]Uncertainty:[/italic] {response.uncertainty}")
    confidence = response.confidence
    console.print(
        f"Confidence: {confidence.label} ({confidence.score:.2f}) · "
        f"answerable: {response.answerable} · {seconds:.1f} s · trace {response.trace_id}"
    )


@app.command()
def ask(
    question: str | None = typer.Argument(None, help="A question about the book."),
    acceptance: bool = typer.Option(
        False, "--acceptance", help="Ask the acceptance questions (AQ1-AQ3) from the golden set."
    ),
    index_version: str | None = typer.Option(
        None, help="Answer from this published version (e.g. a staged one) instead of the live."
    ),
) -> None:
    """Answer single questions with verified quotes from the book (no follow-ups: see `chat`)."""
    import time

    from rich.panel import Panel

    from answer_engine.pipeline import answer_question

    questions = acceptance_questions() if acceptance else [question] if question else []
    if not questions:
        console.print('Give a question, e.g. ragapp ask "Why is fresh air important?"')
        raise typer.Exit(1)
    from core import tracing

    pipeline = _open_pipeline(index_version)
    for text in questions:
        started = time.perf_counter()
        with tracing.attributes(metadata={"entrypoint": "cli-ask"}):
            response = answer_question(text, pipeline=pipeline)
        seconds = time.perf_counter() - started
        console.rule(f"[bold]{text}")
        console.print(Panel(response.answer, title="Answer", title_align="left"))
        _print_evidence(response, seconds)


CHAT_HELP = (
    "Ask about {subject}. Follow-up questions use the conversation so far. Type "
    "[bold]/new[/bold] to start over, [bold]/exit[/bold] (or Ctrl-D) to quit."
)
_STAGES = {
    "checking": "checking your question",
    "searching": "searching the book",
    "writing": "writing the answer",
}


class _ConsoleSink:
    """Streams an answer to the terminal: stage messages, then the text as it is written."""

    def __init__(self) -> None:
        self.streamed = ""

    def status(self, stage: str) -> None:
        console.print(f"[dim]… {_STAGES.get(stage, stage)}[/dim]")

    def text(self, piece: str) -> None:
        if not self.streamed:
            console.print("[bold]Assistant:[/bold] ", end="")
        self.streamed += piece
        console.print(piece, end="", soft_wrap=True, markup=False, highlight=False)

    def reset(self) -> None:
        console.print("\n[dim]… the quotes didn't check out; writing the answer again[/dim]")
        self.streamed = ""


@app.command()
def chat(
    index_version: str | None = typer.Option(
        None, help="Chat with this published version (e.g. a staged one) instead of the live."
    ),
) -> None:
    """Interactive chat in the terminal; follow-up questions keep the conversation."""
    import time
    import uuid

    from answer_engine.rewrite import ChatTurn
    from core import tracing

    pipeline = _open_pipeline(index_version)
    history: list[ChatTurn] = []
    session_id = f"cli-{uuid.uuid4().hex[:16]}"  # groups this conversation's traces
    guards = getattr(pipeline, "guards", None)
    subject = guards.library.subject if guards else "the documents in this library"
    console.print(CHAT_HELP.format(subject=subject), markup=True, highlight=False)
    while True:
        try:
            text = console.input("\n[bold]You:[/bold] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not text:
            continue
        if text.lower() in ("/exit", "/quit", "exit", "quit"):
            break
        if text.lower() == "/new":
            history.clear()
            session_id = f"cli-{uuid.uuid4().hex[:16]}"
            console.print("[dim]New conversation.[/dim]")
            continue
        sink = _ConsoleSink()
        started = time.perf_counter()
        with tracing.attributes(metadata={"entrypoint": "cli-chat"}):
            response = pipeline.answer(text, history, sink=sink, session_id=session_id)
        seconds = time.perf_counter() - started
        if sink.streamed != response.answer:  # not streamed, or changed after checking
            prefix = "\n" if sink.streamed else ""
            console.print(f"{prefix}[bold]Assistant:[/bold] ", end="")
            console.print(response.answer, markup=False, highlight=False)
        else:
            console.print()
        _print_evidence(response, seconds)
        history += [
            ChatTurn(role="user", content=text),
            ChatTurn(role="assistant", content=response.answer),
        ]
    tracing.flush()


@eval_app.command("golden")
def eval_golden(
    suite: str = typer.Option("smoke", help="smoke (C01, C02, C03, C13, C15) or full."),
    judge: bool = typer.Option(
        True, "--judge/--no-judge", help="Grade answers with the Opus judge (paid)."
    ),
    workers: int = typer.Option(3, help="Conversations run in parallel."),
    report_dir: Path = typer.Option(Path("reports/eval"), help="Where the Markdown report goes."),
    experiments_dir: Path = typer.Option(
        Path("experiments"), help="Folder of experiments.db, where the run is also recorded."
    ),
) -> None:
    """Replay golden conversations through the answer pipeline and apply the gate.

    Thresholds come from eval/thresholds.yaml. Exit codes: 0 pass, 1 gate failed, 2 bad
    arguments, 3 model API unavailable."""
    from evaluation.flow import CHECKED_GOLDEN_STATUSES, run_golden, summary_table

    def progress(turns: list) -> None:
        if turns:
            console.print(f"  {turns[0].turn_id.split('.')[0]}: {len(turns)} turns done")

    try:
        run, report = run_golden(
            load_settings(),
            suite,
            judge,
            workers=workers,
            report_dir=report_dir,
            experiments_dir=experiments_dir,
            on_turns=progress,
        )
    except Exception as error:
        if message := _api_unavailable(error):
            console.print(message, markup=False, highlight=False, soft_wrap=True)
            raise typer.Exit(3) from None
        if isinstance(error, (ValueError, RuntimeError)):
            console.print(f"[red]{error}[/red]")
            raise typer.Exit(2) from error
        raise
    console.print(summary_table(run))
    for failure in run.gate.failures:
        console.print(f"[red]- {failure}[/red]")
    if run.golden_status not in CHECKED_GOLDEN_STATUSES:
        console.print(
            f"[yellow]Golden set status is '{run.golden_status}': results are provisional "
            "until the human developer has checked the turns.[/yellow]"
        )
    console.print(f"Report: {report} · {run.duration_s:.0f} s · estimated cost ${run.cost_usd:.2f}")
    raise typer.Exit(0 if run.gate.passed else 1)


def _api_unavailable(error: BaseException) -> str | None:
    """One line for a model API that refused the request or couldn't be reached (credit, key,
    network), so it isn't mistaken for an answer-quality failure. None for anything else."""
    import anthropic
    from cohere.core.api_error import ApiError as CohereError

    seen: BaseException | None = error
    while seen is not None:
        if isinstance(seen, anthropic.APIStatusError):
            body = seen.body if isinstance(seen.body, dict) else {}
            detail = (body.get("error") or {}).get("message") or str(seen)
            return (
                f"API unavailable: Anthropic returned {seen.status_code}: {detail} "
                "Check the account's credit balance and API key."
            )
        if isinstance(seen, anthropic.APIConnectionError):
            return "API unavailable: can't reach Anthropic. Check the network and try again."
        if isinstance(seen, CohereError):
            return (
                f"API unavailable: Cohere returned {seen.status_code}. "
                "Check the account and API key."
            )
        seen = seen.__cause__ or seen.__context__
    return None


@config_app.command("show")
def config_show() -> None:
    """Print the resolved settings; secrets are masked."""
    console.print_json(load_settings().model_dump_json())


@ingest_app.command("run")
def ingest_run(
    doc_id: str = typer.Argument(..., help="Document id: a profile in config/documents/."),
    source: Path | None = typer.Option(
        None, exists=True, dir_okay=False, help="PDF to ingest. Default: the profile's source."
    ),
    force_ocr: bool = typer.Option(False, help="Re-run OCR even if pages for this PDF exist."),
    review: bool = typer.Option(True, help="Stop for review. --no-review is refused in prod."),
) -> None:
    """Build a new index version for one document; it waits for review (needs `ingest` extra)."""
    from ingestion.flow import ingest_flow_for  # imported lazily: the API image has no Docling

    run_id = ingest_flow_for(doc_id)(source, force_ocr=force_ocr, review=review)
    if review:
        cleaned = _latest_document_md(doc_id)
        console.print(
            f"Run [bold]{run_id}[/bold] is waiting for review. Check the run summary above"
            + (f" and the cleaned book in {cleaned}" if cleaned else "")
            + f", then: ragapp ingest approve {run_id}  (or: ragapp ingest reject {run_id}"
            ' --reason "...")',
            highlight=False,
        )
    else:
        console.print(f"Run [bold]{run_id}[/bold] finished and was activated.")


def _latest_document_md(doc_id: str) -> Path | None:
    """The newest cleaned book for review (local storage only; None on Tigris)."""
    settings = load_settings()
    if settings.storage_backend != "local":
        return None
    found = sorted(
        (settings.data_dir / "bucket" / "parsed" / doc_id).glob("*/document.md"),
        key=lambda p: p.stat().st_mtime,
    )
    return found[-1] if found else None


@ingest_app.command("docs")
def ingest_docs() -> None:
    """List the registered documents and their live index."""
    from rich.table import Table

    from core.storage.object_store import make_object_store
    from core.storage.snapshot import Manifest, active_pointer
    from ingestion.profile import load_profile, profile_ids

    store = make_object_store(load_settings())
    table = Table("Document", "Title", "Source", "Live index", "Chunks")
    for doc_id in profile_ids():
        profile = load_profile(doc_id)
        live, chunks = "—", ""
        if store.exists(active_pointer(doc_id)):
            manifest = Manifest.model_validate_json(store.get_bytes(active_pointer(doc_id)))
            live, chunks = manifest.index_version, str(manifest.chunk_count)
        table.add_row(doc_id, profile.title, str(profile.source), live, chunks)
    console.print(table)


@ingest_app.command("runs")
def ingest_runs(limit: int = typer.Option(10, help="How many recent runs to show.")) -> None:
    """List recent ingestion runs."""
    import json

    from rich.table import Table

    from core.storage.sqlite import connect
    from ingestion.runs import INGESTION_DDL

    settings = load_settings()
    with connect(settings.ingestion_db, INGESTION_DDL) as conn:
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
    """Make a reviewed run's index its document's live index."""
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


@ingest_app.command("activate")
def ingest_activate(
    doc_id: str,
    index_version: str = typer.Option(..., help="An existing index version of this document."),
) -> None:
    """Switch a document's live index to an earlier approved version (rollback)."""
    from ingestion.review import activate

    activate(doc_id, index_version, load_settings())
    console.print(f"[bold]{doc_id}[/bold] now uses index [bold]{index_version}[/bold].")


@exp_app.command("run")
def exp_run(
    experiment: str = typer.Argument(..., help="Experiment id; currently only E2."),
    doc_id: str = typer.Option("principles_of_public_health", help="Document to experiment on."),
) -> None:
    """Run every arm of an experiment and record it in experiments/experiments.db."""
    if experiment.upper() != "E2":
        raise typer.BadParameter("only E2 is implemented")
    from experiments import e2  # needs the `ingest` extra (chunkers)

    run_ids = e2.run(load_settings(), doc_id, log=console.print)
    console.print(f"Recorded {len(run_ids)} arm runs. Next: ragapp exp compare E2")


@exp_app.command("compare")
def exp_compare(
    experiment: str = typer.Argument("E2"),
    top: int = typer.Option(20, help="Rows to show."),
    json_out: Path | None = typer.Option(None, help="Also write the decision as JSON here."),
) -> None:
    """Apply the pre-registered decision rule and show the arms."""
    from rich.table import Table

    from experiments.compare import decide, to_json

    decision = decide(experiment.upper())
    table = Table(
        "Arm",
        "Quote R@8",
        "Page R@8",
        "MRR",
        "Pool R",
        "No-rerank R",
        "Tokens",
        "Δ vs leader [95% CI]",
        title=f"{experiment.upper()}: leader {decision.leader.arm}, winner {decision.winner.arm}",
    )
    for arm in decision.arms[:top]:
        m = arm.metrics
        if not arm.eligible:
            diff = "over token budget"
        elif arm.diff is None or arm is decision.leader:
            diff = "leader"
        else:
            diff = f"{arm.diff[0]:+.3f} [{arm.diff[1]:+.3f}, {arm.diff[2]:+.3f}]" + (
                " tie" if arm.tied else ""
            )
        name = f"[bold]{arm.arm}[/bold]" if arm is decision.winner else arm.arm
        table.add_row(
            name,
            f"{m['quote_recall']:.3f}",
            f"{m['page_recall']:.3f}",
            f"{m['mrr']:.3f}",
            f"{m['pool_quote_recall']:.3f}",
            f"{m['norerank_quote_recall']:.3f}",
            f"{m['tokens']:.0f}",
            diff,
        )
    console.print(table)
    if json_out:
        json_out.write_text(to_json(decision))
