"""Claude calls made during ingestion: figure descriptions and chunk metadata."""

import base64
import hashlib

import anthropic
from anthropic.types.beta import BetaContentBlockParam
from pydantic import BaseModel

from core.llm import FALLBACK_BETA
from core.models import Chunk
from core.prompts import Prompt
from core.storage.object_store import ObjectStore
from ingestion.enrich import ChunkMetadata
from ingestion.figures import FigureDescription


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


class ChunkContext(BaseModel):
    context: str  # one or two sentences


class ClaudeContextWriter:
    """Context lines for the `section_ctx` strategy, cached by section, passage, prompt and
    model. The section text is marked for prompt caching: a section's passages share it."""

    def __init__(
        self, model: str, prompt: Prompt, store: ObjectStore, client: anthropic.Anthropic
    ) -> None:
        self.model, self.prompt, self.store, self.client = model, prompt, store, client

    def __call__(self, section: str, chunk: Chunk) -> str:
        digest = hashlib.sha256(
            "\n".join([self.prompt.name, self.model, section, chunk.body]).encode()
        ).hexdigest()[:32]
        key = f"cache/chunk_context/{digest}.json"
        if self.store.exists(key):
            return ChunkContext.model_validate_json(self.store.get_bytes(key)).context
        response = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=400,
            system=self.prompt.text,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": f"<section>\n{section}\n</section>",
                            "cache_control": {"type": "ephemeral"},
                        },
                        {"type": "text", "text": f"<passage>\n{chunk.body}\n</passage>"},
                    ],
                }
            ],
            output_format=ChunkContext,
            output_config={"effort": "low"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            return ""  # no context line rather than an invented one
        context = response.parsed_output.context.strip()
        self.store.put_bytes(key, ChunkContext(context=context).model_dump_json().encode())
        return context
