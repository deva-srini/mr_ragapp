"""Application settings.

Precedence, highest first: environment variables, `.env`, `config/<env>.yaml`,
`config/default.yaml`.
API keys only ever come from the environment or `.env`, never from YAML.
"""

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

Env = Literal["dev", "test", "prod"]

DEFAULT_CONFIG_DIR = Path(os.environ.get("RAGAPP_CONFIG_DIR", "config"))


class ModelSettings(BaseModel):
    answer: str = "claude-sonnet-5-5"
    metadata: str = "claude-sonnet-5-5"
    figure: str = "claude-sonnet-5-5"
    guard: str = "claude-haiku-4-5-20251001"
    rewrite: str = "claude-haiku-4-5-20251001"
    judge: str = "claude-opus-5-5"
    embed: str = "embed-v4.0"
    rerank: str = "rerank-v3.5"


class RetrievalSettings(BaseModel):
    """Spec §6.4; values chosen in experiment E2 (docs/experiments/)."""

    search: Literal["dense", "weighted"] = "weighted"  # vector only, or vector + BM25
    dense_weight: float = 0.7  # weighted: share of the vector score
    fusion_depth: int = 100  # each list is normalised over its own top N
    top_k: int = 20  # candidates sent to the reranker
    final_k: int = 8
    # Multi-part questions: rerank against the question and each sub-query, keeping each
    # candidate's best score, so evidence for every part can reach the top `final_k`.
    rerank_each_query: bool = False


class LimitSettings(BaseModel):
    requests_per_minute: int = 20
    requests_per_day: int = 200
    daily_spend_usd: float = 5.0
    max_body_bytes: int = 4096
    # USD per million (input, output) tokens, for the spend cap. Assumed list prices; check them
    # against the current price list before relying on the cap.
    prices: dict[str, tuple[float, float]] = {
        "claude-sonnet-5-5": (3.0, 15.0),
        "claude-haiku-4-5-20251001": (1.0, 5.0),
        "claude-opus-5-5": (5.0, 25.0),
    }
    cohere_usd_per_request: float = 0.003  # query embeddings + one rerank, estimated


class GuardrailSettings(BaseModel):
    """Input and output guardrails (spec §6.2, §6.8)."""

    max_input_chars: int = 1000
    max_answer_chars: int = 4000
    input_timeout_s: float = 2.0  # classifier fails open after this
    output_timeout_s: float = 2.0


class RewriteSettings(BaseModel):
    """Query understanding (spec §6.3)."""

    timeout_s: float = 2.5  # falls back to the raw query after this (1.5 s was too tight, T12)
    history_turns: int = 4  # a turn is one user message and the reply to it


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_nested_delimiter="__", extra="ignore")

    env: Env = "dev"
    data_dir: Path = Path("data")
    storage_backend: Literal["local", "tigris"] = "local"
    bucket_name: str | None = None
    models: ModelSettings = ModelSettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    limits: LimitSettings = LimitSettings()
    guardrails: GuardrailSettings = GuardrailSettings()
    rewrite: RewriteSettings = RewriteSettings()

    anthropic_api_key: SecretStr | None = None
    cohere_api_key: SecretStr | None = None
    admin_token: SecretStr | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # YAML values arrive as init kwargs (see load_settings), so init goes last: lowest priority.
        return env_settings, dotenv_settings, init_settings


def load_settings(
    config_dir: Path = DEFAULT_CONFIG_DIR,
    env_file: Path | None = Path(".env"),
    env: Env | None = None,
) -> Settings:
    """Merge the YAML config for `env` under environment variables and `.env`."""
    values = _read_yaml(config_dir / "default.yaml")
    env_name = env or os.environ.get("ENV") or values.get("env") or "dev"
    values = _deep_merge(values, _read_yaml(config_dir / f"{env_name}.yaml"))
    values["env"] = env_name
    return Settings(_env_file=env_file, **values)  # pyright: ignore[reportCallIssue]


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text()) or {}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
