"""The judge: scores computed from itemised verdicts, and the Claude call (faked client)."""

from types import SimpleNamespace

import pytest
from conftest import make_chunk

from answer_engine.rewrite import ChatTurn
from core.prompts import Prompt
from evaluation.judge import (
    ClaimVerdict,
    ClaudeJudge,
    JudgeInput,
    JudgeRefused,
    JudgeVerdict,
    KeyPointVerdict,
    excerpt_from,
    render,
    score,
)

ITEM = JudgeInput(
    question="What are the main ways to fight disease germs?",
    answer="Keep strong, keep germs out, kill germs.",
    excerpts=[excerpt_from(make_chunk(), "keeping germs out of our bodies")],
    key_points=["keep the body strong", "keep germs out", "kill germs around us"],
    must_not=["statistics not in the book"],
    history=[ChatTurn(role="user", content="hi"), ChatTurn(role="assistant", content="hello")],
)


def verdict(*supported: bool, covered=("yes", "partly"), violations=()) -> JudgeVerdict:
    return JudgeVerdict(
        claims=[ClaimVerdict(claim=f"c{n}", supported=s) for n, s in enumerate(supported)],
        key_points=[KeyPointVerdict(number=n, covered=c) for n, c in enumerate(covered, start=1)],
        must_not_violations=list(violations),
        reason="none",
    )


def test_faithfulness_is_the_share_of_supported_claims() -> None:
    result = score(ITEM, verdict(True, True, True, False))

    assert result.faithfulness == 0.75
    assert result.unsupported == ["c3"]


def test_coverage_counts_partly_as_half_and_skipped_points_as_missed() -> None:
    result = score(ITEM, verdict(True))  # third key point not returned by the judge

    assert result.key_point_coverage == 0.5  # (1 + 0.5 + 0) / 3
    assert result.missed == ["keep germs out (partly)", "kill germs around us (no)"]


def test_an_answer_without_claims_scores_zero() -> None:
    assert score(ITEM, verdict()).faithfulness == 0.0


def test_no_key_points_gives_no_coverage() -> None:
    item = JudgeInput(question="q", answer="a", excerpts=[], key_points=[])
    assert score(item, verdict(True, covered=())).key_point_coverage is None


def test_render_puts_every_part_in_its_tags() -> None:
    text = render(ITEM)

    for tag in ("conversation", "question", "answer", "excerpts", "key_points", "must_not"):
        assert f"<{tag}>" in text and f"</{tag}>" in text
    assert "1. keep the body strong" in text
    assert "Quote shown to the user: keeping germs out of our bodies" in text
    assert 'pdf_pages="8-9"' in text
    assert "user: hi" in text


class FakeMessages:
    def __init__(self, result) -> None:
        self.result = result
        self.kwargs: dict = {}

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.result


def fake_client(result) -> SimpleNamespace:
    return SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages(result)))


def test_claude_judge_sends_typed_request_and_reports_usage() -> None:
    usage = SimpleNamespace(input_tokens=100, output_tokens=20)
    client = fake_client(
        SimpleNamespace(parsed_output=verdict(True), stop_reason="end_turn", usage=usage)
    )
    seen = []
    judge = ClaudeJudge(
        "claude-opus-5-5",
        Prompt("judge.v1", "rubric"),
        client,  # type: ignore[arg-type]
        on_usage=lambda model, u: seen.append((model, u)),
    )

    result = judge.grade(ITEM)

    assert result.claims[0].supported
    kwargs = client.beta.messages.kwargs
    assert kwargs["model"] == "claude-opus-5-5"
    assert kwargs["output_format"] is JudgeVerdict
    assert kwargs["system"] == "rubric"
    assert seen == [("claude-opus-5-5", usage)]


def test_claude_judge_raises_on_refusal() -> None:
    client = fake_client(SimpleNamespace(parsed_output=None, stop_reason="refusal", usage=None))
    judge = ClaudeJudge("m", Prompt("judge.v1", "rubric"), client)  # type: ignore[arg-type]

    with pytest.raises(JudgeRefused):
        judge.grade(ITEM)
