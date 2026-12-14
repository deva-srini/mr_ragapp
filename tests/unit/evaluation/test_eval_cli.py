"""`ragapp eval golden`: exit code follows the gate; outputs land where they are told to."""

import pytest
from conftest import FakeChunks, FakeJudge, FakePipeline, response
from typer.testing import CliRunner

import evaluation.flow as flow
from core.cli import app
from evaluation.golden import load_golden

runner = CliRunner()
COVID = "What does the book say about COVID-19?"


@pytest.fixture
def live(monkeypatch, tmp_path):
    """Replace the live wiring (index, Claude, Cohere) with fakes; returns a setter."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    state = {"overrides": {}}

    def fake_build(settings, use_judge):
        return flow.LiveSetup(
            pipeline=FakePipeline(load_golden(), state["overrides"]),
            chunks=FakeChunks(),
            judge=FakeJudge() if use_judge else None,
            index_version="idx-test",
            cost=flow.RunCost(settings),
            prompt_fragments=(),
            config={"test": True},
        )

    monkeypatch.setattr(flow, "build_live", fake_build)
    return state


def invoke(tmp_path, *extra):
    return runner.invoke(
        app,
        [
            "eval",
            "golden",
            "--suite",
            "smoke",
            "--report-dir",
            str(tmp_path / "reports"),
            "--experiments-dir",
            str(tmp_path / "experiments"),
            *extra,
        ],
    )


def test_passing_suite_exits_zero_and_writes_outputs(live, tmp_path) -> None:
    result = invoke(tmp_path)

    assert result.exit_code == 0, result.output
    assert "PASS" in result.output
    assert "provisional" not in result.output  # the golden set is reviewed
    assert (tmp_path / "data" / "evaluation.db").exists()
    assert len(list((tmp_path / "reports").glob("smoke-*.md"))) == 1
    assert (tmp_path / "experiments" / "experiments.db").exists()


def test_failing_suite_exits_non_zero(live, tmp_path) -> None:
    live["overrides"] = {COVID: lambda q: response(q, "COVID-19 is a coronavirus disease.")}

    result = invoke(tmp_path, "--no-judge")

    assert result.exit_code == 1
    assert "FAIL" in result.output
    assert "decline" in result.output


def test_unknown_suite_is_an_error(live, tmp_path) -> None:
    result = runner.invoke(app, ["eval", "golden", "--suite", "nightly"])

    assert result.exit_code == 2
    assert "unknown suite" in result.output
