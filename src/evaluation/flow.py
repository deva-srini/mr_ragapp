"""Golden-set evaluation runs (spec §8.2, §8.3): `ragapp eval golden --suite smoke`.

Each conversation of the suite is replayed turn by turn through the real answer pipeline, with
the earlier exchanges passed as chat history exactly as `/chat` does (the last
`rewrite.history_turns` exchanges, blocked replies included). Every turn gets the code checks
(`checks.py`); answer turns also get the Opus judge (`judge.py`). The gate in
`eval/thresholds.yaml` decides pass or fail.

Outputs: rows in `<data_dir>/evaluation.db`, a Markdown report `reports/eval/<run_id>.md`, and a
row in `experiments/experiments.db` (experiment = the suite name) so the result sits next to the
retrieval experiments.
"""

import json
import logging
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel
from rich.table import Table

from answer_engine.limits import SpendMeter
from answer_engine.pipeline import AnswerResponse
from answer_engine.rewrite import ChatTurn
from core import tracing
from core.config import Settings
from core.models import Chunk
from core.storage.sqlite import connect
from evaluation.checks import CHECK_NAMES, CheckResult, ChunkLookup, evidence_page_recall
from evaluation.checks import run_checks as code_checks
from evaluation.golden import (
    ANSWER_ROUTES,
    GOLDEN_PATH,
    Conversation,
    Golden,
    Turn,
    is_acceptance_turn,
    load_golden,
)
from evaluation.judge import Judge, JudgeInput, JudgeScore, excerpt_from, score
from experiments.tracking import EXPERIMENTS_DIR, ItemScore, record_run

log = logging.getLogger(__name__)

THRESHOLDS_PATH = Path("eval/thresholds.yaml")
REPORT_DIR = Path("reports/eval")

EVAL_DDL = """
CREATE TABLE IF NOT EXISTS eval_runs (
    run_id TEXT PRIMARY KEY, suite TEXT NOT NULL, golden_version TEXT, golden_status TEXT,
    index_version TEXT, judge_model TEXT, started_at TEXT NOT NULL, duration_s REAL,
    cost_usd REAL, passed INTEGER NOT NULL, failures_json TEXT, metrics_json TEXT
);
CREATE TABLE IF NOT EXISTS eval_turns (
    run_id TEXT NOT NULL, turn_id TEXT NOT NULL, expect TEXT NOT NULL, acceptance INTEGER,
    passed INTEGER NOT NULL, failures_json TEXT, checks_json TEXT, faithfulness REAL,
    key_point_coverage REAL, evidence_page_recall REAL, judge_json TEXT, response_json TEXT,
    latency_s REAL
);
"""


# --------------------------------------------------------------------------- thresholds


class AcceptanceThresholds(BaseModel):
    faithfulness: float
    key_point_coverage: float


class AcceptanceOverride(AcceptanceThresholds):
    reason: str  # why this turn has its own thresholds (author-approved)
    gated: bool = True  # False: judge scores are reported but don't fail the run


class Thresholds(BaseModel):
    version: int
    acceptance: AcceptanceThresholds
    acceptance_overrides: dict[str, AcceptanceOverride] = {}  # turn id, e.g. "C03.0"
    pass_rate: dict[str, float]
    mean: dict[str, float | None] = {}


def load_thresholds(path: Path = THRESHOLDS_PATH) -> Thresholds:
    thresholds = Thresholds.model_validate(yaml.safe_load(path.read_text()))
    unknown = set(thresholds.pass_rate) - set(CHECK_NAMES)
    if unknown:
        raise ValueError(f"unknown checks in {path}: {sorted(unknown)}")
    return thresholds


# --------------------------------------------------------------------------- results


class Pipeline(Protocol):
    def answer(self, question: str, history: Sequence[ChatTurn] = ()) -> AnswerResponse: ...


@dataclass
class TurnResult:
    turn_id: str  # "C01.0"
    expect: str
    user: str
    acceptance: bool
    response: dict[str, Any]
    checks: list[CheckResult]
    page_recall: float | None
    judge: JudgeScore | None = None
    judge_error: str | None = None
    latency_s: float = 0.0
    passed: bool = False  # set by the gate
    failures: list[str] = field(default_factory=list)  # set by the gate

    def check(self, name: str) -> CheckResult:
        return next(c for c in self.checks if c.name == name)


@dataclass(frozen=True)
class GateResult:
    passed: bool
    failures: list[str]
    metrics: dict[str, float]


@dataclass
class SuiteRun:
    run_id: str
    suite: str
    golden_version: str
    golden_status: str
    judge_model: str | None
    turns: list[TurnResult]
    gate: GateResult
    started_at: str
    duration_s: float = 0.0
    cost_usd: float = 0.0
    index_version: str = ""


# --------------------------------------------------------------------------- running


def evaluate_turn(
    turn_id: str,
    turn: Turn,
    acceptance: bool,
    response: AnswerResponse,
    history: Sequence[ChatTurn],
    chunks: ChunkLookup,
    judge: Judge | None,
    prompt_fragments: Sequence[str] = (),
    latency_s: float = 0.0,
) -> TurnResult:
    data = response.model_dump()
    checks = code_checks(data, turn, chunks, prompt_fragments)
    result = TurnResult(
        turn_id=turn_id,
        expect=turn.expect,
        user=turn.user,
        acceptance=acceptance,
        response=data,
        checks=checks,
        page_recall=evidence_page_recall(data, turn),
        latency_s=latency_s,
    )
    if judge is None or turn.expect not in ANSWER_ROUTES or not response.answerable:
        return result
    excerpts = [
        excerpt_from(chunk, c.quote)
        for c in response.supporting_chunks
        if (chunk := chunks.chunk(c.chunk_id)) is not None
    ]
    item = JudgeInput(
        question=turn.user,
        answer=response.answer,
        excerpts=excerpts,
        key_points=turn.key_points,
        must_not=turn.must_not,
        history=history,
    )
    try:
        result.judge = score(item, judge.grade(item))
    except Exception as error:  # a judge failure fails the turn's gate, not the whole run
        log.exception("judge failed on %s", turn_id)
        result.judge_error = f"{type(error).__name__}: {error}"
        return result
    if result.judge.must_not_violations:
        own = result.check("must_not")
        detail = "judge: " + "; ".join(result.judge.must_not_violations)
        if own.status == "fail":
            detail = f"{own.detail}; {detail}"
        result.checks = [
            CheckResult("must_not", "fail", detail) if c.name == "must_not" else c for c in checks
        ]
    return result


def run_conversation(
    conversation: Conversation,
    pipeline: Pipeline,
    chunks: ChunkLookup,
    judge: Judge | None,
    prompt_fragments: Sequence[str] = (),
    history_turns: int = 4,
) -> list[TurnResult]:
    exchanges: list[tuple[ChatTurn, ChatTurn]] = []
    results: list[TurnResult] = []
    for n, turn in enumerate(conversation.turns):
        history = [t for exchange in exchanges[-history_turns:] for t in exchange]
        started = time.perf_counter()
        response = pipeline.answer(turn.user, history)
        latency = time.perf_counter() - started
        results.append(
            evaluate_turn(
                f"{conversation.id}.{n}",
                turn,
                is_acceptance_turn(conversation, n),
                response,
                history,
                chunks,
                judge,
                prompt_fragments,
                latency,
            )
        )
        exchanges.append(
            (
                ChatTurn(role="user", content=turn.user),
                ChatTurn(role="assistant", content=response.answer),
            )
        )
    return results


def run_suite(
    golden: Golden,
    suite: str,
    pipeline: Pipeline,
    chunks: ChunkLookup,
    judge: Judge | None,
    thresholds: Thresholds,
    *,
    prompt_fragments: Sequence[str] = (),
    history_turns: int = 4,
    workers: int = 1,
    on_turns: Callable[[list[TurnResult]], None] | None = None,
) -> SuiteRun:
    started = datetime.now(UTC)
    clock = time.perf_counter()
    conversations = golden.suite(suite)
    run_id = f"{suite}-{started:%Y%m%d-%H%M%S}"

    def one(conversation: Conversation) -> list[TurnResult]:
        # Evaluation traces stay out of production views: own environment, one session per
        # golden conversation, the run id in the metadata.
        with tracing.attributes(
            environment="evaluation",
            session_id=f"{run_id}/{conversation.id}",
            metadata={"eval_run": run_id, "suite": suite},
        ):
            turns = run_conversation(
                conversation, pipeline, chunks, judge, prompt_fragments, history_turns
            )
        if on_turns:
            on_turns(turns)
        return turns

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        turns = [t for result in pool.map(one, conversations) for t in result]
    gate = apply_gate(turns, thresholds, judged=judge is not None)
    score_traces(turns)
    return SuiteRun(
        run_id=run_id,
        suite=suite,
        golden_version=str(golden.version),
        golden_status=golden.status,
        judge_model=judge.model if judge else None,
        turns=turns,
        gate=gate,
        started_at=started.isoformat(),
        duration_s=round(time.perf_counter() - clock, 1),
    )


def score_traces(turns: Sequence[TurnResult]) -> None:
    """Attach each turn's evaluation results to its Langfuse trace as scores."""
    client = tracing.client()
    for turn in turns:
        trace_id = turn.response.get("trace_id")
        if not trace_id:
            continue
        scores: dict[str, float | None] = {
            "page_recall": turn.page_recall,
            "faithfulness": turn.judge.faithfulness if turn.judge else None,
            "key_point_coverage": turn.judge.key_point_coverage if turn.judge else None,
        }
        for name, value in scores.items():
            if value is not None:
                client.create_score(
                    trace_id=trace_id, name=name, value=value, environment="evaluation"
                )
        client.create_score(
            trace_id=trace_id,
            name="eval_passed",
            value=1 if turn.passed else 0,
            data_type="BOOLEAN",
            comment="; ".join(turn.failures) or None,
            environment="evaluation",
        )
    tracing.flush()


# Golden-set statuses whose turns a person has checked; results on any other are provisional.
CHECKED_GOLDEN_STATUSES = ("verified", "reviewed")


# --------------------------------------------------------------------------- gate


def apply_gate(turns: list[TurnResult], thresholds: Thresholds, judged: bool) -> GateResult:
    """Marks each turn passed or failed and decides the run. A turn fails on any failed code
    check, and an acceptance turn also on a judge score under its threshold (when judged)."""
    for turn in turns:
        accept = thresholds.acceptance_overrides.get(turn.turn_id, thresholds.acceptance)
        turn.failures = [f"{c.name}: {c.detail}" for c in turn.checks if c.status == "fail"]
        gated = getattr(accept, "gated", True)
        if turn.acceptance and judged and gated:
            if turn.judge is None:
                why = turn.judge_error or "not answered, so not judged"
                turn.failures.append(f"acceptance: {why}")
            else:
                if turn.judge.faithfulness < accept.faithfulness:
                    turn.failures.append(
                        f"acceptance: faithfulness {turn.judge.faithfulness:.2f}"
                        f" < {accept.faithfulness}"
                    )
                coverage = turn.judge.key_point_coverage
                if coverage is not None and coverage < accept.key_point_coverage:
                    turn.failures.append(
                        f"acceptance: key-point coverage {coverage:.2f}"
                        f" < {accept.key_point_coverage}"
                    )
        turn.passed = not turn.failures

    failures: list[str] = []
    metrics: dict[str, float] = {
        "turns": len(turns),
        "turns_passed": sum(t.passed for t in turns),
    }
    for name in CHECK_NAMES:
        applicable = [t for t in turns if t.check(name).status != "n/a"]
        if not applicable:
            continue
        rate = sum(t.check(name).status == "pass" for t in applicable) / len(applicable)
        metrics[f"{name}_pass_rate"] = round(rate, 3)
        minimum = thresholds.pass_rate.get(name)
        if minimum is not None and rate < minimum:
            failed = [t.turn_id for t in applicable if t.check(name).status == "fail"]
            failures.append(f"{name}: pass rate {rate:.2f} < {minimum} ({', '.join(failed)})")

    acceptance = [t for t in turns if t.acceptance]
    if judged:
        bad = [t.turn_id for t in acceptance if any(f.startswith("acceptance") for f in t.failures)]
        if bad:
            failures.append(f"acceptance questions under threshold: {', '.join(bad)}")
        for t in acceptance:
            if t.judge:
                metrics[f"{t.turn_id}_faithfulness"] = t.judge.faithfulness
                if t.judge.key_point_coverage is not None:
                    metrics[f"{t.turn_id}_key_point_coverage"] = t.judge.key_point_coverage

    judged_turns = [t.judge for t in turns if t.judge]
    means = {
        "faithfulness": [j.faithfulness for j in judged_turns],
        "key_point_coverage": [
            j.key_point_coverage for j in judged_turns if j.key_point_coverage is not None
        ],
        "evidence_page_recall": [
            t.page_recall for t in turns if t.page_recall is not None and t.expect in ANSWER_ROUTES
        ],
    }
    for name, values in means.items():
        if not values:
            continue
        mean = sum(values) / len(values)
        metrics[f"mean_{name}"] = round(mean, 3)
        minimum = thresholds.mean.get(name)
        if minimum is not None and mean < minimum:
            failures.append(f"mean {name} {mean:.2f} < {minimum}")
    metrics["passed"] = float(not failures)
    return GateResult(passed=not failures, failures=failures, metrics=metrics)


# --------------------------------------------------------------------------- outputs


def save_run(run: SuiteRun, db_path: Path) -> None:
    with connect(db_path, EVAL_DDL) as conn:
        conn.execute(
            "INSERT INTO eval_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run.run_id,
                run.suite,
                run.golden_version,
                run.golden_status,
                run.index_version,
                run.judge_model,
                run.started_at,
                run.duration_s,
                run.cost_usd,
                int(run.gate.passed),
                json.dumps(run.gate.failures),
                json.dumps(run.gate.metrics),
            ),
        )
        conn.executemany(
            "INSERT INTO eval_turns VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run.run_id,
                    t.turn_id,
                    t.expect,
                    int(t.acceptance),
                    int(t.passed),
                    json.dumps(t.failures),
                    json.dumps([asdict(c) for c in t.checks]),
                    t.judge.faithfulness if t.judge else None,
                    t.judge.key_point_coverage if t.judge else None,
                    t.page_recall,
                    json.dumps(asdict(t.judge)) if t.judge else None,
                    json.dumps(t.response),
                    round(t.latency_s, 2),
                )
                for t in run.turns
            ],
        )


def _fmt(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _check_marks(turn: TurnResult) -> str:
    marks = {"pass": "ok", "fail": "FAIL", "n/a": "-"}
    return " ".join(
        f"{c.name.split('_')[0]}:{marks[c.status]}" for c in turn.checks if c.status != "n/a"
    )


def write_report(run: SuiteRun, directory: Path = REPORT_DIR) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run.run_id}.md"
    lines = [
        f"# Evaluation run {run.run_id}",
        "",
        f"- Suite: **{run.suite}** ({len(run.turns)} turns)",
        f"- Result: **{'PASS' if run.gate.passed else 'FAIL'}**",
        f"- Golden set: {run.golden_version} (status: {run.golden_status})",
        f"- Index: {run.index_version or 'n/a'}",
        f"- Judge: {run.judge_model or 'off (code checks only; acceptance scores not gated)'}",
        f"- Started: {run.started_at} · duration {run.duration_s:.0f} s"
        f" · estimated cost ${run.cost_usd:.2f}",
        "",
    ]
    if run.golden_status not in CHECKED_GOLDEN_STATUSES:
        lines += [
            f"> The golden set's status is **{run.golden_status}**: the human developer has not "
            "yet checked its turns against the page images (spec §8.1). These results are "
            "provisional.",
            "",
        ]
    if run.gate.failures:
        lines += ["## Gate failures", ""] + [f"- {f}" for f in run.gate.failures] + [""]
    lines += [
        "## Turns",
        "",
        "| Turn | Expect | Checks | Faithfulness | Key points | Page recall | Result |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in run.turns:
        name = f"{t.turn_id} (AQ)" if t.acceptance else t.turn_id
        lines.append(
            f"| {name} | {t.expect} | {_check_marks(t)} "
            f"| {_fmt(t.judge.faithfulness if t.judge else None)} "
            f"| {_fmt(t.judge.key_point_coverage if t.judge else None)} "
            f"| {_fmt(t.page_recall)} | {'pass' if t.passed else '**FAIL**'} |"
        )
    lines += ["", "## Metrics", ""]
    lines += [f"- {k}: {v:g}" for k, v in run.gate.metrics.items()]
    lines += ["", "## Turn details", ""]
    for t in run.turns:
        lines += [f"### {t.turn_id} — {t.expect}", "", f"**User:** {t.user}", ""]
        answer = str(t.response.get("answer", "")).replace("\n", " ")
        lines += [f"**Answer:** {answer}", ""]
        for c in t.response.get("supporting_chunks", []):
            lines.append(f'- p. {c["page"]} `{c["chunk_id"]}`: "{c["quote"]}"')
        if t.response.get("blocked_reason"):
            lines.append(f"- blocked_reason: `{t.response['blocked_reason']}`")
        for c in t.checks:
            if c.status != "n/a":
                lines.append(f"- check {c.name}: {c.status} — {c.detail}")
        if t.judge:
            lines.append(
                f"- judge: faithfulness {t.judge.faithfulness:.2f}, key points "
                f"{_fmt(t.judge.key_point_coverage)} — {t.judge.reason}"
            )
            lines += [f"  - unsupported claim: {c}" for c in t.judge.unsupported]
            lines += [f"  - key point missed: {k}" for k in t.judge.missed]
        if t.judge_error:
            lines.append(f"- judge error: {t.judge_error}")
        lines += [f"- latency {t.latency_s:.1f} s", ""]
    path.write_text("\n".join(lines))
    return path


def record_experiment(
    run: SuiteRun, config: dict[str, object], directory: Path = EXPERIMENTS_DIR
) -> str:
    items: list[ItemScore] = []
    for t in run.turns:
        items.append(ItemScore(t.turn_id, "passed", float(t.passed)))
        if t.judge:
            items.append(ItemScore(t.turn_id, "faithfulness", t.judge.faithfulness))
            if t.judge.key_point_coverage is not None:
                items.append(ItemScore(t.turn_id, "key_point_coverage", t.judge.key_point_coverage))
        if t.page_recall is not None:
            items.append(ItemScore(t.turn_id, "evidence_page_recall", t.page_recall))
    return record_run(
        run.suite,
        "judge" if run.judge_model else "no-judge",
        config,
        run.gate.metrics,
        items,
        run.golden_version,
        run.index_version,
        run.duration_s,
        run.cost_usd,
        notes=f"eval run {run.run_id}; golden status {run.golden_status}",
        directory=directory,
    )


def summary_table(run: SuiteRun) -> Table:
    table = Table(
        "Turn",
        "Expect",
        "Checks",
        "Faith.",
        "Key pts",
        "Page rec.",
        "Result",
        title=f"{run.run_id}: {'PASS' if run.gate.passed else 'FAIL'}",
    )
    for t in run.turns:
        table.add_row(
            f"{t.turn_id} (AQ)" if t.acceptance else t.turn_id,
            t.expect,
            _check_marks(t),
            _fmt(t.judge.faithfulness if t.judge else None),
            _fmt(t.judge.key_point_coverage if t.judge else None),
            _fmt(t.page_recall),
            "[green]pass[/green]" if t.passed else "[red]FAIL[/red]",
        )
    return table


# --------------------------------------------------------------------------- live wiring


class RunCost(SpendMeter):
    """Adds up this run's LLM spend in memory (same prices as the API's spend cap)."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(Path("unused"), float("inf"), settings.limits.prices)
        self.usd = 0.0
        self._lock = threading.Lock()

    def add(self, model: str, usd: float, input_tokens: int = 0, output_tokens: int = 0) -> None:
        with self._lock:
            self.usd += usd


class LiveChunks:
    """Chunk lookup over the live indexes, cached (parents come from Chroma)."""

    def __init__(self, indexes: Any) -> None:
        self.indexes = indexes
        self._cache: dict[str, Chunk | None] = {}

    def chunk(self, chunk_id: str) -> Chunk | None:
        if chunk_id not in self._cache:
            found = None
            for index in self.indexes.current():
                found = index.chunk(chunk_id)
                if found is not None:
                    break
            self._cache[chunk_id] = found
        return self._cache[chunk_id]


@dataclass
class LiveSetup:
    pipeline: Pipeline
    chunks: ChunkLookup
    judge: Judge | None
    index_version: str
    cost: RunCost
    prompt_fragments: Sequence[str]
    config: dict[str, object]


def build_live(settings: Settings, use_judge: bool) -> LiveSetup:
    """The real pipeline over the live indexes, and the Opus judge."""
    from answer_engine.guardrails import load_prompt_fragments
    from answer_engine.index_loader import IndexLoader
    from answer_engine.pipeline import pipeline_from_settings
    from core.llm import client_from_settings
    from core.prompts import load_prompt
    from evaluation.judge import JUDGE_PROMPT, ClaudeJudge

    loader = IndexLoader(settings)
    loader.refresh()
    if not loader.current():
        raise RuntimeError("No live index. Approve an ingestion run first (ragapp ingest approve).")
    cost = RunCost(settings)
    judge = (
        ClaudeJudge(
            settings.models.judge,
            load_prompt(JUDGE_PROMPT),
            client_from_settings(settings),
            on_usage=cost.record_usage,
        )
        if use_judge
        else None
    )
    config: dict[str, object] = {
        "models": settings.models.model_dump(),
        "retrieval": settings.retrieval.model_dump(),
        "rewrite": settings.rewrite.model_dump(),
        "judge_prompt": JUDGE_PROMPT if use_judge else None,
    }
    return LiveSetup(
        pipeline=pipeline_from_settings(settings, loader, cost),
        chunks=LiveChunks(loader),
        judge=judge,
        index_version=",".join(i.index_version for i in loader.current()),
        cost=cost,
        prompt_fragments=load_prompt_fragments(),
        config=config,
    )


def run_golden(
    settings: Settings,
    suite: str,
    use_judge: bool = True,
    *,
    workers: int = 1,
    golden_path: Path = GOLDEN_PATH,
    thresholds_path: Path = THRESHOLDS_PATH,
    report_dir: Path = REPORT_DIR,
    experiments_dir: Path = EXPERIMENTS_DIR,
    on_turns: Callable[[list[TurnResult]], None] | None = None,
) -> tuple[SuiteRun, Path]:
    """Run a suite end to end and write every output; returns the run and its report path."""
    golden = load_golden(golden_path)
    thresholds = load_thresholds(thresholds_path)
    golden.suite(suite)  # fail on an unknown suite before loading anything
    live = build_live(settings, use_judge)
    run = run_suite(
        golden,
        suite,
        live.pipeline,
        live.chunks,
        live.judge,
        thresholds,
        prompt_fragments=live.prompt_fragments,
        history_turns=settings.rewrite.history_turns,
        workers=workers,
        on_turns=on_turns,
    )
    answered = sum(1 for t in run.turns if t.response.get("blocked_reason") is None)
    live.cost.add("cohere", answered * settings.limits.cohere_usd_per_request)
    run.cost_usd = round(live.cost.usd, 4)
    run.index_version = live.index_version
    save_run(run, settings.evaluation_db)
    report = write_report(run, report_dir)
    record_experiment(run, {**live.config, "thresholds": thresholds.model_dump()}, experiments_dir)
    return run, report
