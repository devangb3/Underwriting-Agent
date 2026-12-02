from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Completion:
    content: str
    model: str
    provider: str | None
    prompt_tokens: int
    completion_tokens: int
    cost: float | None


class StructuredModel(Protocol):
    def complete(
        self,
        *,
        instructions: str,
        text: str,
        schema_name: str,
        schema: dict[str, object],
    ) -> Completion: ...
