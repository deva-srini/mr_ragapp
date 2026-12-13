from pathlib import Path

import pytest
from pydantic import ValidationError

from core.config import Settings, load_settings


def write_config(dir_: Path, name: str, body: str) -> None:
    (dir_ / name).write_text(body)


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    write_config(
        tmp_path,
        "default.yaml",
        """
env: dev
models:
  answer: claude-sonnet-5-5
  guard: claude-haiku-4-5-20251001
retrieval:
  top_k: 20
  final_k: 6
""",
    )
    return tmp_path


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("ENV", "ANTHROPIC_API_KEY", "COHERE_API_KEY", "RETRIEVAL__TOP_K"):
        monkeypatch.delenv(var, raising=False)


def test_loads_values_from_default_yaml(config_dir: Path) -> None:
    settings = load_settings(config_dir=config_dir, env_file=None)

    assert settings.env == "dev"
    assert settings.models.answer == "claude-sonnet-5-5"
    assert settings.retrieval.top_k == 20


def test_environment_yaml_overrides_default(config_dir: Path) -> None:
    write_config(config_dir, "prod.yaml", "env: prod\nretrieval:\n  final_k: 4\n")

    settings = load_settings(config_dir=config_dir, env_file=None, env="prod")

    assert settings.env == "prod"
    assert settings.retrieval.final_k == 4
    assert settings.retrieval.top_k == 20  # untouched keys keep the default


def test_env_vars_override_yaml(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RETRIEVAL__TOP_K", "40")

    settings = load_settings(config_dir=config_dir, env_file=None)

    assert settings.retrieval.top_k == 40


def test_api_keys_come_from_env_and_are_masked(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-123")

    settings = load_settings(config_dir=config_dir, env_file=None)

    assert settings.anthropic_api_key is not None
    assert settings.anthropic_api_key.get_secret_value() == "sk-test-123"
    assert "sk-test-123" not in repr(settings)


def test_api_keys_in_env_file_are_read(config_dir: Path, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("COHERE_API_KEY=co-test-456\n")

    settings = load_settings(config_dir=config_dir, env_file=env_file)

    assert settings.cohere_api_key is not None
    assert settings.cohere_api_key.get_secret_value() == "co-test-456"


def test_unknown_env_name_is_rejected(config_dir: Path) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"env": "staging"})
