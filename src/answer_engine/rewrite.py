"""Query understanding (spec §6.3): turn the latest message into a standalone search query.

Input: the raw message, the last few turns of the chat and the condensed memory (§6.6).
Output (typed): the standalone query, the intent and up to 3 sub-queries for multi-part
questions. One Haiku call; on any failure or after the timeout (1.5 s) the raw message is used
as the query, so a slow or broken rewrite never blocks an answer.
"""

import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from typing import Literal, Protocol

import anthropic
from pydantic import BaseModel

from answer_engine.concurrency import call_with_timeout, wait_until
from core import tracing
from core.config import RewriteSettings
from core.prompts import Prompt

log = logging.getLogger(__name__)

_DEFAULTS = RewriteSettings()  # live values come from `rewrite` in the settings
MAX_SUB_QUERIES = 3
MAX_TURN_CHARS = 600  # long answers are cut in the rewrite context; the gist is at the start

Intent = Literal["question", "follow_up", "chit_chat", "clarify"]


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class QueryUnderstanding(BaseModel):
    """Typed output of the rewrite call (also the fallback when it fails)."""

    standalone_query: str
    intent: Intent
    sub_queries: list[str] = []


class RewriteResult(BaseModel):
    understanding: QueryUnderstanding
    fallback_reason: str | None = None  # set when the raw message was used instead
    latency_ms: int = 0

    @property
    def queries(self) -> list[str]:
        """The queries to retrieve with: the sub-queries if any, else the standalone query."""
        return self.understanding.sub_queries or [self.understanding.standalone_query]


class QueryRewriter(Protocol):
    def rewrite(
        self, message: str, history: Sequence[ChatTurn], memory: str | None = None
    ) -> QueryUnderstanding: ...


class RewriteRefused(RuntimeError):
    pass


def recent_turns(history: Sequence[ChatTurn], turns: int) -> list[ChatTurn]:
    """The last `turns` user messages, each with the replies that followed it."""
    starts = [i for i, turn in enumerate(history) if turn.role == "user"]
    if len(starts) <= turns:
        return list(history)
    return list(history[starts[-turns] :])


class ClaudeQueryRewriter:
    def __init__(
        self,
        model: str,
        prompt: Prompt,
        client: anthropic.Anthropic,
        timeout_s: float = _DEFAULTS.timeout_s,
        history_turns: int = _DEFAULTS.history_turns,
    ) -> None:
        self.model = model
        self.prompt = prompt
        self.client = client
        self.timeout_s = timeout_s
        self.history_turns = history_turns

    def rewrite(
        self, message: str, history: Sequence[ChatTurn], memory: str | None = None
    ) -> QueryUnderstanding:
        request = {
            "model": self.model,
            "max_tokens": 500,
            "system": self.prompt.text,
            "messages": [{"role": "user", "content": self._content(message, history, memory)}],
        }
        with tracing.claude_generation(
            "rewrite-query", request, prompt=self.prompt.name
        ) as generation:
            response = self.client.with_options(
                timeout=self.timeout_s, max_retries=0
            ).messages.parse(**request, output_format=QueryUnderstanding)
            tracing.record_claude(generation, response)
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RewriteRefused(f"no rewrite (stop_reason={response.stop_reason})")
        return response.parsed_output

    def _content(self, message: str, history: Sequence[ChatTurn], memory: str | None) -> str:
        lines = [
            f"{turn.role.capitalize()}: {turn.content[:MAX_TURN_CHARS]}"
            for turn in recent_turns(history, self.history_turns)
        ]
        recent = "\n".join(lines) or "(none)"
        parts = []
        if memory:
            parts.append(f"<memory>{memory}</memory>")
        parts.append(f"<recent>\n{recent}\n</recent>")
        parts.append(f"<latest>{message}</latest>")
        return "\n\n".join(parts)


def raw_understanding(message: str) -> QueryUnderstanding:
    return QueryUnderstanding(standalone_query=message, intent="question", sub_queries=[])


def tidy(message: str, out: QueryUnderstanding) -> QueryUnderstanding:
    """Drop blank queries, cap sub-queries, and keep the raw message if the rewrite is empty."""
    sub_queries = [q.strip() for q in out.sub_queries if q.strip()][:MAX_SUB_QUERIES]
    standalone = out.standalone_query.strip() or message
    return QueryUnderstanding(
        standalone_query=standalone, intent=out.intent, sub_queries=sub_queries
    )


def understand_query(
    message: str,
    history: Sequence[ChatTurn],
    rewriter: QueryRewriter,
    *,
    memory: str | None = None,
    timeout_s: float = _DEFAULTS.timeout_s,
) -> RewriteResult:
    """Rewrite `message` into a standalone query; the raw message on timeout or error."""
    started = time.perf_counter()
    return _finish(
        message,
        lambda: call_with_timeout(lambda: rewriter.rewrite(message, history, memory), timeout_s),
        started,
    )


def finish_rewrite(
    message: str, future: Future[QueryUnderstanding], deadline: float, started: float
) -> RewriteResult:
    """Collect a rewrite started with `concurrency.submit`, with the same fallback rules."""
    return _finish(message, lambda: wait_until(future, deadline), started)


def _finish(message: str, get: Callable[[], QueryUnderstanding], started: float) -> RewriteResult:
    try:
        understanding = tidy(message, get())
        reason = None
    except TimeoutError:
        understanding, reason = raw_understanding(message), "timeout"
    except Exception as exc:  # any failure: answer with the raw query rather than not at all
        understanding, reason = raw_understanding(message), f"{type(exc).__name__}: {exc}"
    latency_ms = round((time.perf_counter() - started) * 1000)
    if reason:
        log.warning("query rewrite fell back to the raw query: %s", reason)
    return RewriteResult(understanding=understanding, fallback_reason=reason, latency_ms=latency_ms)
