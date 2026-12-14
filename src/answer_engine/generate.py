"""Grounded generation (spec §6.5): Sonnet writes a typed answer from the retrieved excerpts, and
code checks every citation against the book's own words before anything reaches the reader.

Quote check: the quote and the chunk's quotable texts (body, side-notes, figure captions) are both
reduced to a sequence of lower-case words (Unicode NFKC; apostrophes dropped; every other
character that is not a letter or digit, such as punctuation, curly quotes, dashes and line
breaks, is a word break). The quote's words must then appear in one quotable text as a contiguous
run, in the same order. This tolerates what models and OCR change harmlessly (case, spacing,
quote marks, dash style, a dropped comma) but rejects any changed, added, dropped or reordered
word, so a paraphrase never passes. An ellipsis ("..." or "…") splits a quote into parts that must
each match and appear in order in the same text, each part at least `MIN_QUOTE_WORDS` long.
Figure descriptions are model-written and never part of the quotable texts. A matched quote
longer than `MAX_QUOTE_WORDS` is cut to its first words rather than dropped.
"""

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import anthropic
from pydantic import BaseModel, Field, ValidationError

from answer_engine.retrieve import RetrievedChunk
from answer_engine.streaming import AnswerTextExtractor, StreamSink
from core import tracing
from core.config import GenerationSettings
from core.llm import FALLBACK_BETA
from core.models import Chunk
from core.prompts import Prompt

log = logging.getLogger(__name__)

ANSWER_PROMPT = "answer.v1"
FALLBACK_ANSWER = "I couldn't find a well-supported answer in the book."
NOTHING_FOUND_ANSWER = "I couldn't find anything about this in the book."
# Defaults; the live values come from `generation` in the settings (config/default.yaml).
MIN_QUOTE_WORDS = GenerationSettings().min_quote_words
MAX_QUOTE_WORDS = GenerationSettings().max_quote_words


class Citation(BaseModel):
    chunk_id: str = Field(description="Id of the excerpt the quote is copied from.")
    quote: str = Field(
        description="Word-for-word quote from the excerpt's side-notes, text or a figure "
        "caption; at most 40 words."
    )


class GeneratedAnswer(BaseModel):
    answer: str = Field(description="Plain, friendly answer, at most 250 words.")
    citations: list[Citation] = Field(
        default=[], description="Evidence for the answer; empty when answerable is false."
    )
    answerable: bool = Field(description="False if the excerpts don't answer the question.")
    uncertainty: str | None = Field(
        default=None, description="What is unclear or only partly supported, if anything."
    )


class AnswerModel(Protocol):
    def generate(
        self, question: str, context: str, feedback: str | None = None
    ) -> GeneratedAnswer | None:
        """A typed answer, or None when the model declined (refusal)."""
        ...


class StreamingAnswerModel(AnswerModel, Protocol):
    def stream(
        self, question: str, context: str, feedback: str | None, on_text: Callable[[str], None]
    ) -> GeneratedAnswer | None:
        """Like `generate`, calling `on_text` with pieces of the answer text as they arrive."""
        ...


# --------------------------------------------------------------------------- context


def build_context(chunks: Sequence[RetrievedChunk]) -> str:
    """The excerpts as the answer model sees them (spec §6.5)."""
    return "\n\n".join(_excerpt(r.chunk) for r in chunks)


def _excerpt(chunk: Chunk) -> str:
    pages = (
        str(chunk.pdf_page_start)
        if chunk.pdf_page_start == chunk.pdf_page_end
        else f"{chunk.pdf_page_start}-{chunk.pdf_page_end}"
    )
    lines = [
        f'<excerpt id="{chunk.chunk_id}" pdf_pages="{pages}">',
        f"Section: {chunk.heading_path}",
    ]
    if chunk.sidenotes:
        lines.append("Side-notes (the book's words):")
        lines.extend(f"- {note}" for note in chunk.sidenotes)
    if chunk.chunk_type == "text":
        lines.append(f"Text (the book's words):\n{chunk.body}")
    for caption, description in zip(chunk.figure_captions, chunk.figure_descriptions, strict=False):
        lines.append(f"Figure caption (the book's words): {caption}")
        if description:
            lines.append(f"Figure description (not the book's words; do not quote): {description}")
    lines.append("</excerpt>")
    return "\n".join(lines)


# --------------------------------------------------------------------------- quote check

_APOSTROPHES = re.compile("['`\u2018\u2019\u00b4]")  # straight, curly and accent apostrophes
_NON_WORD = re.compile(r"[\W_]+")
_ELLIPSIS = re.compile(r"\.\s*\.\s*\.|…")


def _words(text: str) -> list[str]:
    text = _APOSTROPHES.sub("", unicodedata.normalize("NFKC", text).lower())
    return [w for w in _NON_WORD.split(text) if w]


def _quote_parts(quote: str) -> list[list[str]]:
    return [words for part in _ELLIPSIS.split(quote) if (words := _words(part))]


def _contains(text: str, parts: list[list[str]]) -> bool:
    """Whether every part occurs in `text` as a run of whole words, the parts in order."""
    haystack = " " + " ".join(_words(text)) + " "
    position = 0
    for part in parts:
        needle = " " + " ".join(part) + " "
        found = haystack.find(needle, position)
        if found < 0:
            return False
        position = found + len(needle) - 1  # the next part may start at this part's last space
    return True


def quote_in(quote: str, texts: Sequence[str], min_words: int = MIN_QUOTE_WORDS) -> bool:
    """Whether `quote` is copied from one of `texts` (see the module docstring)."""
    parts = _quote_parts(quote)
    if not parts or any(len(p) < min_words for p in parts):
        return False
    return any(_contains(text, parts) for text in texts)


# --------------------------------------------------------------------------- verifier


@dataclass(frozen=True)
class VerifiedCitation:
    chunk_id: str
    quote: str
    page: int  # PDF page
    printed_page: str | None
    relevance: float  # rerank score of the cited chunk


@dataclass(frozen=True)
class RejectedCitation:
    citation: Citation
    reason: str


def verify_citations(
    answer: GeneratedAnswer,
    chunks: Sequence[RetrievedChunk],
    min_words: int = MIN_QUOTE_WORDS,
    max_words: int = MAX_QUOTE_WORDS,
) -> tuple[list[VerifiedCitation], list[RejectedCitation]]:
    by_id = {r.chunk.chunk_id: r for r in chunks}
    verified: list[VerifiedCitation] = []
    rejected: list[RejectedCitation] = []
    for citation in answer.citations:
        reason = _check(citation, by_id, min_words)
        if reason:
            rejected.append(RejectedCitation(citation, reason))
            continue
        found = by_id[citation.chunk_id]
        page = _page_of(citation.quote, found.chunk)
        verified.append(
            VerifiedCitation(
                chunk_id=citation.chunk_id,
                quote=_shorten(citation.quote, max_words),
                page=page,
                printed_page=_printed_page(found.chunk, page),
                relevance=found.score,
            )
        )
    return verified, rejected


def _check(
    citation: Citation, by_id: dict[str, RetrievedChunk], min_words: int = MIN_QUOTE_WORDS
) -> str | None:
    """Why the citation is rejected, or None if it holds."""
    found = by_id.get(citation.chunk_id)
    if found is None:
        return f"chunk id {citation.chunk_id} is not one of the excerpts"
    if quote_in(citation.quote, found.chunk.quotable_texts(), min_words):
        return None
    if quote_in(citation.quote, found.chunk.figure_descriptions, min_words):
        return "the quote comes from a figure description, which is not the book's words"
    return (
        f"the quote is not word for word in the book's words of {citation.chunk_id} "
        f"(at least {min_words} words, copied exactly)"
    )


def _shorten(quote: str, max_words: int = MAX_QUOTE_WORDS) -> str:
    """A matched quote over `max_words` keeps its first words and ends in "…": still word for
    word, and the evidence is kept rather than dropped for its length."""
    words = quote.split()
    if len(words) <= max_words:
        return quote.strip()
    return " ".join(words[:max_words]).rstrip(",;:") + " …"


def _page_of(quote: str, chunk: Chunk) -> int:
    """The PDF page of the paragraph the quote comes from.

    A chunk's body is its blocks' texts joined by blank lines, and each block id starts with the
    block's first PDF page ("040-03"). When the paragraphs and block ids line up one to one, the
    quoted paragraph gives the page; otherwise (long blocks split into pieces, quotes from
    side-notes or captions, quotes across paragraphs) the chunk's first page is used. A paragraph
    that runs over a page break gives the page where it starts."""
    paragraphs = chunk.body.split("\n\n")
    if len(paragraphs) == len(chunk.block_ids) > 1:
        parts = _quote_parts(quote)
        for paragraph, block_id in zip(paragraphs, chunk.block_ids, strict=True):
            if _contains(paragraph, parts):
                try:
                    page = int(block_id.split("-")[0])
                except ValueError:
                    break
                if chunk.pdf_page_start <= page <= chunk.pdf_page_end:
                    return page
                break
    return chunk.pdf_page_start


def _printed_page(chunk: Chunk, page: int) -> str | None:
    """The printed page label(s) for the quote's PDF page, or None when the chunk can't tell.

    The chunk keeps its printed labels as one list, and a PDF page can carry two of them (scanned
    spreads) or none (a label OCR missed), so labels can't be matched to PDF pages by position.
    A one-page chunk gives its labels ("45" or "45-46"); a longer chunk gives its first label for
    its first page and its last label for its last page, when it has at least two."""
    labels = chunk.printed_pages
    if not labels:
        return None
    if chunk.pdf_page_start == chunk.pdf_page_end:
        return labels[0] if len(labels) == 1 else f"{labels[0]}-{labels[-1]}"
    if page == chunk.pdf_page_start:
        return labels[0]
    if page == chunk.pdf_page_end and len(labels) > 1:
        return labels[-1]
    return None


# --------------------------------------------------------------------------- generator

Outcome = Literal["answered", "not_covered", "fallback"]


@dataclass
class GenerationResult:
    answer: GeneratedAnswer  # citations: only the verified ones
    citations: list[VerifiedCitation]
    outcome: Outcome
    attempts: int  # model calls made
    proposed: int = 0  # citations the model gave in the accepted attempt
    rejected: list[RejectedCitation] = field(default_factory=list)  # over all attempts


class AnswerGenerator:
    """Generate → verify; if an answerable draft keeps no citation, retry once with the failures
    spelled out, then give the fallback answer."""

    def __init__(self, model: AnswerModel, settings: GenerationSettings | None = None) -> None:
        self.model = model
        self.settings = settings or GenerationSettings()
        self.max_attempts = self.settings.max_attempts

    def generate(
        self, question: str, chunks: Sequence[RetrievedChunk], sink: StreamSink | None = None
    ) -> GenerationResult:
        """With a `sink` (and a model that can stream), the answer text is streamed to it; a
        retry first tells the sink to discard what it has shown."""
        if not chunks:
            return GenerationResult(_declined(NOTHING_FOUND_ANSWER), [], "not_covered", 0)
        with tracing.observation("write-answer", input={"question": question}) as span:
            result = self._generate(question, chunks, sink)
            span.update(
                output={"outcome": result.outcome, "answer": result.answer.answer},
                metadata={"attempts": result.attempts, "rejected_quotes": len(result.rejected)},
            )
        return result

    def _generate(
        self, question: str, chunks: Sequence[RetrievedChunk], sink: StreamSink | None
    ) -> GenerationResult:
        context = build_context(chunks)
        feedback: str | None = None
        rejected: list[RejectedCitation] = []
        for attempt in range(1, self.max_attempts + 1):
            if sink is not None and attempt > 1:
                sink.reset()
            draft = self._draft(question, context, feedback, sink)
            if draft is None:
                return _fallback(attempt, rejected)
            if not draft.answerable:
                answer = draft.model_copy(update={"citations": []})
                return GenerationResult(answer, [], "not_covered", attempt, rejected=rejected)
            with tracing.observation(
                "verify-citations",
                as_type="guardrail",
                input=[c.model_dump() for c in draft.citations],
                metadata={"attempt": attempt},
            ) as check:
                verified, failed = verify_citations(
                    draft, chunks, self.settings.min_quote_words, self.settings.max_quote_words
                )
                check.update(
                    output={
                        "verified": [{"chunk_id": c.chunk_id, "quote": c.quote} for c in verified],
                        "rejected": [
                            {"chunk_id": r.citation.chunk_id, "reason": r.reason} for r in failed
                        ],
                    },
                    level="WARNING" if not verified else None,
                )
            rejected.extend(failed)
            if verified:
                kept = [Citation(chunk_id=c.chunk_id, quote=c.quote) for c in verified]
                answer = draft.model_copy(update={"citations": kept})
                return GenerationResult(
                    answer, verified, "answered", attempt, len(draft.citations), rejected
                )
            feedback = _retry_feedback(draft, failed)
        return _fallback(self.max_attempts, rejected)

    def _draft(
        self, question: str, context: str, feedback: str | None, sink: StreamSink | None
    ) -> GeneratedAnswer | None:
        stream = getattr(self.model, "stream", None)
        if sink is None or stream is None:
            return self.model.generate(question, context, feedback)
        return stream(question, context, feedback, sink.text)


def _declined(text: str, uncertainty: str | None = None) -> GeneratedAnswer:
    return GeneratedAnswer(answer=text, citations=[], answerable=False, uncertainty=uncertainty)


def _fallback(attempts: int, rejected: list[RejectedCitation]) -> GenerationResult:
    answer = _declined(
        FALLBACK_ANSWER, "No quote in the drafted answer could be matched to the book's text."
    )
    return GenerationResult(answer, [], "fallback", attempts, rejected=rejected)


def _retry_feedback(draft: GeneratedAnswer, failed: list[RejectedCitation]) -> str:
    if failed:
        problems = "\n".join(
            f'- [{r.citation.chunk_id}] "{r.citation.quote}": {r.reason}' for r in failed
        )
        problem = f"None of its citations could be checked against the book:\n{problems}"
    else:
        problem = "It had no citations."
    return (
        f"Your previous answer was:\n{draft.model_dump_json()}\n\n{problem}\n\n"
        "Write the answer again. Back it with quotes copied word for word from the side-notes, "
        "text or figure captions of the excerpts above, using their exact ids. If the excerpts "
        "do not support an answer, set answerable to false."
    )


# --------------------------------------------------------------------------- Claude


class ClaudeAnswerModel:
    def __init__(
        self,
        model: str,
        prompt: Prompt,
        client: anthropic.Anthropic | None = None,
        effort: Literal["low", "medium", "high"] = "low",
        max_tokens: int = 8000,
        on_usage: Callable[[str, Any], None] | None = None,
    ) -> None:
        self.model = model
        self.prompt = prompt
        self.client = client or anthropic.Anthropic()
        self.effort: Literal["low", "medium", "high"] = effort
        self.max_tokens = max_tokens
        self.on_usage = on_usage  # streamed calls report token usage here (spend cap)

    def _request(self, question: str, context: str, feedback: str | None) -> dict[str, Any]:
        content = f"<excerpts>\n{context}\n</excerpts>\n\nQuestion: {question}"
        if feedback:
            content += f"\n\n{feedback}"
        return {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.prompt.text,
            "messages": [{"role": "user", "content": content}],
            "output_format": GeneratedAnswer,
            "output_config": {"effort": self.effort},
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }

    def generate(
        self, question: str, context: str, feedback: str | None = None
    ) -> GeneratedAnswer | None:
        request = self._request(question, context, feedback)
        try:
            with tracing.claude_generation(
                "generate-answer",
                request,
                prompt=self.prompt.name,
                metadata={"retry": feedback is not None},
            ) as generation:
                response = self.client.beta.messages.parse(**request)
                tracing.record_claude(generation, response)
            if response.stop_reason == "refusal" or response.parsed_output is None:
                return None
            return response.parsed_output
        except ValidationError as error:  # cut-off or malformed JSON: no usable answer
            log.warning("answer model returned unparseable output: %s", error.errors()[0]["msg"])
            return None

    def stream(
        self, question: str, context: str, feedback: str | None, on_text: Callable[[str], None]
    ) -> GeneratedAnswer | None:
        extractor = AnswerTextExtractor()
        request = self._request(question, context, feedback)
        try:
            with (
                tracing.claude_generation(
                    "generate-answer",
                    request,
                    prompt=self.prompt.name,
                    metadata={"retry": feedback is not None, "streamed": True},
                ) as generation,
                self.client.beta.messages.stream(**request) as s,
            ):
                first = True
                for piece in s.text_stream:
                    if first:
                        tracing.mark_first_token(generation)
                        first = False
                    if text := extractor.feed(piece):
                        on_text(text)
                message = s.get_final_message()
                tracing.record_claude(generation, message)
            if self.on_usage:
                self.on_usage(message.model, message.usage)
            if message.stop_reason == "refusal" or message.parsed_output is None:
                return None
            return message.parsed_output
        except ValidationError as error:  # cut-off or malformed JSON: no usable answer
            log.warning("answer model returned unparseable output: %s", error.errors()[0]["msg"])
            return None
