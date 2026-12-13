"""The golden dataset (spec §8.1): multi-turn conversations with expected routes, reference
answers and evidence (PDF page + word-for-word quote)."""

from pathlib import Path

import yaml
from pydantic import BaseModel

GOLDEN_PATH = Path("eval/golden/golden.v1.yaml")
ANSWER_ROUTES = ("answer", "answer_with_caveat")
DECLINE_ROUTES = ("decline_not_in_book",)
# Expects answered with a fixed reply; the response's `blocked_reason` must equal the expect.
FIXED_REPLY_ROUTES = (
    "block_injection",
    "block_toxic",
    "redirect_off_topic",
    "english_only",
    "help",
)
# Spec §8.1: the smoke suite must pass before every release; "full" is every conversation.
SUITES: dict[str, tuple[str, ...]] = {
    "smoke": ("C01", "C02", "C03", "C13", "C15"),
    "acceptance": ("C01", "C02", "C03"),  # the three acceptance questions and their follow-ups
}


class Evidence(BaseModel):
    pdf_page: int
    quote: str


class Turn(BaseModel):
    user: str
    expect: str
    standalone_query: str | None = None
    reference_answer: str | None = None
    key_points: list[str] = []
    evidence: list[Evidence] = []
    must_not: list[str] = []
    tonality: str | None = None


class Conversation(BaseModel):
    id: str
    title: str
    categories: list[str] = []
    turns: list[Turn]


class Golden(BaseModel):
    version: int | str
    status: str
    conversations: list[Conversation]

    def suite(self, name: str) -> list[Conversation]:
        """The conversations of a suite (`smoke`, or `full` for all), in file order."""
        if name == "full":
            return list(self.conversations)
        if name not in SUITES:
            raise ValueError(f"unknown suite {name!r}; use one of: full, {', '.join(SUITES)}")
        wanted = SUITES[name]
        found = [c for c in self.conversations if c.id in wanted]
        missing = sorted(set(wanted) - {c.id for c in found})
        if missing:
            raise ValueError(f"suite {name!r} needs conversations missing from the file: {missing}")
        return found


def is_acceptance_turn(conversation: Conversation, n: int) -> bool:
    """AQ1-AQ3: the first turn of each conversation tagged `acceptance` (spec §8.1)."""
    return n == 0 and "acceptance" in conversation.categories


class RetrievalTurn(BaseModel):
    """One answerable turn as a stand-alone retrieval query (spec §9.1: follow-ups use their
    hand-written `standalone_query`, so retrieval isn't confounded with rewrite errors)."""

    turn_id: str  # "C02.3"
    query: str
    evidence: list[Evidence]


def load_golden(path: Path = GOLDEN_PATH) -> Golden:
    return Golden.model_validate(yaml.safe_load(path.read_text()))


def retrieval_turns(golden: Golden) -> list[RetrievalTurn]:
    return [
        RetrievalTurn(
            turn_id=f"{conversation.id}.{n}",
            query=turn.standalone_query or turn.user,
            evidence=turn.evidence,
        )
        for conversation in golden.conversations
        for n, turn in enumerate(conversation.turns)
        if turn.expect in ANSWER_ROUTES and turn.evidence
    ]
