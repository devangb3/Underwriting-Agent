from dataclasses import dataclass
from typing import Protocol

from src.models.schemas import JsonObject, LlmResponse


class ModelError(RuntimeError):
    """Language model provider configuration, request, or response failure."""


@dataclass(frozen=True)
class Completion:
    content: str
    model: str
    provider: str | None
    prompt_tokens: int
    completion_tokens: int
    cost: float | None


@dataclass(frozen=True)
class ModelDocument:
    filename: str
    media_type: str
    content: bytes


class TextModel(Protocol):
    def complete_text(self, *, instructions: str, text: str) -> Completion: ...


class StructuredModel(Protocol):
    def complete(
        self,
        *,
        instructions: str,
        text: str,
        response_model: type[LlmResponse],
        response_schema: JsonObject | None = None,
    ) -> Completion: ...
