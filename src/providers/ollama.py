"""Local Ollama chat adapter implementing the ToolModel protocol."""

import json
import os
from http.client import HTTPException
from typing import Protocol, Self
from urllib.error import HTTPError
from urllib.request import Request, urlopen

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

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "llama3.1:8b"
DEFAULT_TIMEOUT = 120.0


class OllamaError(ModelError):
    """Ollama configuration, request, or response failure."""


class OllamaTransport(Protocol):
    """Minimal HTTP POST JSON boundary for Ollama requests."""

    def post_json(
        self, url: str, payload: dict[str, object], timeout: float
    ) -> object: ...


class _UrllibOllamaTransport:
    def post_json(self, url: str, payload: dict[str, object], timeout: float) -> object:
        request = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            raise OllamaError(f"Ollama returned HTTP {error.code}.") from error
        except (OSError, HTTPException) as error:
            raise OllamaError("Could not complete the Ollama request.") from error
        except ValueError as error:
            raise OllamaError("Ollama returned invalid JSON.") from error


class Ollama:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        *,
        transport: OllamaTransport | None = None,
    ) -> None:
        self._model = model.strip()
        if not self._model:
            raise OllamaError("Set OLLAMA_MODEL to a non-empty Ollama model name.")
        self._base_url = base_url.strip().rstrip("/")
        if not self._base_url:
            raise OllamaError("Set OLLAMA_BASE_URL to a non-empty Ollama URL.")
        if timeout <= 0:
            raise OllamaError("OLLAMA_TIMEOUT must be greater than 0.")
        self._timeout = timeout
        self._transport: OllamaTransport = (
            transport if transport is not None else _UrllibOllamaTransport()
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    @classmethod
    def from_env(cls) -> Self:
        model = os.getenv("OLLAMA_MODEL", DEFAULT_MODEL)
        base_url = os.getenv("OLLAMA_BASE_URL", DEFAULT_BASE_URL)
        raw_timeout = os.getenv("OLLAMA_TIMEOUT")
        if raw_timeout is None or not raw_timeout.strip():
            timeout = DEFAULT_TIMEOUT
        else:
            try:
                timeout = float(raw_timeout)
            except ValueError as error:
                raise OllamaError("OLLAMA_TIMEOUT must be a valid number.") from error
        return cls(model=model, base_url=base_url, timeout=timeout)

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        ollama_messages = _to_ollama_messages(messages, final_schema, schema_name)
        payload: dict[str, object] = {
            "model": self._model,
            "messages": ollama_messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        url = f"{self._base_url}/api/chat"
        with model_span(self._model, messages) as span:
            body = self._transport.post_json(url, payload, self._timeout)
            turn = _parse_ollama_response(body, self._model)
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


def _to_ollama_messages(
    messages: list[Message], final_schema: Message, schema_name: str
) -> list[dict[str, object]]:
    instruction = schema_instruction(schema_name, final_schema)
    converted: list[dict[str, object]] = []
    has_system = False

    for message in messages:
        role = message.get("role")
        if role == "system":
            content = message.get("content")
            if not isinstance(content, str):
                raise OllamaError("System message content must be a string.")
            converted.append(
                {"role": "system", "content": f"{content.rstrip()}\n\n{instruction}"}
            )
            has_system = True
            continue
        if role == "assistant":
            converted.append(_convert_assistant_message(message))
            continue
        if role in {"user", "tool"}:
            content = message.get("content")
            if not isinstance(content, str):
                raise OllamaError(f"{role} message content must be a string.")
            converted.append({"role": role, "content": content})
            continue
        raise OllamaError(f"Unsupported message role for Ollama: {role!r}.")

    if not has_system:
        converted.insert(0, {"role": "system", "content": instruction})
    return converted


def _convert_assistant_message(message: Message) -> dict[str, object]:
    out: dict[str, object] = {"role": "assistant"}
    content = message.get("content")
    out["content"] = content if isinstance(content, str) else ""
    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list) and tool_calls:
        converted_calls: list[dict[str, object]] = []
        for raw_call in tool_calls:
            if not isinstance(raw_call, dict):
                raise OllamaError("Assistant tool_call entry must be an object.")
            function = raw_call.get("function")
            if not isinstance(function, dict):
                raise OllamaError("Assistant tool_call is missing function.")
            name = function.get("name")
            arguments = function.get("arguments")
            if not isinstance(name, str):
                raise OllamaError("Assistant tool_call is missing function name.")
            parsed_args = _decode_arguments(arguments)
            converted_calls.append(
                {
                    "type": "function",
                    "function": {"name": name, "arguments": parsed_args},
                }
            )
        out["tool_calls"] = converted_calls
    return out


def _decode_arguments(arguments: object) -> dict[str, object]:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            decoded: object = json.loads(arguments)
        except ValueError as error:
            raise OllamaError(
                "Assistant tool_call arguments are invalid JSON."
            ) from error
        if isinstance(decoded, dict):
            return decoded
    raise OllamaError("Assistant tool_call arguments must decode to a JSON object.")


def _parse_ollama_response(body: object, default_model: str) -> ToolTurn:
    if not isinstance(body, dict):
        raise OllamaError("Ollama returned a non-object response.")
    if body.get("done") is not True:
        raise OllamaError("Ollama returned an incomplete response.")
    raw_message = body.get("message")
    if not isinstance(raw_message, dict) or raw_message.get("role") != "assistant":
        raise OllamaError("Ollama response is missing an assistant message.")

    model = body.get("model")
    model_name = model if isinstance(model, str) and model else default_model

    prompt_tokens = body.get("prompt_eval_count", 0)
    completion_tokens = body.get("eval_count", 0)
    if type(prompt_tokens) is not int or type(completion_tokens) is not int:
        raise OllamaError("Ollama token counts must be integers.")

    tool_calls: list[ToolCall] = []
    raw_calls = raw_message.get("tool_calls")
    if raw_calls is not None:
        if not isinstance(raw_calls, list):
            raise OllamaError("Ollama tool_calls must be a list.")
        for index, raw_call in enumerate(raw_calls, start=1):
            if not isinstance(raw_call, dict):
                raise OllamaError("Ollama tool_call entry must be an object.")
            function = raw_call.get("function")
            if not isinstance(function, dict):
                raise OllamaError("Ollama tool_call is missing function.")
            name = function.get("name")
            arguments = function.get("arguments")
            if not isinstance(name, str) or not isinstance(arguments, dict):
                raise OllamaError("Ollama tool_call function is malformed.")
            raw_id = raw_call.get("id")
            call_id = (
                raw_id
                if isinstance(raw_id, str) and raw_id.strip()
                else f"ollama-call-{index}"
            )
            tool_calls.append(
                ToolCall(
                    id=call_id,
                    type="function",
                    function=FunctionCall(name=name, arguments=json.dumps(arguments)),
                )
            )

    raw_content = raw_message.get("content")
    text = raw_content if isinstance(raw_content, str) else ""
    cleaned_text = strip_json_fence(text) if not tool_calls else text
    if not tool_calls and not cleaned_text:
        raise OllamaError("Ollama returned an empty final response.")

    return ToolTurn(
        message=AssistantMessage(
            role="assistant",
            content=cleaned_text or None,
            tool_calls=tool_calls,
        ),
        model=model_name,
        usage=Usage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )
