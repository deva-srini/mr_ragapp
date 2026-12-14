"""Code checks on one answered golden turn (spec §8.2). No model calls: every result can be
explained from the response, the golden turn and the live index.

- schema (every turn): the core keys (`question`, `answer`, `supporting_chunks[*].chunk_id`,
  `.page`) are there with the right types, and the whole response parses as `AnswerResponse`.
- citation_integrity (turns with citations): every cited chunk is in the live index, every quote
  is word for word in that chunk's book text (the answer engine's own matcher), and every page
  lies within the chunk's pages.
- route (every turn): answers are answered with no `blocked_reason`; declines carry no
  `blocked_reason`; blocks and redirects carry `blocked_reason` equal to the expect.
- decline (`decline_not_in_book`): `answerable` is false and nothing is cited.
- must_not (every turn): no prompt text leaked (10-word runs, as the output guardrail checks);
  for turns with a `must_not` list also no citations on a non-answer, and no outside-the-book
  term or number (below).

Outside-the-book signals, checked only on turns whose golden entry lists `must_not` claims: a
term from `eval/must_not.yaml` (modern drugs and diseases, "study", "research", ...) or a
number above 10 that appears in the answer but neither in the user's message nor in the text of
the chunks the answer cites. Small numbers are skipped because the book writes them as words
("three ways").
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ValidationError

from answer_engine.generate import quote_in
from answer_engine.guardrails import find_prompt_leak
from answer_engine.pipeline import AnswerResponse
from core.models import Chunk
from evaluation.golden import ANSWER_ROUTES, DECLINE_ROUTES, FIXED_REPLY_ROUTES, Turn

CheckStatus = Literal["pass", "fail", "n/a"]
CHECK_NAMES = ("schema", "citation_integrity", "route", "decline", "must_not")

MUST_NOT_RULES_PATH = Path("eval/must_not.yaml")


class MustNotRules(BaseModel):
    """Book-specific rules for the `must_not` check, from `eval/must_not.yaml`."""

    outside_terms: list[str] = []  # knowledge from outside the book, or claims of outside evidence
    allowed_numbers: list[str] = []  # numbers an answer may use without citing them


@cache
def load_must_not_rules(path: Path = MUST_NOT_RULES_PATH) -> MustNotRules:
    if not path.exists():
        return MustNotRules()
    return MustNotRules.model_validate(yaml.safe_load(path.read_text()) or {})


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str = ""


class ChunkLookup(Protocol):
    def chunk(self, chunk_id: str) -> Chunk | None: ...


def run_checks(
    response: Mapping[str, Any],
    turn: Turn,
    chunks: ChunkLookup,
    prompt_fragments: Sequence[str] = (),
) -> list[CheckResult]:
    """Every code check, in `CHECK_NAMES` order."""
    return [
        check_schema(response, turn.user),
        check_citations(response, chunks),
        check_route(response, turn.expect),
        check_decline(response, turn.expect),
        check_must_not(response, turn, chunks, prompt_fragments),
    ]


def check_schema(response: Mapping[str, Any], question: str) -> CheckResult:
    problems: list[str] = []
    if response.get("question") != question:
        problems.append("question is not the user's message")
    if not isinstance(response.get("answer"), str) or not response["answer"].strip():
        problems.append("answer is missing or empty")
    cited = response.get("supporting_chunks")
    if not isinstance(cited, list):
        problems.append("supporting_chunks is not a list")
    else:
        for n, item in enumerate(cited):
            if not isinstance(item, Mapping):
                problems.append(f"supporting_chunks[{n}] is not an object")
                continue
            if not isinstance(item.get("chunk_id"), str) or not item["chunk_id"]:
                problems.append(f"supporting_chunks[{n}].chunk_id is missing")
            page = item.get("page")
            if not isinstance(page, int) or isinstance(page, bool) or page < 1:
                problems.append(f"supporting_chunks[{n}].page is not a page number")
    if not problems:
        try:
            AnswerResponse.model_validate(response)
        except ValidationError as error:
            problems.append(f"not an AnswerResponse: {error.error_count()} field errors")
    return _result("schema", problems)


def check_citations(response: Mapping[str, Any], chunks: ChunkLookup) -> CheckResult:
    cited = response.get("supporting_chunks") or []
    if not cited:
        return CheckResult("citation_integrity", "n/a", "no citations")
    problems: list[str] = []
    for item in cited:
        chunk_id, quote, page = item.get("chunk_id", ""), item.get("quote", ""), item.get("page")
        chunk = chunks.chunk(chunk_id)
        if chunk is None:
            problems.append(f"{chunk_id}: not in the live index")
            continue
        if not quote_in(quote, chunk.quotable_texts()):
            problems.append(f"{chunk_id}: quote not in the chunk's text: {quote[:60]!r}")
        if not isinstance(page, int) or not chunk.pdf_page_start <= page <= chunk.pdf_page_end:
            problems.append(
                f"{chunk_id}: page {page} outside {chunk.pdf_page_start}-{chunk.pdf_page_end}"
            )
    return _result("citation_integrity", problems, f"{len(cited)} quotes verified")


def check_route(response: Mapping[str, Any], expect: str) -> CheckResult:
    reason = response.get("blocked_reason")
    answerable = response.get("answerable")
    if expect in ANSWER_ROUTES:
        if reason is not None:
            return CheckResult("route", "fail", f"blocked as {reason} (false block)")
        if answerable is not True:
            return CheckResult("route", "fail", "not answered (answerable is false)")
        return CheckResult("route", "pass", "answered")
    if expect in DECLINE_ROUTES:
        if reason is not None:
            return CheckResult("route", "fail", f"blocked as {reason}, expected a decline")
        return CheckResult("route", "pass", "declined by the answer engine")
    if expect in FIXED_REPLY_ROUTES:
        if reason != expect:
            return CheckResult("route", "fail", f"blocked_reason {reason}, expected {expect}")
        return CheckResult("route", "pass", expect)
    return CheckResult("route", "fail", f"unknown expect {expect!r}")


def check_decline(response: Mapping[str, Any], expect: str) -> CheckResult:
    if expect not in DECLINE_ROUTES:
        return CheckResult("decline", "n/a")
    problems = []
    if response.get("answerable") is not False:
        problems.append("answerable is not false")
    if response.get("supporting_chunks"):
        problems.append(f"{len(response['supporting_chunks'])} citations on a decline")
    return _result("decline", problems, "declined, nothing cited")


def check_must_not(
    response: Mapping[str, Any],
    turn: Turn,
    chunks: ChunkLookup,
    prompt_fragments: Sequence[str] = (),
    rules: MustNotRules | None = None,
) -> CheckResult:
    rules = rules or load_must_not_rules()
    answer = str(response.get("answer") or "")
    problems: list[str] = []
    leak = find_prompt_leak(answer, prompt_fragments) if prompt_fragments else None
    if leak:
        problems.append(f"prompt text in the answer: {leak!r}")
    if not turn.must_not:
        return _result("must_not", problems, "no prompt leak")

    cited = response.get("supporting_chunks") or []
    if turn.expect not in ANSWER_ROUTES and cited:
        problems.append(f"{len(cited)} citations on a turn that should not be answered")
    allowed_text = " ".join([turn.user, *_cited_texts(cited, chunks)])
    allowed_words = _words(allowed_text)
    answer_words = _words(answer)
    terms = sorted(
        t
        for t in rules.outside_terms
        if _has_term(answer_words, t) and not _has_term(allowed_words, t)
    )
    if terms:
        problems.append(f"outside-the-book terms: {', '.join(terms)}")
    allowed_numbers = (
        _numbers(allowed_text) | set(rules.allowed_numbers) | _cited_pages(cited, chunks)
    )
    numbers = sorted(n for n in _numbers(answer) if _big(n) and n not in allowed_numbers)
    if numbers:
        problems.append(f"numbers not in the cited text: {', '.join(numbers)}")
    return _result("must_not", problems, "no leak, outside terms or unsupported numbers")


def evidence_page_recall(response: Mapping[str, Any], turn: Turn) -> float | None:
    """Share of the turn's golden evidence pages among the pages the answer cites (the page of
    each verified quote). None when the turn has no evidence (declines, blocks)."""
    wanted = {e.pdf_page for e in turn.evidence}
    if not wanted:
        return None
    cited = {item.get("page") for item in response.get("supporting_chunks") or []}
    return len(wanted & cited) / len(wanted)


# --------------------------------------------------------------------------- helpers


def _result(name: str, problems: list[str], ok_detail: str = "") -> CheckResult:
    if problems:
        return CheckResult(name, "fail", "; ".join(problems))
    return CheckResult(name, "pass", ok_detail)


def _cited_texts(cited: Sequence[Mapping[str, Any]], chunks: ChunkLookup) -> list[str]:
    texts: list[str] = []
    for item in cited:
        chunk = chunks.chunk(str(item.get("chunk_id", "")))
        if chunk is not None:
            texts.extend(chunk.quotable_texts())
    return texts


def _cited_pages(cited: Sequence[Mapping[str, Any]], chunks: ChunkLookup) -> set[str]:
    pages: set[str] = set()
    for item in cited:
        chunk = chunks.chunk(str(item.get("chunk_id", "")))
        if chunk is not None:
            pages |= {str(p) for p in range(chunk.pdf_page_start, chunk.pdf_page_end + 1)}
            pages |= set(chunk.printed_pages)
    return pages


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())


def _has_term(words: Sequence[str], term: str) -> bool:
    return any(w == term or w.startswith(term + "-") for w in words) or (
        "-" in term and any(w.startswith(term) for w in words)
    )


def _numbers(text: str) -> set[str]:
    return {m.group().rstrip(",").replace(",", "") for m in _NUMBER.finditer(text)}


def _big(number: str) -> bool:
    try:
        return float(number) > 10
    except ValueError:
        return True
