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
    result = runner.invoke(app, ["ingest", "run", "--source", str(tmp_path / "missing.pdf")])

    assert result.exit_code != 0
