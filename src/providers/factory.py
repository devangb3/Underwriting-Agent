"""Provider factory resolving ToolModel adapters by name or environment."""

import os
from collections.abc import Callable, Mapping

from src.models.language_model import ModelError
from src.models.tool_chat import ToolModel
from src.providers.bedrock import Bedrock
from src.providers.ollama import Ollama
from src.providers.openrouter import OpenRouter

DEFAULT_PROVIDER = "openrouter"

PROVIDERS: Mapping[str, Callable[[], ToolModel]] = {
    "bedrock": Bedrock.from_env,
    "ollama": Ollama.from_env,
    "openrouter": OpenRouter.from_env,
}


class ProviderError(ModelError):
    """Requested model provider is unknown."""


def create_tool_model(
    provider: str | None = None,
    *,
    registry: Mapping[str, Callable[[], ToolModel]] = PROVIDERS,
) -> ToolModel:
    """Instantiate the selected ToolModel adapter."""
    raw = (
        provider
        if provider is not None
        else os.getenv("MODEL_PROVIDER", DEFAULT_PROVIDER)
    )
    name = raw.strip().lower() or DEFAULT_PROVIDER
    try:
        builder = registry[name]
    except KeyError as error:
        supported = ", ".join(sorted(registry))
        raise ProviderError(
            f"Unknown model provider {name!r}. Choose one of: {supported}."
        ) from error
    return builder()
