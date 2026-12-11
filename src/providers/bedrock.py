"""Amazon Bedrock Converse adapter implementing the ToolModel protocol."""

import json
import os
from collections.abc import Mapping
from typing import Protocol, Self

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from src.models.language_model import ModelError
from src.models.tool_chat import (
    AssistantMessage,
    FunctionCall,
    Message,
    ToolCall,
    ToolTurn,
    Usage,
)
from src.observability import model_span
from src.providers.structured_output import schema_instruction, strip_json_fence

DEFAULT_MODEL = "us.openai.gpt-6.2-sol"
DEFAULT_REGION = "us-east-1"
MAX_TOKENS = 2048


class BedrockError(ModelError):
    """Amazon Bedrock configuration, request, or response failure."""


class ConverseClient(Protocol):
    """Minimal subset of boto3 bedrock-runtime used by this adapter."""

    def converse(self, **kwargs: object) -> Mapping[str, object]: ...


class Bedrock:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        region: str = DEFAULT_REGION,
        *,
        client: ConverseClient | None = None,
        max_tokens: int = MAX_TOKENS,
        request_fields: Mapping[str, str] | None = None,
    ) -> None:
        self._model = model.strip()
        if not self._model:
            raise BedrockError("Set BEDROCK_MODEL_ID to a non-empty Bedrock model ID.")
        self._region = region.strip()
        if not self._region:
            raise BedrockError("Set AWS_REGION to a non-empty AWS region.")
        if max_tokens < 1:
            raise BedrockError("Bedrock max_tokens must be at least 1.")
        self._max_tokens = max_tokens
        self._request_fields = dict(request_fields or {})
        self._client: ConverseClient = (
            client
            if client is not None
            else boto3.client("bedrock-runtime", region_name=self._region)
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def region(self) -> str:
        return self._region

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    @property
    def request_fields(self) -> dict[str, str]:
        return dict(self._request_fields)

    @classmethod
    def from_env(cls) -> Self:
        model = os.getenv("BEDROCK_MODEL_ID", DEFAULT_MODEL)
        region = (
            os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or DEFAULT_REGION
        )
        return cls(model=model, region=region)

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        system_blocks, converse_messages = _to_converse_messages(
            messages, final_schema, schema_name
        )
        request: dict[str, object] = {
            "modelId": self._model,
            "system": system_blocks,
            "messages": converse_messages,
            "inferenceConfig": {"maxTokens": self._max_tokens},
        }
        if self._request_fields:
            request["additionalModelRequestFields"] = dict(self._request_fields)
        if tools:
            request["toolConfig"] = _to_tool_config(tools)

        with model_span(self._model, messages) as span:
            try:
                body = self._client.converse(**request)
            except (BotoCoreError, ClientError, OSError) as error:
                raise BedrockError(
                    f"Bedrock converse request failed: {error}"
                ) from error
            turn = _parse_converse_response(body, self._model)
            if span.is_recording():
                span.set_attribute("llm.token_count.prompt", turn.usage.prompt_tokens)
                span.set_attribute(
                    "llm.token_count.completion", turn.usage.completion_tokens
                )
                span.set_attribute(
                    "llm.token_count.total",
                    turn.usage.prompt_tokens + turn.usage.completion_tokens,
                )
            return turn


def _to_converse_messages(
    messages: list[Message], final_schema: Message, schema_name: str
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    system_blocks: list[dict[str, object]] = []
    converse_messages: list[dict[str, object]] = []

    for message in messages:
        role = message.get("role")
        if role == "system":
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                system_blocks.append({"text": content})
            continue
        if role == "user":
            content = message.get("content")
            if not isinstance(content, str) or not content:
                raise BedrockError("User message content must be a non-empty string.")
            _append_message(converse_messages, "user", [{"text": content}])
            continue
        if role == "assistant":
            blocks = _assistant_blocks(message)
            _append_message(converse_messages, "assistant", blocks)
            continue
        if role == "tool":
            tool_call_id = message.get("tool_call_id")
            content = message.get("content")
            if not isinstance(tool_call_id, str) or not tool_call_id:
                raise BedrockError("Tool result message is missing tool_call_id.")
            if not isinstance(content, str):
                raise BedrockError("Tool result content must be a string.")
            block: dict[str, object] = {
                "toolResult": {
                    "toolUseId": tool_call_id,
                    "content": [{"text": content}],
                }
            }
            _append_message(converse_messages, "user", [block])
            continue
        raise BedrockError(f"Unsupported message role for Bedrock: {role!r}.")

    system_blocks.append({"text": schema_instruction(schema_name, final_schema)})
    if not converse_messages:
        raise BedrockError("Bedrock converse requires at least one user message.")
    return system_blocks, converse_messages


def _append_message(
    converse_messages: list[dict[str, object]],
    role: str,
    blocks: list[dict[str, object]],
) -> None:
    if converse_messages and converse_messages[-1]["role"] == role:
        existing = converse_messages[-1]["content"]
        if isinstance(existing, list):
            existing.extend(blocks)
            return
    converse_messages.append({"role": role, "content": list(blocks)})


def _assistant_blocks(message: Message) -> list[dict[str, object]]:
    blocks: list[dict[str, object]] = []
    content = message.get("content")
    if isinstance(content, str) and content:
        blocks.append({"text": content})
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for raw_call in tool_calls:
            if not isinstance(raw_call, dict):
                raise BedrockError("Assistant tool_call entry must be an object.")
            call_id = raw_call.get("id")
            function = raw_call.get("function")
            if not isinstance(call_id, str) or not isinstance(function, dict):
                raise BedrockError("Assistant tool_call is missing id or function.")
            name = function.get("name")
            arguments = function.get("arguments")
            if not isinstance(name, str):
                raise BedrockError("Assistant tool_call is missing function name.")
            tool_input = _decode_tool_input(arguments)
            blocks.append(
                {
                    "toolUse": {
                        "toolUseId": call_id,
                        "name": name,
                        "input": tool_input,
                    }
                }
            )
    if not blocks:
        raise BedrockError("Assistant message must contain text or tool_calls.")
    return blocks


def _decode_tool_input(arguments: object) -> dict[str, object]:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            decoded: object = json.loads(arguments)
        except ValueError as error:
            raise BedrockError(
                "Assistant tool_call arguments are invalid JSON."
            ) from error
        if isinstance(decoded, dict):
            return decoded
    raise BedrockError("Assistant tool_call arguments must decode to a JSON object.")


def _to_tool_config(tools: list[Message]) -> dict[str, object]:
    specs: list[dict[str, object]] = []
    for tool in tools:
        function = tool.get("function")
        if not isinstance(function, dict):
            raise BedrockError("Tool definition must contain a function object.")
        name = function.get("name")
        description = function.get("description")
        parameters = function.get("parameters")
        if (
            not isinstance(name, str)
            or not isinstance(description, str)
            or not isinstance(parameters, dict)
        ):
            raise BedrockError(
                "Tool definition is missing name, description, or parameters."
            )
        specs.append(
            {
                "toolSpec": {
                    "name": name,
                    "description": description,
                    "inputSchema": {"json": parameters},
                }
            }
        )
    return {"tools": specs, "toolChoice": {"auto": {}}}


def _parse_converse_response(body: object, model: str) -> ToolTurn:
    if not isinstance(body, Mapping):
        raise BedrockError("Bedrock returned a non-object response.")
    stop_reason = body.get("stopReason")
    output = body.get("output")
    usage = body.get("usage")
    if not isinstance(output, Mapping) or not isinstance(usage, Mapping):
        raise BedrockError("Bedrock response is missing output or usage.")
    raw_message = output.get("message")
    if not isinstance(raw_message, Mapping):
        raise BedrockError("Bedrock response is missing output.message.")
    content_blocks = raw_message.get("content")
    if not isinstance(content_blocks, list):
        raise BedrockError("Bedrock response message content must be a list.")

    input_tokens = usage.get("inputTokens")
    output_tokens = usage.get("outputTokens")
    if type(input_tokens) is not int or type(output_tokens) is not int:
        raise BedrockError("Bedrock response usage tokens must be integers.")

    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in content_blocks:
        if not isinstance(block, Mapping):
            continue
        text = block.get("text")
        if isinstance(text, str):
            text_parts.append(text)
        tool_use = block.get("toolUse")
        if isinstance(tool_use, Mapping):
            tool_use_id = tool_use.get("toolUseId")
            name = tool_use.get("name")
            tool_input = tool_use.get("input")
            if (
                not isinstance(tool_use_id, str)
                or not tool_use_id
                or not isinstance(name, str)
                or not isinstance(tool_input, Mapping)
            ):
                raise BedrockError("Bedrock toolUse block is malformed.")
            tool_calls.append(
                ToolCall(
                    id=tool_use_id,
                    type="function",
                    function=FunctionCall(
                        name=name, arguments=json.dumps(dict(tool_input))
                    ),
                )
            )

    expected_stop = "tool_use" if tool_calls else "end_turn"
    if stop_reason != expected_stop:
        raise BedrockError(
            f"Bedrock returned unexpected stopReason {stop_reason!r} "
            f"(expected {expected_stop!r})."
        )

    joined_text = "".join(text_parts)
    cleaned_text = strip_json_fence(joined_text) if not tool_calls else joined_text
    if not tool_calls and not cleaned_text:
        raise BedrockError("Bedrock returned an empty final response.")

    return ToolTurn(
        message=AssistantMessage(
            role="assistant",
            content=cleaned_text or None,
            tool_calls=tool_calls,
        ),
        model=model,
        usage=Usage(prompt_tokens=input_tokens, completion_tokens=output_tokens),
    )
