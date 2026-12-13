"""Versioned prompt files: `prompts/<name>.v<N>.md`. The version is recorded with every output."""

import os
from dataclasses import dataclass
from pathlib import Path

PROMPTS_DIR = Path(os.environ.get("RAGAPP_PROMPTS_DIR", "prompts"))


@dataclass(frozen=True)
class Prompt:
    name: str  # e.g. "figure_description.v1"
    text: str


def load_prompt(name: str, prompts_dir: Path = PROMPTS_DIR) -> Prompt:
    return Prompt(name=name, text=(prompts_dir / f"{name}.md").read_text().strip())
