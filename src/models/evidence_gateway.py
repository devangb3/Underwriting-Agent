"""Protocol and domain errors for evidence retrieval backends."""

from typing import Protocol


class EvidenceError(RuntimeError):
    """Evidence backend configuration, transport, or response failure."""


class ToolArgumentError(EvidenceError):
    """Invalid or out-of-scope evidence tool call arguments."""


class EvidenceGateway(Protocol):
    def tools(self) -> list[dict[str, object]]: ...

    def call(self, tool: str, arguments: dict[str, object]) -> dict[str, object]: ...
