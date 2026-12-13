"""Query understanding (spec §6.3): standalone query, intent, sub-queries; raw query on failure."""

import time
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from answer_engine.rewrite import (
    ChatTurn,
    ClaudeQueryRewriter,
    QueryUnderstanding,
    recent_turns,
    understand_query,
)
from core.prompts import Prompt

C12_HISTORY = [
    ChatTurn(role="user", content="Which diseases does the book say mosquitoes carry?"),
    ChatTurn(role="assistant", content="Malaria and yellow fever."),
    ChatTurn(role="user", content="Didn't people once think malaria came from something else?"),
    ChatTurn(role="assistant", content="Yes, from night air and swamps."),
    ChatTurn(role="user", content="How do we get rid of the mosquitoes?"),
    ChatTurn(role="assistant", content="Drain standing water and use screens."),
]


class FakeRewriter:
    def __init__(
        self,
        result: QueryUnderstanding | None = None,
        delay: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.delay = delay
        self.error = error
        self.calls: list[tuple[str, list[ChatTurn], str | None]] = []

    def rewrite(
        self, message: str, history: Sequence[ChatTurn], memory: str | None = None
    ) -> QueryUnderstanding:
        self.calls.append((message, list(history), memory))
        time.sleep(self.delay)
        if self.error:
            raise self.error
        assert self.result is not None
        return self.result


class FakeMessages:
    def __init__(self, parsed: QueryUnderstanding | None, stop_reason: str = "end_turn") -> None:
        self.parsed = parsed
        self.stop_reason = stop_reason
        self.kwargs: dict[str, Any] = {}

    def parse(self, **kwargs: Any) -> SimpleNamespace:
        self.kwargs = kwargs
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=self.parsed)


class FakeClient:
    def __init__(self, messages: FakeMessages) -> None:
        self.messages = messages
        self.options: dict[str, Any] = {}

    def with_options(self, **options: Any) -> "FakeClient":
        self.options = options
        return self


def test_returns_the_model_rewrite() -> None:
    rewritten = QueryUnderstanding(
        standalone_query="What diseases do ticks carry and how do we get rid of them?",
        intent="follow_up",
        sub_queries=[],
    )

    result = understand_query("And ticks?", C12_HISTORY, FakeRewriter(rewritten))

    assert result.understanding == rewritten
    assert result.fallback_reason is None
    assert result.queries == ["What diseases do ticks carry and how do we get rid of them?"]


def test_timeout_falls_back_to_the_raw_query() -> None:
    slow = FakeRewriter(QueryUnderstanding(standalone_query="x", intent="question"), delay=0.5)

    started = time.perf_counter()
    result = understand_query("And ticks?", C12_HISTORY, slow, timeout_s=0.05)

    assert time.perf_counter() - started < 0.3
    assert result.understanding.standalone_query == "And ticks?"
    assert result.understanding.sub_queries == []
    assert result.fallback_reason == "timeout"


def test_error_falls_back_to_the_raw_query() -> None:
    result = understand_query("And ticks?", [], FakeRewriter(error=RuntimeError("boom")))

    assert result.understanding.standalone_query == "And ticks?"
    assert result.fallback_reason is not None
    assert "RuntimeError" in result.fallback_reason


def test_sub_queries_are_capped_at_three_and_blank_queries_dropped() -> None:
    many = QueryUnderstanding(
        standalone_query="  ",
        intent="question",
        sub_queries=["a?", " ", "b?", "c?", "d?"],
    )

    result = understand_query("Original question?", [], FakeRewriter(many))

    assert result.understanding.standalone_query == "Original question?"
    assert result.understanding.sub_queries == ["a?", "b?", "c?"]
    assert result.queries == ["a?", "b?", "c?"]


def test_recent_turns_keeps_the_last_n_user_turns_with_their_replies() -> None:
    kept = recent_turns(C12_HISTORY, turns=2)

    assert [t.content for t in kept] == [
        "Didn't people once think malaria came from something else?",
        "Yes, from night air and swamps.",
        "How do we get rid of the mosquitoes?",
        "Drain standing water and use screens.",
    ]


def test_claude_rewriter_sends_recent_turns_and_memory_with_a_timeout() -> None:
    parsed = QueryUnderstanding(standalone_query="What about ticks?", intent="follow_up")
    messages = FakeMessages(parsed)
    client = FakeClient(messages)
    rewriter = ClaudeQueryRewriter(
        model="claude-haiku-4-5-20251001",
        prompt=Prompt(name="rewrite.v1", text="PROMPT"),
        client=client,  # pyright: ignore[reportArgumentType]
        timeout_s=1.5,
        history_turns=2,
    )

    out = rewriter.rewrite("And ticks?", C12_HISTORY, memory="Interested in insects.")

    assert out == parsed
    assert client.options == {"timeout": 1.5, "max_retries": 0}
    assert messages.kwargs["system"] == "PROMPT"
    assert messages.kwargs["output_format"] is QueryUnderstanding
    content = messages.kwargs["messages"][0]["content"]
    assert "<latest>And ticks?</latest>" in content
    assert "Interested in insects." in content
    assert "How do we get rid of the mosquitoes?" in content
    assert "Which diseases does the book say mosquitoes carry?" not in content  # older than 2 turns


def test_claude_rewriter_refusal_falls_back_to_the_raw_query() -> None:
    client = FakeClient(FakeMessages(None, stop_reason="refusal"))
    rewriter = ClaudeQueryRewriter(
        model="m",
        prompt=Prompt(name="rewrite.v1", text="PROMPT"),
        client=client,  # pyright: ignore[reportArgumentType]
    )

    result = understand_query("And ticks?", C12_HISTORY, rewriter)

    assert result.understanding.standalone_query == "And ticks?"
    assert result.fallback_reason is not None
