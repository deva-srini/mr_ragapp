"""answer_question() (spec §6.9): retrieve → generate → verify → respond, with fakes."""

from collections.abc import Sequence

from answer_engine.generate import AnswerGenerator, Citation, GeneratedAnswer
from answer_engine.pipeline import AnswerPipeline, answer_question
from answer_engine.retrieve import RetrievedChunk
from core.models import Chunk

GERMS = (
    "There are three principal ways by which we fight disease germs: first, by keeping our "
    "bodies so well and strong that germs cannot live in them; second, by keeping germs out "
    "of our bodies; third, by preventing germs from accumulating in the world about us."
)
CHUNKS = [
    RetrievedChunk(
        Chunk(
            chunk_id="p008_germs_01",
            doc_id="book",
            doc_version="v",
            strategy="section",
            chunk_type="text",
            body=GERMS,
            pdf_page_start=8,
            pdf_page_end=8,
            printed_pages=["10"],
            section_kind="chapter",
            heading_path="Part I > Chapter 1 > Germs",
            content_hash="h",
        ),
        "book--section-1",
        0.3,
        0.9,
    )
]


class ScriptedModel:
    def __init__(self, *answers: GeneratedAnswer | None) -> None:
        self.answers = list(answers)

    def generate(self, question: str, context: str, feedback: str | None = None):
        return self.answers.pop(0)


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks
        self.queries: list[str] = []

    def retrieve(self, query: str, extra_queries: Sequence[str] = ()) -> list[RetrievedChunk]:
        self.queries.append(query)
        return self.chunks


QUESTION = "What are the main ways to fight disease germs according to the book?"


def pipeline(*answers: GeneratedAnswer | None, chunks=CHUNKS) -> AnswerPipeline:
    return AnswerPipeline(FakeRetriever(chunks), AnswerGenerator(ScriptedModel(*answers)))


def good() -> GeneratedAnswer:
    return GeneratedAnswer(
        answer="Keep strong, keep germs out, and kill germs around us.",
        citations=[Citation(chunk_id="p008_germs_01", quote="keeping germs out of our bodies")],
        answerable=True,
        uncertainty=None,
    )


def test_response_has_the_exact_core_keys() -> None:
    response = answer_question(QUESTION, pipeline=pipeline(good())).model_dump()

    assert {"question", "answer", "supporting_chunks"} <= response.keys()
    assert response["question"] == QUESTION
    supporting = response["supporting_chunks"][0]
    assert {"chunk_id", "page"} <= supporting.keys()
    assert supporting["chunk_id"] == "p008_germs_01"
    assert supporting["page"] == 8
    assert supporting["quote"] == "keeping germs out of our bodies"
    assert supporting["relevance"] == 0.9
    assert {"confidence", "uncertainty", "trace_id"} <= response.keys()


def test_every_supporting_quote_is_in_the_books_words() -> None:
    response = answer_question(QUESTION, pipeline=pipeline(good()))

    for supporting in response.supporting_chunks:
        assert supporting.quote.lower() in GERMS.lower()


def test_not_covered_question_has_no_supporting_chunks_and_low_confidence() -> None:
    declined = GeneratedAnswer(
        answer="The book doesn't cover COVID-19.", citations=[], answerable=False, uncertainty=None
    )

    response = answer_question(
        "What does the book say about COVID-19?", pipeline=pipeline(declined)
    )

    assert response.supporting_chunks == []
    assert response.answerable is False
    assert response.confidence.label == "low"


def test_confidence_is_higher_for_a_well_supported_answer() -> None:
    response = answer_question(QUESTION, pipeline=pipeline(good()))

    assert response.confidence.label == "high"
    assert 0 <= response.confidence.score <= 1
