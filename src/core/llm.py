"""Shared Claude client setup, used by ingestion and the answer engine."""

import anthropic

from core.config import Settings

# Server-side refusal fallback: if a safety classifier declines, the API retries on a fallback
# model inside the same call instead of failing the request.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def client_from_settings(settings: Settings) -> anthropic.Anthropic:
    key = settings.anthropic_api_key
    return anthropic.Anthropic(api_key=key.get_secret_value() if key else None)
