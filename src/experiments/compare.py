"""Apply E2's pre-registered decision rule (docs/experiments/E2-chunking-and-search.md) to the
latest run of every arm."""

import json
from dataclasses import dataclass
from pathlib import Path

from core.storage.sqlite import connect
from experiments.metrics import paired_bootstrap
from experiments.tracking import DDL, EXPERIMENTS_DIR

BASELINE = "section|dense|20"
MAX_TOKEN_RATIO = 1.5
CHUNKING_ORDER = ["section", "paragraph", "fixed", "hierarchical", "semantic", "section_ctx"]
SEARCH_ORDER = {"dense": 0, "rrf": 1, "w0.5": 2, "w0.3": 3, "w0.7": 3, "bm25": 4}


@dataclass
class Arm:
    arm: str
    run_id: str
    metrics: dict[str, float]
    per_turn: dict[str, float]  # turn id -> quote recall
    eligible: bool = True
    diff: tuple[float, float, float] | None = None  # (mean, low, high) vs the leader
    tied: bool = False

    @property
    def strategy(self) -> str:
        return self.arm.split("|")[0]

    @property
    def search(self) -> str:
        return self.arm.split("|")[1]

    @property
    def pool(self) -> int:
        return int(self.arm.split("|")[2])

    def simplicity(self) -> tuple[int, int, int, float]:
        return (
            CHUNKING_ORDER.index(self.strategy),
            SEARCH_ORDER[self.search],
            self.pool,
            self.metrics["tokens"],
        )


@dataclass
class Decision:
    arms: list[Arm]
    leader: Arm
    winner: Arm
    baseline: Arm


def decide(experiment: str = "E2", directory: Path = EXPERIMENTS_DIR) -> Decision:
    arms = _latest_arms(experiment, directory)
    baseline = arms[BASELINE]
    limit = MAX_TOKEN_RATIO * baseline.metrics["tokens"]
    for arm in arms.values():
        arm.eligible = arm.metrics["tokens"] <= limit
    eligible = [a for a in arms.values() if a.eligible]
    leader = max(eligible, key=lambda a: (a.metrics["quote_recall"], -a.metrics["tokens"]))
    turns = sorted(leader.per_turn)
    for arm in eligible:
        arm.diff = paired_bootstrap(
            [arm.per_turn[t] for t in turns], [leader.per_turn[t] for t in turns]
        )
        arm.tied = arm is leader or arm.diff[2] >= 0  # interval reaches 0: not worse
    winner = min((a for a in eligible if a.tied), key=Arm.simplicity)
    ordered = sorted(arms.values(), key=lambda a: -a.metrics["quote_recall"])
    return Decision(ordered, leader, winner, baseline)


def _latest_arms(experiment: str, directory: Path) -> dict[str, Arm]:
    with connect(directory / "experiments.db", DDL) as conn:
        rows = conn.execute(
            "SELECT run_id, arm FROM runs WHERE experiment = ? ORDER BY started_at", (experiment,)
        ).fetchall()
        latest = {r["arm"]: r["run_id"] for r in rows}
        arms = {}
        for arm, run_id in latest.items():
            metrics = {
                r["metric"]: r["value"]
                for r in conn.execute(
                    "SELECT metric, value FROM metrics WHERE run_id = ?", (run_id,)
                )
            }
            per_turn = {
                r["turn_id"]: r["value"]
                for r in conn.execute(
                    "SELECT turn_id, value FROM items WHERE run_id = ? AND metric = 'quote_recall'",
                    (run_id,),
                )
            }
            arms[arm] = Arm(arm, run_id, metrics, per_turn)
    return arms


def to_json(decision: Decision) -> str:
    return json.dumps(
        {
            "winner": decision.winner.arm,
            "winner_run_id": decision.winner.run_id,
            "leader": decision.leader.arm,
            "baseline": decision.baseline.arm,
            "arms": [
                {
                    "arm": a.arm,
                    "eligible": a.eligible,
                    "tied": a.tied,
                    "diff_vs_leader": a.diff,
                    **a.metrics,
                }
                for a in decision.arms
            ],
        },
        indent=2,
    )
