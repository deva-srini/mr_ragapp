"""The request pipeline behind `/ask` and `/chat` (spec §6.1, §6.9):
[1] input guardrail ∥ [2] query rewrite → [3] retrieve → [4] generate + verify citations →
[5] output guardrail → respond.

A blocked message gets its fixed reply without retrieval. Guardrails are optional so tests
can run the core steps alone.
"""

import functools
import logging
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from answer_engine.generate import (
    ANSWER_PROMPT,
    AnswerGenerator,
    ClaudeAnswerModel,
    GenerationResult,
)
from answer_engine.guardrails import (
    SAFE_FALLBACK_ANSWER,
    ClaudeInputClassifier,
    ClaudeOutputClassifier,
    InputClassifier,
    OutputClassifier,
    check_output,
    load_prompt_fragments,
    understand_and_guard,
)
from answer_engine.library import Library, library_of
from answer_engine.limits import SpendMeter
from answer_engine.retrieve import IndexSource, RetrievedChunk, retriever_from_settings
from answer_engine.rewrite import ChatTurn, ClaudeQueryRewriter, QueryRewriter
from answer_engine.streaming import StreamSink
from core import tracing
from core.config import (
    ConfidenceSettings,
    GuardrailSettings,
    RewriteSettings,
    Settings,
    load_settings,
)
from core.llm import client_from_settings
from core.prompts import load_prompt

log = logging.getLogger(__name__)


class SupportingChunk(BaseModel):
    chunk_id: str
    page: int  # PDF page of the quote (see generate._page_of)
    printed_page: str | None
    quote: str
    relevance: float  # rerank score, 0 to 1
    heading_path: str = ""
    figure_ids: list[str] = []
    doc_id: str = ""


class Confidence(BaseModel):
    score: float
    label: Literal["high", "medium", "low"]
    explanation: str


class AnswerResponse(BaseModel):
    """The `/ask` response: the core keys `question`, `answer`, `supporting_chunks` (each with
    `chunk_id`, `page`) never change; the other keys are additions."""

    question: str
    answer: str
    supporting_chunks: list[SupportingChunk]
    answerable: bool
    confidence: Confidence
    uncertainty: str | None
    blocked_reason: str | None = None  # the route when the message got a fixed reply
    trace_id: str


class ChunkRetriever(Protocol):
    def retrieve(self, query: str, extra_queries: Sequence[str] = ()) -> list[RetrievedChunk]: ...


@dataclass(frozen=True)
class Guards:
    """Steps [1], [2] and [5] (spec §6.2, §6.3, §6.8)."""

    input_classifier: InputClassifier
    rewriter: QueryRewriter
    output_classifier: OutputClassifier
    guardrails: GuardrailSettings
    rewrite: RewriteSettings
    prompt_fragments: tuple[str, ...]
    library: Library = field(default_factory=Library)


class AnswerPipeline:
    def __init__(
        self,
        retriever: ChunkRetriever,
        generator: AnswerGenerator,
        guards: Guards | None = None,
        confidence: ConfidenceSettings | None = None,
    ) -> None:
        self.retriever = retriever
        self.generator = generator
        self.guards = guards
        self.confidence = confidence or ConfidenceSettings()

    def answer(
        self,
        question: str,
        history: Sequence[ChatTurn] = (),
        memory: str | None = None,
        sink: StreamSink | None = None,
        session_id: str | None = None,
    ) -> AnswerResponse:
        """The full answer. With a `sink`, progress stages and the answer text are streamed to
        it as well; the returned response is still the authoritative final answer.

        One Langfuse trace per call, with the response's `trace_id` as its id and the chat's
        `session_id` grouping the turns of a conversation (core.tracing)."""
        trace_id = uuid.uuid4().hex
        with (
            tracing.attributes(session_id=session_id, trace_name="answer-question"),
            tracing.observation("answer-question", trace_id=trace_id, input=question) as root,
        ):
            response = self._answer(question, history, memory, sink, trace_id, root)
            root.update(
                output=response.answer,
                metadata={
                    "answerable": response.answerable,
                    "blocked_reason": response.blocked_reason,
                    "confidence": response.confidence.label,
                    "citations": len(response.supporting_chunks),
                    "history_turns": len(history),
                },
            )
            if response.blocked_reason is None:
                root.score_trace(
                    name="confidence",
                    value=response.confidence.score,
                    comment=response.confidence.explanation,
                )
        return response

    def _answer(
        self,
        question: str,
        history: Sequence[ChatTurn],
        memory: str | None,
        sink: StreamSink | None,
        trace_id: str,
        root: Any,
    ) -> AnswerResponse:
        started = time.perf_counter()
        guards = self.guards

        query, extra_queries = question, ()
        if guards:  # [1] input guardrail ∥ [2] query rewrite
            if sink:
                sink.status("checking")
            with tracing.observation("understand-question", input=question) as step:
                guarded = understand_and_guard(
                    question,
                    history,
                    classifier=guards.input_classifier,
                    rewriter=guards.rewriter,
                    memory=memory,
                    guardrails=guards.guardrails,
                    rewrite=guards.rewrite,
                    replies=guards.library.replies(),
                )
                rewrite = guarded.rewrite
                step.update(
                    output={
                        "route": guarded.input.route,
                        "standalone_query": (
                            rewrite.understanding.standalone_query if rewrite else None
                        ),
                        "queries": list(rewrite.queries) if rewrite else [],
                    },
                    metadata={
                        "input_category": guarded.input.category,
                        "input_reason": guarded.input.reason,
                        "decided_by": guarded.input.source,
                        "latency_ms": guarded.latency_ms,
                    },
                    level="WARNING" if guarded.input.blocked else None,
                )
            if guarded.input.blocked or guarded.rewrite is None:
                log.info("blocked trace_id=%s route=%s", trace_id, guarded.input.route)
                return blocked(question, guarded.input.reply or "", guarded.input.route, trace_id)
            query = guarded.rewrite.understanding.standalone_query
            extra_queries = tuple(q for q in guarded.rewrite.queries if q != query)
        understood_at = time.perf_counter()

        if sink:
            sink.status("searching")
        with tracing.observation(
            "retrieve-context",
            as_type="retriever",
            input={"query": query, "extra_queries": list(extra_queries)},
        ) as step:
            chunks = self.retriever.retrieve(query, extra_queries)  # [3]
            step.update(
                output=[
                    {
                        "chunk_id": c.chunk_id,
                        "doc_id": c.doc_id,
                        "pages": [c.chunk.pdf_page_start, c.chunk.pdf_page_end],
                        "heading": c.chunk.heading_path,
                        "relevance": round(c.score, 4),
                    }
                    for c in chunks
                ],
                metadata={"index_versions": sorted({c.index_version for c in chunks})},
            )
        retrieved_at = time.perf_counter()
        if sink:
            sink.status("writing")
        result = self.generator.generate(query, chunks, sink)  # [4] generate + verify citations
        generated_at = time.perf_counter()

        response = respond(question, result, trace_id, chunks, self.confidence)
        if guards and response.answerable:  # [5] output guardrail
            with tracing.observation(
                "check-output", as_type="guardrail", input=response.answer
            ) as step:
                check = check_output(
                    query,
                    response.answer,
                    guards.output_classifier,
                    prompt_fragments=guards.prompt_fragments,
                    max_chars=guards.guardrails.max_answer_chars,
                    timeout_s=guards.guardrails.output_timeout_s,
                    safety_note=guards.library.safety_note(),
                )
                step.update(
                    output={"action": check.action},
                    metadata=check.model_dump(exclude={"answer"}),
                    level="WARNING" if check.action != "pass" else None,
                )
            if check.action == "fallback":
                response = blocked(question, SAFE_FALLBACK_ANSWER, None, trace_id)
            else:
                response = response.model_copy(update={"answer": check.answer})

        log.info(
            "answered trace_id=%s outcome=%s attempts=%d chunks=%d citations=%d rejected=%d "
            "understand_ms=%d retrieve_ms=%d generate_ms=%d output_ms=%d",
            trace_id,
            result.outcome,
            result.attempts,
            len(chunks),
            len(result.citations),
            len(result.rejected),
            (understood_at - started) * 1000,
            (retrieved_at - understood_at) * 1000,
            (generated_at - retrieved_at) * 1000,
            (time.perf_counter() - generated_at) * 1000,
        )
        return response


def blocked(question: str, reply: str, route: str | None, trace_id: str) -> AnswerResponse:
    """A fixed reply: no retrieval, no citations."""
    return AnswerResponse(
        question=question,
        answer=reply,
        supporting_chunks=[],
        answerable=False,
        confidence=Confidence(score=0.0, label="low", explanation="Not answered from the book."),
        uncertainty=None,
        blocked_reason=route,
        trace_id=trace_id,
    )


def respond(
    question: str,
    result: GenerationResult,
    trace_id: str,
    chunks: Sequence[RetrievedChunk] = (),
    rule: ConfidenceSettings | None = None,
) -> AnswerResponse:
    by_id = {c.chunk_id: c.chunk for c in chunks}
    return AnswerResponse(
        question=question,
        answer=result.answer.answer,
        supporting_chunks=[
            SupportingChunk(
                chunk_id=c.chunk_id,
                page=c.page,
                printed_page=c.printed_page,
                quote=c.quote,
                relevance=round(c.relevance, 4),
                heading_path=by_id[c.chunk_id].heading_path if c.chunk_id in by_id else "",
                figure_ids=by_id[c.chunk_id].figure_ids if c.chunk_id in by_id else [],
                doc_id=by_id[c.chunk_id].doc_id if c.chunk_id in by_id else "",
            )
            for c in result.citations
        ],
        answerable=result.outcome == "answered",
        confidence=confidence(result, rule),
        uncertainty=result.answer.uncertainty,
        trace_id=trace_id,
    )


def confidence(result: GenerationResult, rule: ConfidenceSettings | None = None) -> Confidence:
    """Interim rule until experiment E3 calibrates spec §6.7. Same weights, but two signals are
    stand-ins: the share of the model's citations that verified (for "share of answer sentences
    with a verified citation", which needs sentence-level citations) and "answered on the first
    attempt" (for the retrieval stop reason, which needs the reflection loop). Weights and
    label cut-offs come from `confidence` in the settings."""
    rule = rule or ConfidenceSettings()
    if result.outcome != "answered":
        return Confidence(
            score=0.0, label="low", explanation="No answer backed by the book's words."
        )
    top = max(c.relevance for c in result.citations)
    supported = len(result.citations) / max(result.proposed, 1)
    first_try = 1.0 if result.attempts == 1 else 0.0
    score = round(
        rule.relevance_weight * top
        + rule.verified_weight * supported
        + rule.first_try_weight * first_try,
        2,
    )
    label = "high" if score >= rule.high_at else "medium" if score >= rule.medium_at else "low"
    explanation = (
        f"Best cited passage relevance {top:.2f}; {len(result.citations)} of {result.proposed} "
        f"quotes matched the book; answered on attempt {result.attempts}."
    )
    return Confidence(score=score, label=label, explanation=explanation)


def pipeline_from_settings(
    settings: Settings, indexes: IndexSource | None = None, spend: SpendMeter | None = None
) -> AnswerPipeline:
    """The real pipeline: Cohere retrieval over `indexes` (default: every live index) and Sonnet."""
    tracing.configure(settings)
    if indexes is None:
        from answer_engine.index_loader import IndexLoader  # loads Chroma; only when needed

        loader = IndexLoader(settings)
        loader.refresh()
        indexes = loader
    # One client: one warm connection pool. With a spend meter, every call's usage is recorded.
    client = client_from_settings(settings, spend.http_hook() if spend else None)
    generation = settings.generation
    model = ClaudeAnswerModel(
        settings.models.answer,
        load_prompt(ANSWER_PROMPT),
        client,
        effort=generation.effort,
        max_tokens=generation.max_tokens,
        on_usage=spend.record_usage if spend else None,
    )
    rails = settings.guardrails
    guards = Guards(
        input_classifier=ClaudeInputClassifier(
            settings.models.guard, load_prompt("guard_input.v1"), client, rails.input_timeout_s
        ),
        rewriter=ClaudeQueryRewriter(
            settings.models.rewrite,
            load_prompt("rewrite.v1"),
            client,
            settings.rewrite.timeout_s,
            settings.rewrite.history_turns,
        ),
        output_classifier=ClaudeOutputClassifier(
            settings.models.guard, load_prompt("guard_output.v1"), client, rails.output_timeout_s
        ),
        guardrails=rails,
        rewrite=settings.rewrite,
        prompt_fragments=tuple(load_prompt_fragments()),
        library=library_of(indexes.current()),
    )
    return AnswerPipeline(
        retriever_from_settings(settings, indexes),
        AnswerGenerator(model, generation),
        guards,
        settings.confidence,
    )


@functools.cache
def _default_pipeline() -> AnswerPipeline:
    return pipeline_from_settings(load_settings())


def answer_question(
    question: str, pipeline: AnswerPipeline | None = None, history: Sequence[ChatTurn] = ()
) -> AnswerResponse:
    """Answer a question from the book (spec §6.9); `history` makes it a follow-up."""
    return (pipeline or _default_pipeline()).answer(question, history)
