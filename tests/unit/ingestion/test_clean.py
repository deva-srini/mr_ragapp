from collections import Counter

import pytest

from ingestion.clean import (
    MarkerSequence,
    fix_border_characters,
    is_clutter,
    join_hyphenation,
    roman_to_int,
    split_marker,
)
from ingestion.documents.principles_of_public_health import PrinciplesOfPublicHealthPipeline
from ingestion.profile import load_profile

BOOK = load_profile("principles_of_public_health")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("[2]", ("2", "")),
        ("[Pg iii]", ("iii", "")),
        ("[57] Many boys and girls ruin their eyes", ("57", "Many boys and girls ruin their eyes")),
        ("The germ is small [3] but strong", (None, "The germ is small [3] but strong")),
        ("Plain paragraph", (None, "Plain paragraph")),
    ],
)
def test_split_marker(text: str, expected: tuple[str | None, str]) -> None:
    assert split_marker(text, BOOK.page_label) == expected


def test_marker_sequence_corrects_misreads() -> None:
    seq = MarkerSequence()

    assert seq.accept("17") == "17"
    assert seq.accept("18") == "18"
    assert seq.accept("61") == "19"  # misread [19]
    assert seq.accept("22") == "22"  # pages may skip (full-page figures)
    assert seq.accept("6") == "23"  # went backwards: misread
    assert seq.accept("iv") == "iv"  # roman front-matter labels pass through


@pytest.mark.parametrize(
    "text",
    [
        "*** START OF THE PROJECT GUTENBERG EBOOK 53974 ***",
        "*** END OF THE PROJECT GUTENBERG EBOOK 53974 ***",
        "https://www.gutenberg.org/files/53974/53974-h/53974-h.htm?utm_source=chatgpt.com",
        "40/123",
        "1/21/26, 2:50 PM",
        "The Project Gutenberg eBook of Principles of Public Health, by Thomas Tuttle.",
    ],
)
def test_page_clutter_is_detected(text: str) -> None:
    assert is_clutter(text, BOOK.clutter)


def test_body_text_is_not_clutter() -> None:
    assert not is_clutter("Milk is another important article of food.", BOOK.clutter)


def test_without_patterns_nothing_is_clutter_or_a_label() -> None:
    assert not is_clutter("40/123", [])
    assert split_marker("[57] Many boys", None) == (None, "[57] Many boys")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("FiG. 1. Looking at cells", "FIG. 1. Looking at cells"),
        ("FiGs. 30 and 31. The roller towel", "FIGS. 30 and 31. The roller towel"),
        ("FIG. 62. In Sweden", "FIG. 62. In Sweden"),
    ],
)
def test_normalise_caption(text: str, expected: str) -> None:
    pipeline = PrinciplesOfPublicHealthPipeline(BOOK, settings=object())  # type: ignore[arg-type]
    assert pipeline.normalise_caption(text) == expected


VOCAB = Counter({"disease": 40, "germ": 30, "germs": 50, "fundamental": 2, "well": 20, "known": 9})


def test_join_hyphenation_uses_the_book_vocabulary() -> None:
    assert join_hyphenation("the dis- ease spreads", VOCAB) == "the disease spreads"
    assert join_hyphenation("FUNDA- MENTAL", VOCAB) == "FUNDAMENTAL"
    assert join_hyphenation("a well- known fact", VOCAB) == "a well-known fact"
    assert join_hyphenation("no break here", VOCAB) == "no break here"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The nature of a igerm", "The nature of a germ"),
        ("|germs in milk", "germs in milk"),
        ("(1) By dirt on the cow", "(1) By dirt on the cow"),
        ("How to fight germs", "How to fight germs"),
    ],
)
def test_fix_border_characters(text: str, expected: str) -> None:
    vocab = VOCAB + Counter({"the": 99, "nature": 3, "of": 99, "a": 99, "in": 99, "milk": 9})
    assert fix_border_characters(text, vocab) == expected


@pytest.mark.parametrize(("numeral", "value"), [("I", 1), ("IV", 4), ("XIII", 13), ("XXXIII", 33)])
def test_roman_to_int(numeral: str, value: int) -> None:
    assert roman_to_int(numeral) == value


def test_split_run_together_words_in_headings() -> None:
    from ingestion.clean import split_run_together

    vocab = Counter(
        {"the": 99, "enemies": 3, "of": 99, "health": 50, "muscles": 4, "and": 99, "tendons": 2}
    )
    assert split_run_together("THE ENEMIESOF HEALTH", vocab) == "THE ENEMIES OF HEALTH"
    assert split_run_together("MUSCLESAND TENDONS", vocab) == "MUSCLES AND TENDONS"
    assert split_run_together("THE ENEMIES OF HEALTH", vocab) == "THE ENEMIES OF HEALTH"


def test_one_off_misreads_do_not_count_as_words() -> None:
    vocab = Counter({"germ": 30, "igerm": 1, "enemies": 3, "of": 99, "enemiesof": 1})
    assert fix_border_characters("igerm", vocab) == "germ"

    from ingestion.clean import split_run_together

    assert split_run_together("ENEMIESOF", vocab) == "ENEMIES OF"


def test_misread_marker_is_still_a_marker_and_gets_the_expected_number() -> None:
    assert split_marker("[s6]", BOOK.page_label) == ("s6", "")
    seq = MarkerSequence()
    seq.accept("95")
    assert seq.accept("s6") == "96"


def test_inline_markers_are_removed_and_returned() -> None:
    from ingestion.clean import extract_inline_markers

    labels, text = extract_inline_markers(
        "The walls of a barn [24] where cows are milked", BOOK.inline_page_label
    )

    assert labels == ["24"]
    assert text == "The walls of a barn where cows are milked"
    assert extract_inline_markers("no markers (1) here", BOOK.inline_page_label) == (
        [],
        "no markers (1) here",
    )


def test_hyphens_lost_at_line_breaks_are_restored_from_the_book() -> None:
    from ingestion.clean import hyphenated_compounds, restore_compound_hyphens

    compounds = hyphenated_compounds(["the cold-air pipe", "run out-of-doors", "out-of-doors all"])

    assert (
        restore_compound_hyphens("made with coldair pipes", compounds) == "made with cold-air pipes"
    )
    assert (
        restore_compound_hyphens("you are out-ofdoors you", compounds) == "you are out-of-doors you"
    )
    assert restore_compound_hyphens("the cold air", compounds) == "the cold air"
