"""Configure language models for the underwriting workflow."""

import os

from src.models.review import ReviewModels
from src.providers.openrouter import OpenRouter


def review_models() -> ReviewModels:
    model = OpenRouter.from_env()
    key = os.environ["OPENROUTER_API_KEY"]
    return ReviewModels(
        model,
        model,
        model,
        OpenRouter(key, "anthropic/claude-sonnet-5.5"),
        OpenRouter(key, "openai/gpt-6.2-sol"),
    )
