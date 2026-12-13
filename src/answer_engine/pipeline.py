"""The request pipeline behind `/ask` (spec §6.1, §6.9): retrieve → generate → verify → respond.

Steps not built yet have a marked place: the input guardrail and query rewrite ([1], [2]) run
before retrieval and may end the request or widen the search, and the output guardrail ([5])
runs on the verified answer before it is returned.
"""

import functools
import logging
import time
import uuid
from collections.abc import Sequence
from typing import Literal, Protocol

from pydantic import BaseModel

from answer_engine.generate import (
    ANSWER_PROMPT,
    AnswerGenerator,
    ClaudeAnswerModel,
    GenerationResult,
)
from answer_engine.retrieve import IndexSource, RetrievedChunk, retriever_from_settings
from core.config import Settings, load_settings
from core.llm import client_from_settings
from core.prompts import load_prompt

log = logging.getLogger(__name__)


class SupportingChunk(BaseModel):
    chunk_id: str
    page: int  # PDF page of the quote (see generate._page_of)
    printed_page: str | None
    quote: str
    relevance: float  # rerank score, 0 to 1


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
    trace_id: str


class ChunkRetriever(Protocol):
    def retrieve(self, query: str, extra_queries: Sequence[str] = ()) -> list[RetrievedChunk]: ...


class AnswerPipeline:
    def __init__(self, retriever: ChunkRetriever, generator: AnswerGenerator) -> None:
        self.retriever = retriever
        self.generator = generator

    def answer(self, question: str) -> AnswerResponse:
        trace_id = uuid.uuid4().hex
        started = time.perf_counter()

        # [1] input guardrail + [2] query rewrite (T12) go here: a block returns a fixed reply
        # without retrieval; the rewrite supplies the standalone query and sub-queries.
        query, extra_queries = question, ()

        chunks = self.retriever.retrieve(query, extra_queries)  # [3]
        retrieved_at = time.perf_counter()
        result = self.generator.generate(question, chunks)  # [4] generate + verify citations

        # [5] output guardrail (T12) goes here, on `result`.

        log.info(
            "answered trace_id=%s outcome=%s attempts=%d chunks=%d citations=%d rejected=%d "
            "retrieve_ms=%d generate_ms=%d",
            trace_id,
            result.outcome,
            result.attempts,
            len(chunks),
            len(result.citations),
            len(result.rejected),
            (retrieved_at - started) * 1000,
            (time.perf_counter() - retrieved_at) * 1000,
        )
        return respond(question, result, trace_id)


def respond(question: str, result: GenerationResult, trace_id: str) -> AnswerResponse:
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
            )
            for c in result.citations
        ],
        answerable=result.outcome == "answered",
        confidence=confidence(result),
        uncertainty=result.answer.uncertainty,
        trace_id=trace_id,
    )


def confidence(result: GenerationResult) -> Confidence:
    """Interim rule until experiment E3 calibrates spec §6.7. Same weights, but two signals are
    stand-ins: the share of the model's citations that verified (for "share of answer sentences
    with a verified citation", which needs sentence-level citations) and "answered on the first
    attempt" (for the retrieval stop reason, which needs the reflection loop)."""
    if result.outcome != "answered":
        return Confidence(
            score=0.0, label="low", explanation="No answer backed by the book's words."
        )
    top = max(c.relevance for c in result.citations)
    supported = len(result.citations) / max(result.proposed, 1)
    first_try = 1.0 if result.attempts == 1 else 0.0
    score = round(0.4 * top + 0.4 * supported + 0.2 * first_try, 2)
    label = "high" if score >= 0.75 else "medium" if score >= 0.5 else "low"
    explanation = (
        f"Best cited passage relevance {top:.2f}; {len(result.citations)} of {result.proposed} "
        f"quotes matched the book; answered on attempt {result.attempts}."
    )
    return Confidence(score=score, label=label, explanation=explanation)


def pipeline_from_settings(
    settings: Settings, indexes: IndexSource | None = None
) -> AnswerPipeline:
    """The real pipeline: Cohere retrieval over `indexes` (default: every live index) and Sonnet."""
    if indexes is None:
        from answer_engine.index_loader import IndexLoader  # loads Chroma; only when needed

        loader = IndexLoader(settings)
        loader.refresh()
        indexes = loader
    model = ClaudeAnswerModel(
        settings.models.answer, load_prompt(ANSWER_PROMPT), client_from_settings(settings)
    )
    return AnswerPipeline(retriever_from_settings(settings, indexes), AnswerGenerator(model))


@functools.cache
def _default_pipeline() -> AnswerPipeline:
    return pipeline_from_settings(load_settings())


def answer_question(question: str, pipeline: AnswerPipeline | None = None) -> AnswerResponse:
    """Answer one standalone question from the book (spec §6.9)."""
    return (pipeline or _default_pipeline()).answer(question)
