"""Claude calls made during ingestion: figure descriptions and chunk metadata."""

import base64

import anthropic
from anthropic.types.beta import BetaContentBlockParam

from core.config import Settings
from core.models import Chunk
from core.prompts import Prompt
from ingestion.enrich import ChunkMetadata
from ingestion.figures import FigureDescription

# Server-side refusal fallback: if a safety classifier declines, the API retries on a fallback
# model inside the same call instead of failing the ingestion run.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def client_from_settings(settings: Settings) -> anthropic.Anthropic:
    key = settings.anthropic_api_key
    return anthropic.Anthropic(api_key=key.get_secret_value() if key else None)


class ClaudeFigureDescriber:
    def __init__(self, model: str, prompt: Prompt, client: anthropic.Anthropic | None = None):
        self.model = model
        self.prompt = prompt
        self.client = client or anthropic.Anthropic()

    def describe(self, images: list[bytes], caption: str, context: str) -> FigureDescription:
        content: list[BetaContentBlockParam] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.standard_b64encode(image).decode(),
                },
            }
            for image in images
        ]
        paragraph = context or "(none)"
        content.append(
            {
                "type": "text",
                "text": f"Caption: {caption}\n\nClosest paragraph of the book:\n{paragraph}",
            }
        )
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=2000,
            system=self.prompt.text,
            messages=[{"role": "user", "content": content}],
            output_format=FigureDescription,
            output_config={"effort": "low"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            # Never invent a description: fall back to the printed caption.
            return FigureDescription(description=caption, visible_elements=[])
        return response.parsed_output


class ClaudeChunkEnricher:
    def __init__(self, model: str, prompt: Prompt, client: anthropic.Anthropic | None = None):
        self.model = model
        self.prompt = prompt
        self.client = client or anthropic.Anthropic()

    def enrich(self, chunk: Chunk) -> ChunkMetadata:
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=2000,
            system=self.prompt.text,
            messages=[{"role": "user", "content": chunk.text}],
            output_format=ChunkMetadata,
            output_config={"effort": "low"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            return ChunkMetadata(summary="", keywords=[], questions=[])
        return response.parsed_output
