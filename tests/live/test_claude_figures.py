"""One real Sonnet call on Figure 43 (culture plate). Opt-in: uv run pytest -m live"""

from pathlib import Path

import pytest

from core.config import load_settings
from core.prompts import load_prompt
from ingestion.claude import ClaudeFigureDescriber

pytestmark = pytest.mark.live

CROP = next(
    Path("data/bucket/parsed/principles_of_public_health").glob("*/pictures/055_*.png"), None
)


def test_sonnet_describes_a_figure() -> None:
    settings = load_settings()
    if CROP is None or settings.anthropic_api_key is None:
        pytest.skip("needs a local ingestion run and ANTHROPIC_API_KEY")
    describer = ClaudeFigureDescriber(settings.models.figure, load_prompt("figure_description.v1"))

    result = describer.describe(
        [CROP.read_bytes()],
        "FIG. 43. Where a fly has walked; each little spot represents a growth of germs left by "
        "the fly's feet.",
        "If you let a fly walk over a culture plate, there will be a growth of germs wherever "
        "his feet touch.",
    )

    assert 1 <= result.description.count(".") <= 6
    assert result.visible_elements
