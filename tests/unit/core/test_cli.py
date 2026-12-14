from typer.testing import CliRunner

from core.cli import app

runner = CliRunner()


def test_help_lists_command_groups() -> None:
    result = runner.invoke(app, ["--help"])

    assert result.exit_code == 0
    for group in ("ingest", "eval", "config", "serve"):
        assert group in result.output


def test_config_show_masks_secrets(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-print")

    result = runner.invoke(app, ["config", "show"])

    assert result.exit_code == 0
    assert "claude-sonnet-5-5" in result.output
    assert "sk-should-not-print" not in result.output


def test_ingest_run_requires_an_existing_source(tmp_path) -> None:
    result = runner.invoke(
        app,
        ["ingest", "run", "principles_of_public_health", "--source", str(tmp_path / "x.pdf")],
    )

    assert result.exit_code != 0


def test_ingest_review_commands_are_listed() -> None:
    result = runner.invoke(app, ["ingest", "--help"])

    for command in ("run", "docs", "runs", "approve", "reject", "activate"):
        assert command in result.output


def test_no_review_is_refused_in_prod(monkeypatch, tmp_path) -> None:
    import pytest

    pytest.importorskip("docling")
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    result = runner.invoke(
        app, ["ingest", "run", "principles_of_public_health", "--source", str(pdf), "--no-review"]
    )

    assert result.exit_code != 0
    assert "review" in repr(result.exception)


def test_acceptance_questions_come_from_the_golden_set() -> None:
    from core.cli import acceptance_questions

    questions = acceptance_questions()

    assert len(questions) == 3
    assert questions[0].startswith("What are the main ways to fight disease germs")


def test_ask_needs_a_question() -> None:
    result = runner.invoke(app, ["ask"])

    assert result.exit_code != 0


# ---- interactive chat ----


class FakeChatPipeline:
    """Streams each answer in two pieces and records the history it was given."""

    def __init__(self) -> None:
        self.histories: list[list[tuple[str, str]]] = []

    def answer(self, question, history=(), memory=None, sink=None, session_id=None):
        from answer_engine.pipeline import AnswerResponse, Confidence, SupportingChunk

        self.histories.append([(t.role, t.content) for t in history])
        text = f"Answer to: {question}"
        if sink:
            sink.status("searching")
            sink.text(text[:5])
            sink.text(text[5:])
        return AnswerResponse(
            question=question,
            answer=text,
            supporting_chunks=[
                SupportingChunk(
                    chunk_id="p034_air_01_P",
                    page=34,
                    printed_page="48",
                    quote="Sleep with your windows open",
                    relevance=0.8,
                )
            ],
            answerable=True,
            confidence=Confidence(score=0.9, label="high", explanation="e"),
            uncertainty=None,
            trace_id="t",
        )


def test_chat_keeps_the_conversation_for_follow_ups(monkeypatch) -> None:
    import core.cli as cli

    pipeline = FakeChatPipeline()
    monkeypatch.setattr(cli, "_open_pipeline", lambda index_version=None: pipeline)

    result = runner.invoke(
        app,
        ["chat"],
        input="Why is fresh air important?\nAnd at night?\n/exit\n",
        env={"COLUMNS": "200"},
    )

    assert result.exit_code == 0, result.output
    assert pipeline.histories[0] == []
    assert pipeline.histories[1] == [
        ("user", "Why is fresh air important?"),
        ("assistant", "Answer to: Why is fresh air important?"),
    ]
    assert "Answer to: And at night?" in result.output
    assert "Sleep with your windows open" in result.output  # verified quotes are shown


def test_chat_new_starts_a_fresh_conversation(monkeypatch) -> None:
    import core.cli as cli

    pipeline = FakeChatPipeline()
    monkeypatch.setattr(cli, "_open_pipeline", lambda index_version=None: pipeline)

    runner.invoke(app, ["chat"], input="First?\n/new\nSecond?\n")  # ends at end of input

    assert pipeline.histories == [[], []]


# ---- eval golden: model API unavailable ----


def test_eval_prints_one_line_when_the_model_api_is_unavailable(monkeypatch) -> None:
    import anthropic
    import httpx

    import evaluation.flow as flow

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(400, request=request)
    error = anthropic.BadRequestError(
        "400",
        response=response,  # type: ignore[arg-type]
        body={"error": {"message": "Your credit balance is too low to access the Anthropic API."}},
    )

    def broken(*args, **kwargs):
        raise RuntimeError("smoke run failed") from error

    monkeypatch.setattr(flow, "run_golden", broken)
    result = runner.invoke(app, ["eval", "golden"], env={"COLUMNS": "200"})

    assert result.exit_code == 3
    lines = [line for line in result.output.splitlines() if line.strip()]
    assert lines == [
        "API unavailable: Anthropic returned 400: Your credit balance is too low to access the "
        "Anthropic API. Check the account's credit balance and API key."
    ]
