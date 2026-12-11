"""ToolModel that retries a failed turn on a second model."""

import sys
from collections.abc import Callable

from src.models.language_model import ModelError
from src.models.tool_chat import Message, ToolModel, ToolTurn

type ModelFailure = ModelError | TimeoutError


def report_to_stderr(error: ModelFailure) -> None:
    print(
        f"Primary model failed ({error}). Retrying the turn on the fallback model.",
        file=sys.stderr,
    )


class FallbackToolModel:
    """Send each turn to the primary model, and to the fallback if it fails."""

    def __init__(
        self,
        primary: ToolModel,
        fallback: ToolModel,
        *,
        on_fallback: Callable[[ModelFailure], None] = report_to_stderr,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._on_fallback = on_fallback

    @property
    def primary(self) -> ToolModel:
        return self._primary

    @property
    def fallback(self) -> ToolModel:
        return self._fallback

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        try:
            return self._primary.tool_turn(messages, tools, final_schema, schema_name)
        except (ModelError, TimeoutError) as error:
            self._on_fallback(error)
        return self._fallback.tool_turn(messages, tools, final_schema, schema_name)
