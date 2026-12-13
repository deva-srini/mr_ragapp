"""Grounded generation (spec §6.5): context format, citation checks, one retry, fallback."""

from answer_engine.generate import (
    FALLBACK_ANSWER,
    AnswerGenerator,
    Citation,
    GeneratedAnswer,
    build_context,
    quote_in,
    verify_citations,
)
from answer_engine.retrieve import RetrievedChunk
from core.models import Chunk

GERMS = (
    "There are three principal ways by which we fight disease germs: first, by keeping our "
    "bodies so well and strong that germs cannot live in them; second, by keeping germs out "
    "of our bodies; third, by preventing germs from accumulating in the world about us."
)


def chunk(
    chunk_id: str,
    body: str,
    *,
    sidenotes: list[str] | None = None,
    captions: list[str] | None = None,
    descriptions: list[str] | None = None,
    pages: tuple[int, int] = (8, 8),
    printed: list[str] | None = None,
    block_ids: list[str] | None = None,
) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        doc_id="book",
        doc_version="v",
        strategy="section",
        chunk_type="text",
        body=body,
        pdf_page_start=pages[0],
        pdf_page_end=pages[1],
        printed_pages=printed or [],
        section_kind="chapter",
        heading_path="Part I > Chapter 1 > Germs",
        sidenotes=sidenotes or [],
        figure_captions=captions or [],
        figure_descriptions=descriptions or [],
        block_ids=block_ids or [],
        content_hash=chunk_id,
    )


def retrieved(c: Chunk, score: float = 0.9) -> RetrievedChunk:
    return RetrievedChunk(c, "book--section-1", 0.3, score)


FIG = chunk(
    "p008_germs_01",
    GERMS,
    sidenotes=["How we fight germs."],
    captions=["Fig. 3. A drop of milk, magnified."],
    descriptions=["A round dish holding many tiny rod-shaped bacteria drawn in black ink."],
)
CHUNKS = [retrieved(FIG)]


class ScriptedModel:
    """Returns the scripted answers in turn and records each call."""

    def __init__(self, *answers: GeneratedAnswer | None) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, str, str | None]] = []

    def generate(self, question: str, context: str, feedback: str | None = None):
        self.calls.append((question, context, feedback))
        return self.answers.pop(0)


def answer(*citations: tuple[str, str], answerable: bool = True) -> GeneratedAnswer:
    return GeneratedAnswer(
        answer="The book names three ways.",
        citations=[Citation(chunk_id=c, quote=q) for c, q in citations],
        answerable=answerable,
        uncertainty=None,
    )


# --------------------------------------------------------------------------- context


def test_context_labels_the_books_words_and_the_model_written_descriptions() -> None:
    context = build_context(CHUNKS)

    assert 'id="p008_germs_01"' in context
    assert "Part I > Chapter 1 > Germs" in context
    assert "Side-notes (the book's words)" in context
    assert "Text (the book's words)" in context
    assert "Figure caption (the book's words): Fig. 3. A drop of milk, magnified." in context
    assert "not the book's words; do not quote" in context
    assert "rod-shaped bacteria" in context


# --------------------------------------------------------------------------- quote matching


def test_quote_matching_ignores_case_whitespace_punctuation_and_quote_marks() -> None:
    texts = ['We sometimes call this a "run-down" condition.  It is\nserious.']

    assert quote_in("we sometimes call this a \u2018run\u2014down\u2019 condition", texts)
    assert quote_in("We sometimes call this a “run-down” condition. It is serious", texts)


def test_quote_matching_rejects_paraphrase_reordering_and_tiny_quotes() -> None:
    texts = [GERMS]

    assert not quote_in("three main ways by which we fight disease germs", texts)
    assert not quote_in("keeping germs out of our bodies; first, by keeping", texts)
    assert not quote_in("germs", texts)


def test_quote_matching_allows_an_ellipsis_between_parts_in_order() -> None:
    texts = [GERMS]

    assert quote_in("three principal ways ... keeping germs out of our bodies", texts)
    assert not quote_in("keeping germs out of our bodies … three principal ways", texts)


# --------------------------------------------------------------------------- verifier


def test_verifier_keeps_quotes_from_body_sidenotes_and_captions() -> None:
    verified, rejected = verify_citations(
        answer(
            ("p008_germs_01", "keeping germs out of our bodies"),
            ("p008_germs_01", "How we fight germs"),
            ("p008_germs_01", "A drop of milk, magnified"),
        ),
        CHUNKS,
    )

    assert len(verified) == 3
    assert rejected == []


def test_verifier_drops_invented_chunk_ids() -> None:
    verified, rejected = verify_citations(
        answer(("p999_made-up_01", "keeping germs out of our bodies")), CHUNKS
    )

    assert verified == []
    assert "not one of the excerpts" in rejected[0].reason


def test_verifier_drops_invented_and_paraphrased_quotes() -> None:
    verified, rejected = verify_citations(
        answer(
            ("p008_germs_01", "wash your hands with soap after school"),
            ("p008_germs_01", "keep germs away from our bodies"),
        ),
        CHUNKS,
    )

    assert verified == []
    assert len(rejected) == 2


def test_verifier_never_accepts_quotes_from_figure_descriptions() -> None:
    verified, rejected = verify_citations(
        answer(("p008_germs_01", "many tiny rod-shaped bacteria drawn in black ink")), CHUNKS
    )

    assert verified == []
    assert "book's words" in rejected[0].reason


def test_verifier_shortens_matched_quotes_over_the_word_limit() -> None:
    long_body = " ".join(f"word{i}" for i in range(60))
    chunks = [retrieved(chunk("p010_long_01", long_body))]

    verified, _ = verify_citations(answer(("p010_long_01", long_body)), chunks)

    assert verified[0].quote == " ".join(f"word{i}" for i in range(40)) + " \u2026"
    assert quote_in(verified[0].quote, [long_body])


def test_page_is_the_page_of_the_quoted_paragraph_when_blocks_line_up() -> None:
    two_pages = chunk(
        "p008_germs_02",
        "Germs live in dust.\n\nSunlight kills many germs quickly.",
        pages=(8, 9),
        printed=["10", "11"],
        block_ids=["008-04", "009-01"],
    )
    verified, _ = verify_citations(
        answer(("p008_germs_02", "Sunlight kills many germs")), [retrieved(two_pages)]
    )

    assert verified[0].page == 9
    assert verified[0].printed_page == "11"


def test_printed_page_is_left_out_when_the_labels_cannot_tell() -> None:
    # PDF pages 8-9 but only one printed label: it belongs to page 8, not to page 9.
    two_pages = chunk(
        "p008_germs_02",
        "Germs live in dust.\n\nSunlight kills many germs quickly.",
        pages=(8, 9),
        printed=["2"],
        block_ids=["008-04", "009-01"],
    )
    verified, _ = verify_citations(
        answer(("p008_germs_02", "Sunlight kills many germs")), [retrieved(two_pages)]
    )

    assert verified[0].page == 9
    assert verified[0].printed_page is None


def test_one_page_chunk_with_two_printed_labels_gives_both() -> None:
    spread = chunk("p033_air_01", GERMS, pages=(33, 33), printed=["45", "46"])
    verified, _ = verify_citations(
        answer(("p033_air_01", "keeping germs out of our bodies")), [retrieved(spread)]
    )

    assert verified[0].printed_page == "45-46"


def test_page_falls_back_to_the_first_page_of_the_chunk() -> None:
    verified, _ = verify_citations(answer(("p008_germs_01", "How we fight germs")), CHUNKS)

    assert verified[0].page == 8


# --------------------------------------------------------------------------- generator


def test_good_answer_is_returned_after_one_call() -> None:
    model = ScriptedModel(answer(("p008_germs_01", "keeping germs out of our bodies")))

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert result.outcome == "answered"
    assert len(result.citations) == 1
    assert len(model.calls) == 1


def test_partly_bad_citations_are_dropped_without_a_retry() -> None:
    model = ScriptedModel(
        answer(
            ("p008_germs_01", "keeping germs out of our bodies"),
            ("p999_made-up_01", "anything"),
        )
    )

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert [c.quote for c in result.citations] == ["keeping germs out of our bodies"]
    assert len(model.calls) == 1


def test_retries_once_with_the_failed_citations_then_succeeds() -> None:
    model = ScriptedModel(
        answer(("p008_germs_01", "keep germs away from our bodies")),
        answer(("p008_germs_01", "keeping germs out of our bodies")),
    )

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert result.outcome == "answered"
    assert result.attempts == 2
    feedback = model.calls[1][2]
    assert feedback is not None and "keep germs away from our bodies" in feedback


def test_falls_back_when_the_retry_also_fails() -> None:
    model = ScriptedModel(
        answer(("p008_germs_01", "keep germs away from our bodies")),
        answer(("p999_made-up_01", "keeping germs out of our bodies")),
    )

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert result.outcome == "fallback"
    assert result.answer.answer == FALLBACK_ANSWER
    assert result.citations == []
    assert len(model.calls) == 2


def test_answer_without_any_citation_is_retried() -> None:
    model = ScriptedModel(answer(), answer(("p008_germs_01", "keeping germs out of our bodies")))

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert result.outcome == "answered"
    assert len(model.calls) == 2


def test_unanswerable_answer_carries_no_citations() -> None:
    model = ScriptedModel(
        answer(("p008_germs_01", "keeping germs out of our bodies"), answerable=False)
    )

    result = AnswerGenerator(model).generate("What about COVID-19?", CHUNKS)

    assert result.outcome == "not_covered"
    assert result.citations == []
    assert result.answer.citations == []
    assert len(model.calls) == 1


def test_refusal_gives_the_fallback_answer() -> None:
    model = ScriptedModel(None)

    result = AnswerGenerator(model).generate("How do we fight germs?", CHUNKS)

    assert result.outcome == "fallback"
    assert result.citations == []


def test_no_excerpts_means_no_model_call() -> None:
    model = ScriptedModel()

    result = AnswerGenerator(model).generate("What about COVID-19?", [])

    assert result.outcome == "not_covered"
    assert model.calls == []


def test_unparseable_model_output_gives_the_fallback_not_an_error() -> None:
    from pydantic import ValidationError

    from answer_engine.generate import ClaudeAnswerModel, GeneratedAnswer
    from core.prompts import Prompt

    def broken(**_: object) -> None:
        GeneratedAnswer.model_validate_json('{"answer": "cut off')  # raises ValidationError

    class Client:
        class beta:
            class messages:
                parse = staticmethod(broken)
                stream = staticmethod(broken)

    model = ClaudeAnswerModel("m", Prompt("answer.v1", "rules"), Client())  # type: ignore[arg-type]
    assert model.generate("q", "ctx") is None
    assert model.stream("q", "ctx", None, lambda _: None) is None
    assert issubclass(ValidationError, ValueError)
