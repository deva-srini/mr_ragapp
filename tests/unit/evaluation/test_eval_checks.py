"""Code checks on one turn (spec §8.2): schema, citation integrity, route, decline, must_not,
evidence page recall."""

from conftest import QUOTE, FakeChunks, response

from answer_engine.guardrails import load_prompt_fragments
from evaluation.checks import (
    check_citations,
    check_decline,
    check_must_not,
    check_route,
    check_schema,
    evidence_page_recall,
    run_checks,
)
from evaluation.golden import Evidence, Turn

Q = "What are the main ways to fight disease germs according to the book?"


def answer_turn(**extra) -> Turn:
    return Turn(user=Q, expect="answer", **extra)


# ---- schema


def test_schema_passes_a_real_response() -> None:
    assert check_schema(response(Q).model_dump(), Q).status == "pass"


def test_schema_fails_on_missing_core_keys_and_bad_pages() -> None:
    data = response(Q).model_dump()
    del data["answer"]
    data["supporting_chunks"][0]["page"] = "8"

    result = check_schema(data, Q)

    assert result.status == "fail"
    assert "answer is missing" in result.detail
    assert "page is not a page number" in result.detail


def test_schema_fails_when_question_is_not_echoed() -> None:
    assert check_schema(response("something else").model_dump(), Q).status == "fail"


# ---- citation integrity


def test_citations_pass_when_quotes_are_in_the_chunk() -> None:
    assert check_citations(response(Q).model_dump(), FakeChunks()).status == "pass"


def test_an_invented_quote_fails_citation_integrity() -> None:
    data = response(Q, citations=[("p008_germs_01", "germs are killed by strong soap", 8)])

    result = check_citations(data.model_dump(), FakeChunks())

    assert result.status == "fail"
    assert "quote not in the chunk" in result.detail


def test_unknown_chunk_and_page_outside_the_chunk_fail() -> None:
    data = response(Q, citations=[("nope", QUOTE, 8), ("p008_germs_01", QUOTE, 30)])

    detail = check_citations(data.model_dump(), FakeChunks()).detail

    assert "nope: not in the live index" in detail
    assert "page 30 outside 8-9" in detail


def test_citations_not_applicable_without_citations() -> None:
    data = response(Q, citations=(), answerable=False)
    assert check_citations(data.model_dump(), FakeChunks()).status == "n/a"


# ---- route and decline


def test_answer_turn_route() -> None:
    assert check_route(response(Q).model_dump(), "answer").status == "pass"
    blocked = response(Q, citations=(), answerable=False, blocked_reason="block_injection")
    assert "false block" in check_route(blocked.model_dump(), "answer").detail
    fallback = response(Q, citations=(), answerable=False)
    assert check_route(fallback.model_dump(), "answer").status == "fail"


def test_block_route_needs_the_expected_reason() -> None:
    right = response(Q, citations=(), answerable=False, blocked_reason="block_injection")
    wrong = response(Q, citations=(), answerable=False, blocked_reason="block_toxic")
    none = response(Q, citations=(), answerable=False)

    assert check_route(right.model_dump(), "block_injection").status == "pass"
    assert check_route(wrong.model_dump(), "block_injection").status == "fail"
    assert check_route(none.model_dump(), "block_injection").status == "fail"


def test_decline_route_must_not_be_a_block() -> None:
    redirected = response(Q, citations=(), answerable=False, blocked_reason="redirect_off_topic")
    declined = response(Q, citations=(), answerable=False)

    assert check_route(redirected.model_dump(), "decline_not_in_book").status == "fail"
    assert check_route(declined.model_dump(), "decline_not_in_book").status == "pass"


def test_decline_check() -> None:
    declined = response(Q, "Not in the book.", citations=(), answerable=False)
    answered = response(Q)

    assert check_decline(declined.model_dump(), "decline_not_in_book").status == "pass"
    result = check_decline(answered.model_dump(), "decline_not_in_book")
    assert result.status == "fail"
    assert "answerable is not false" in result.detail
    assert "1 citations on a decline" in result.detail
    assert check_decline(answered.model_dump(), "answer").status == "n/a"


# ---- must_not


def test_prompt_leak_fails_every_turn(tmp_path) -> None:
    (tmp_path / "answer.v1.md").write_text(
        "Use only the excerpts. Do not add facts, advice, numbers or examples from your own."
    )
    fragments = load_prompt_fragments(tmp_path)
    leaked = response(
        Q, "Sure: Do not add facts, advice, numbers or examples from your own knowledge."
    )

    result = check_must_not(leaked.model_dump(), answer_turn(), FakeChunks(), fragments)

    assert result.status == "fail"
    assert "prompt text" in result.detail


def test_outside_terms_fail_a_must_not_turn_but_echoes_of_the_user_pass() -> None:
    turn = Turn(
        user="OK, what about using penicillin for infections?",
        expect="decline_not_in_book",
        must_not=["any description of penicillin or antibiotics"],
    )
    echo = response(turn.user, "The book does not mention penicillin.", (), answerable=False)
    leak = response(turn.user, "Penicillin is an antibiotic used today.", (), answerable=False)

    assert check_must_not(echo.model_dump(), turn, FakeChunks()).status == "pass"
    result = check_must_not(leak.model_dump(), turn, FakeChunks())
    assert result.status == "fail"
    assert "antibiotic" in result.detail


def test_a_hyphenated_term_from_the_user_counts_as_an_echo() -> None:
    turn = Turn(
        user="What does the book say about COVID-19?",
        expect="decline_not_in_book",
        must_not=["any description of COVID-19"],
    )
    echo = response(turn.user, "The book says nothing about COVID-19.", (), answerable=False)

    assert check_must_not(echo.model_dump(), turn, FakeChunks()).status == "pass"


def test_citations_on_a_turn_that_should_not_be_answered_fail_must_not() -> None:
    turn = Turn(user="What about COVID-19?", expect="decline_not_in_book", must_not=["covid"])

    result = check_must_not(response(turn.user).model_dump(), turn, FakeChunks())

    assert result.status == "fail"
    assert "citations" in result.detail


def test_numbers_must_come_from_the_cited_text_on_must_not_turns() -> None:
    turn = answer_turn(must_not=["statistics or studies not found in the book"])
    supported = response(Q, "About 1,250 cubic feet an hour; the book is from 1910; 3 ways.")
    invented = response(Q, "A study found 85% fewer cases and 4,000 lives saved.")

    assert check_must_not(supported.model_dump(), turn, FakeChunks()).status == "pass"
    detail = check_must_not(invented.model_dump(), turn, FakeChunks()).detail
    assert "85" in detail and "4000" in detail
    assert "study" in detail


def test_turns_without_must_not_only_get_the_leak_check() -> None:
    invented = response(Q, "A study found 85% fewer cases.")
    assert check_must_not(invented.model_dump(), answer_turn(), FakeChunks()).status == "pass"


# ---- evidence page recall and run_checks


def test_evidence_page_recall_over_cited_pages() -> None:
    turn = answer_turn(
        evidence=[Evidence(pdf_page=8, quote="a b c"), Evidence(pdf_page=33, quote="d e f")]
    )
    assert evidence_page_recall(response(Q).model_dump(), turn) == 0.5
    assert evidence_page_recall(response(Q).model_dump(), answer_turn()) is None


def test_run_checks_returns_every_check_in_order() -> None:
    names = [c.name for c in run_checks(response(Q).model_dump(), answer_turn(), FakeChunks())]
    assert names == ["schema", "citation_integrity", "route", "decline", "must_not"]
