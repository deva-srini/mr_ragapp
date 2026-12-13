"""The golden dataset (spec §8.1): multi-turn conversations with expected routes, reference
answers and evidence (PDF page + word-for-word quote)."""

from pathlib import Path

import yaml
from pydantic import BaseModel

GOLDEN_PATH = Path("eval/golden/golden.v1.yaml")
ANSWER_ROUTES = ("answer", "answer_with_caveat")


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


class Conversation(BaseModel):
    id: str
    title: str
    categories: list[str] = []
    turns: list[Turn]


class Golden(BaseModel):
    version: int | str
    status: str
    conversations: list[Conversation]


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
