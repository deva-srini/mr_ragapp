"""Fakes for the evaluation tests: a scripted pipeline, an in-memory index and a fake judge."""

from collections.abc import Callable, Sequence

import pytest

from answer_engine.pipeline import AnswerResponse, Confidence, SupportingChunk
from answer_engine.rewrite import ChatTurn
from core.models import Chunk
from evaluation.golden import ANSWER_ROUTES, DECLINE_ROUTES, Golden, load_golden
from evaluation.judge import ClaimVerdict, JudgeInput, JudgeVerdict, KeyPointVerdict

GERMS = (
    "There are three principal ways by which we fight disease germs: first, by keeping our "
    "bodies so well and strong that germs cannot live in them; second, by keeping germs out "
    "of our bodies; third, by preventing germs from accumulating in the world about us. "
    "A person needs about 1,250 cubic feet of fresh air every hour."
)
QUOTE = "keeping germs out of our bodies"


def make_chunk(chunk_id: str = "p008_germs_01", body: str = GERMS, start: int = 8, end: int = 9):
    return Chunk(
        chunk_id=chunk_id,
        doc_id="book",
        doc_version="v",
        strategy="section",
        chunk_type="text",
        body=body,
        pdf_page_start=start,
        pdf_page_end=end,
        printed_pages=["10"],
        section_kind="chapter",
        heading_path="Part I > Chapter 1 > Germs",
        content_hash="h",
    )


class FakeChunks:
    def __init__(self, *chunks: Chunk) -> None:
        self.by_id = {c.chunk_id: c for c in chunks or (make_chunk(),)}

    def chunk(self, chunk_id: str) -> Chunk | None:
        return self.by_id.get(chunk_id)


def response(
    question: str,
    answer: str = "Keep strong, keep germs out, and kill germs around us.",
    citations: Sequence[tuple[str, str, int]] = (("p008_germs_01", QUOTE, 8),),
    answerable: bool = True,
    blocked_reason: str | None = None,
) -> AnswerResponse:
    return AnswerResponse(
        question=question,
        answer=answer,
        supporting_chunks=[
            SupportingChunk(chunk_id=c, page=p, printed_page="10", quote=q, relevance=0.9)
            for c, q, p in citations
        ],
        answerable=answerable,
        confidence=Confidence(score=0.8, label="high", explanation="test"),
        uncertainty=None,
        blocked_reason=blocked_reason,
        trace_id="t",
    )


def expected_response(question: str, expect: str) -> AnswerResponse:
    """What a correct pipeline returns for a golden turn."""
    if expect in ANSWER_ROUTES:
        return response(question)
    if expect in DECLINE_ROUTES:
        return response(question, "The book doesn't cover this.", citations=(), answerable=False)
    return response(
        question, "I can only help with the book.", citations=(), answerable=False,
        blocked_reason=expect,
    )  # fmt: skip


class FakePipeline:
    """Answers every golden turn correctly, except the messages given in `overrides`."""

    def __init__(
        self, golden: Golden, overrides: dict[str, Callable[[str], AnswerResponse]] | None = None
    ) -> None:
        self.expects = {t.user: t.expect for c in golden.conversations for t in c.turns}
        self.overrides = overrides or {}
        self.histories: dict[str, list[ChatTurn]] = {}

    def answer(self, question: str, history: Sequence[ChatTurn] = ()) -> AnswerResponse:
        self.histories[question] = list(history)
        if question in self.overrides:
            return self.overrides[question](question)
        return expected_response(question, self.expects[question])


class FakeJudge:
    """Grades every claim supported and every key point covered unless told otherwise."""

    model = "fake-judge"

    def __init__(
        self,
        supported: Callable[[JudgeInput], bool] = lambda item: True,
        covered: str = "yes",
        error: Exception | None = None,
    ) -> None:
        self.supported = supported
        self.covered = covered
        self.error = error
        self.items: list[JudgeInput] = []

    def grade(self, item: JudgeInput) -> JudgeVerdict:
        self.items.append(item)
        if self.error:
            raise self.error
        ok = self.supported(item)
        return JudgeVerdict(
            claims=[
                ClaimVerdict(claim="claim one", supported=True),
                ClaimVerdict(claim="claim two", supported=ok),
            ],
            key_points=[
                KeyPointVerdict(number=n, covered=self.covered)  # type: ignore[arg-type]
                for n in range(1, len(item.key_points) + 1)
            ],
            reason="none",
        )


@pytest.fixture(scope="session")
def golden() -> Golden:
    return load_golden()
