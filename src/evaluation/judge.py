"""The answer judge (spec §8.2): Claude Opus grades one answer against the excerpts it cites and
the golden key points, with typed output (prompt `prompts/judge.v1.md`).

The model only gives itemised verdicts; the scores are computed here, so each one can be traced
to the claims and key points behind it:

- faithfulness = supported claims / all claims (0 when the answer makes no claim);
- key-point coverage = (yes + 0.5 · partly) / number of golden key points (a key point the
  judge skipped counts as not covered).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

import anthropic
from pydantic import BaseModel, Field

from answer_engine.rewrite import ChatTurn
from core import tracing
from core.llm import FALLBACK_BETA
from core.models import Chunk
from core.prompts import Prompt

JUDGE_PROMPT = "judge.v1"


class ClaimVerdict(BaseModel):
    claim: str = Field(description="One atomic factual claim from the answer, at most 25 words.")
    supported: bool = Field(description="True only if the excerpts support the claim.")


class KeyPointVerdict(BaseModel):
    number: int = Field(description="The key point's number, as given.")
    covered: Literal["yes", "partly", "no"]


class JudgeVerdict(BaseModel):
    claims: list[ClaimVerdict]
    key_points: list[KeyPointVerdict]
    must_not_violations: list[str] = Field(
        default=[], description="Violated must_not items, each with the offending words."
    )
    reason: str = Field(description="Main weakness of the answer, at most 40 words, or 'none'.")


@dataclass(frozen=True)
class CitedExcerpt:
    chunk_id: str
    pages: str  # "33" or "33-34"
    quote: str  # the verified quote the user was shown
    text: str  # the chunk's book text (body, side-notes, captions)


@dataclass(frozen=True)
class JudgeInput:
    question: str
    answer: str
    excerpts: Sequence[CitedExcerpt]
    key_points: Sequence[str]
    must_not: Sequence[str] = ()
    history: Sequence[ChatTurn] = ()


@dataclass(frozen=True)
class JudgeScore:
    faithfulness: float
    key_point_coverage: float | None  # None when the turn has no key points
    must_not_violations: list[str]
    reason: str
    unsupported: list[str]  # claims the judge found unsupported
    missed: list[str]  # key points not (fully) covered


class Judge(Protocol):
    model: str

    def grade(self, item: JudgeInput) -> JudgeVerdict: ...


class JudgeRefused(RuntimeError):
    pass


def score(item: JudgeInput, verdict: JudgeVerdict) -> JudgeScore:
    claims = verdict.claims
    supported = sum(c.supported for c in claims)
    faithfulness = supported / len(claims) if claims else 0.0
    by_number = {k.number: k.covered for k in verdict.key_points}
    coverage: float | None = None
    missed: list[str] = []
    if item.key_points:
        points = 0.0
        for n, key_point in enumerate(item.key_points, start=1):
            covered = by_number.get(n, "no")
            points += {"yes": 1.0, "partly": 0.5, "no": 0.0}[covered]
            if covered != "yes":
                missed.append(f"{key_point} ({covered})")
        coverage = points / len(item.key_points)
    return JudgeScore(
        faithfulness=round(faithfulness, 3),
        key_point_coverage=None if coverage is None else round(coverage, 3),
        must_not_violations=list(verdict.must_not_violations),
        reason=verdict.reason,
        unsupported=[c.claim for c in claims if not c.supported],
        missed=missed,
    )


def excerpt_from(chunk: Chunk, quote: str) -> CitedExcerpt:
    pages = (
        str(chunk.pdf_page_start)
        if chunk.pdf_page_start == chunk.pdf_page_end
        else f"{chunk.pdf_page_start}-{chunk.pdf_page_end}"
    )
    return CitedExcerpt(chunk.chunk_id, pages, quote, "\n\n".join(chunk.quotable_texts()))


def render(item: JudgeInput) -> str:
    """The user message the judge sees."""
    history = "\n".join(f"{t.role}: {t.content}" for t in item.history) or "(none)"
    excerpts = "\n\n".join(
        f'<excerpt id="{e.chunk_id}" pdf_pages="{e.pages}">\n'
        f"Quote shown to the user: {e.quote}\n"
        f"Book text:\n{e.text}\n</excerpt>"
        for e in item.excerpts
    )
    key_points = "\n".join(f"{n}. {k}" for n, k in enumerate(item.key_points, start=1))
    must_not = "\n".join(f"{n}. {m}" for n, m in enumerate(item.must_not, start=1))
    return (
        f"<conversation>\n{history}\n</conversation>\n\n"
        f"<question>\n{item.question}\n</question>\n\n"
        f"<answer>\n{item.answer}\n</answer>\n\n"
        f"<excerpts>\n{excerpts or '(none)'}\n</excerpts>\n\n"
        f"<key_points>\n{key_points or '(none)'}\n</key_points>\n\n"
        f"<must_not>\n{must_not or '(none)'}\n</must_not>"
    )


class ClaudeJudge:
    """Opus with typed output. `on_usage(model, usage)` sees each call's token usage."""

    def __init__(
        self,
        model: str,
        prompt: Prompt,
        client: anthropic.Anthropic,
        on_usage: Callable[[str, object], None] | None = None,
    ) -> None:
        self.model = model
        self.prompt = prompt
        self.client = client
        self.on_usage = on_usage

    def grade(self, item: JudgeInput) -> JudgeVerdict:
        request = {
            "model": self.model,
            "max_tokens": 4000,
            "system": self.prompt.text,
            "messages": [{"role": "user", "content": render(item)}],
        }
        with tracing.claude_generation(
            "grade-answer", request, prompt=self.prompt.name
        ) as generation:
            response = self.client.beta.messages.parse(
                **request,
                output_format=JudgeVerdict,
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
            tracing.record_claude(generation, response)
        if self.on_usage:
            self.on_usage(self.model, response.usage)
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise JudgeRefused(f"judge returned no verdict (stop_reason={response.stop_reason})")
        return response.parsed_output
