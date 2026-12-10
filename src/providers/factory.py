"""Provider factory resolving ToolModel adapters by name or environment."""

import os
from collections.abc import Callable, Mapping

from src.models.language_model import ModelError
from src.models.tool_chat import ToolModel
from src.providers.bedrock import Bedrock
from src.providers.fallback import FallbackToolModel
from src.providers.ollama import Ollama
from src.providers.openrouter import OpenRouter

DEFAULT_PROVIDER = "openrouter"
FALLBACK_MAX_TOKENS = 8192


class ProviderError(ModelError):
    """Requested model provider is unknown or misconfigured."""


def bedrock_from_env() -> ToolModel:
    """Bedrock adapter, wrapped with a fallback when BEDROCK_FALLBACK_MODEL_ID is set.

    BEDROCK_FALLBACK_REASONING_EFFORT, when set, is sent to the fallback model as
    the reasoning_effort request field.
    """
    primary = Bedrock.from_env()
    fallback_model = os.getenv("BEDROCK_FALLBACK_MODEL_ID", "").strip()
    if not fallback_model:
        return primary
    if fallback_model == primary.model:
        raise ProviderError(
            "BEDROCK_FALLBACK_MODEL_ID must differ from BEDROCK_MODEL_ID."
        )
    effort = os.getenv("BEDROCK_FALLBACK_REASONING_EFFORT", "").strip()
    fallback = Bedrock(
        model=fallback_model,
        region=primary.region,
        max_tokens=FALLBACK_MAX_TOKENS,
        request_fields={"reasoning_effort": effort} if effort else None,
    )
    return FallbackToolModel(primary, fallback)


PROVIDERS: Mapping[str, Callable[[], ToolModel]] = {
    "bedrock": bedrock_from_env,
    "ollama": Ollama.from_env,
    "openrouter": OpenRouter.from_env,
}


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
