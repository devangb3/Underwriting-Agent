"""OpenAI-compatible tool messages exchanged by the model and MCP host."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

type Message = dict[str, object]


class FunctionCall(BaseModel):
    name: str
    arguments: str


class ToolCall(BaseModel):
    id: str = Field(min_length=1)
    type: Literal["function"]
    function: FunctionCall


class AssistantMessage(BaseModel):
    # Preserve provider-specific reasoning details when replaying the assistant turn.
    model_config = ConfigDict(extra="allow")
    role: Literal["assistant"]
    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    cost: float | None = None


class ToolTurn(BaseModel):
    message: AssistantMessage
    model: str
    usage: Usage


class ToolModel(Protocol):
    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = ...,
    ) -> ToolTurn: ...
