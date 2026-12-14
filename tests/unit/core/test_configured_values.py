"""Values that used to be written into the code now come from configuration (hardcoded-values
scan, 2026-12-14): each test changes the setting and checks the behaviour follows."""

from pathlib import Path

from answer_engine.generate import (
    AnswerGenerator,
    Citation,
    GeneratedAnswer,
    verify_citations,
)
from answer_engine.pipeline import confidence
from answer_engine.retrieve import RetrievedChunk
from answer_engine.rewrite import ClaudeQueryRewriter
from core.config import (
    ConfidenceSettings,
    GenerationSettings,
    RewriteSettings,
    Settings,
    load_settings,
)
from core.models import Chunk
from evaluation.checks import MustNotRules, load_must_not_rules

BODY = (
    "There are three principal ways by which we fight disease germs: first, by keeping our "
    "bodies so well and strong that germs cannot live in them."
)
CHUNK = RetrievedChunk(
    Chunk(
        chunk_id="p008_x",
        doc_id="book",
        doc_version="v",
        strategy="section",
        chunk_type="text",
        body=BODY,
        pdf_page_start=8,
        pdf_page_end=8,
        printed_pages=[],
        section_kind="chapter",
        heading_path="Chapter 1",
        content_hash="h",
    ),
    "v1",
    0.2,
    0.9,
)


def draft(quote: str) -> GeneratedAnswer:
    return GeneratedAnswer(
        answer="Three ways.", citations=[Citation(chunk_id="p008_x", quote=quote)], answerable=True
    )


def test_new_sections_load_from_the_default_config() -> None:
    settings = load_settings(env_file=None)
    assert settings.generation.max_quote_words == 40 and settings.generation.effort == "low"
    assert settings.confidence.high_at == 0.75
    assert settings.index_poll_seconds == 60


def test_database_paths_live_in_one_place(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    assert settings.app_db == tmp_path / "app.db"
    assert settings.ingestion_db == tmp_path / "ingestion.db"
    assert settings.evaluation_db == tmp_path / "evaluation.db"


def test_quote_limits_follow_the_generation_settings() -> None:
    long_quote = BODY.split(":")[0] + ": first, by keeping our bodies"
    verified, _ = verify_citations(draft(long_quote), [CHUNK], min_words=3, max_words=5)
    assert verified[0].quote.endswith("…") and len(verified[0].quote.split()) == 6

    _, rejected = verify_citations(draft("three principal ways"), [CHUNK], min_words=4)
    assert rejected  # a 3-word quote is too short when the minimum is 4

    generator = AnswerGenerator(model=None, settings=GenerationSettings(max_attempts=3))  # type: ignore[arg-type]
    assert generator.max_attempts == 3


def test_confidence_weights_and_cut_offs_follow_the_settings() -> None:
    from answer_engine.generate import GenerationResult, VerifiedCitation

    result = GenerationResult(
        draft("x"),
        [VerifiedCitation("p008_x", "x", 8, None, 0.6)],
        "answered",
        1,
        proposed=1,
    )
    default = confidence(result)
    assert (default.score, default.label) == (0.84, "high")
    strict = confidence(result, ConfidenceSettings(high_at=0.9))
    assert strict.label == "medium"
    relevance_only = confidence(
        result, ConfidenceSettings(relevance_weight=1.0, verified_weight=0, first_try_weight=0)
    )
    assert relevance_only.score == 0.6


def test_rewrite_defaults_match_the_settings() -> None:
    rewriter = ClaudeQueryRewriter("m", prompt=None, client=None)  # type: ignore[arg-type]
    assert rewriter.timeout_s == RewriteSettings().timeout_s == 2.5


def test_must_not_rules_come_from_the_eval_config() -> None:
    rules = load_must_not_rules()
    assert "covid" in rules.outside_terms and "1910" in rules.allowed_numbers
    assert MustNotRules().outside_terms == []  # nothing book-specific in the code
