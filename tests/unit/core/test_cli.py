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
