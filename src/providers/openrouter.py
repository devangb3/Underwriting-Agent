import json
import os
from base64 import b64encode
from collections.abc import Callable
from http.client import HTTPException
from typing import Self
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.models.language_model import Completion, ModelDocument, ModelError
from src.models.schemas import JsonObject, LlmResponse, openrouter_json_schema
from src.models.tool_chat import Message, ToolTurn
from src.observability import model_span, record_model_response
from src.retry import CaseDeadlineExceeded, case_timeout, check_deadline

CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-6.1-terra"
FALLBACK_MODEL = "google/gemini-4-neon"
REQUEST_TIMEOUT = 30


class OpenRouterError(ModelError):
    """OpenRouter configuration, request, or response failure."""


class OpenRouter:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        fallback_model: str = FALLBACK_MODEL,
    ) -> None:
        self._api_key = api_key.strip()
        if not self._api_key:
            raise OpenRouterError("Set OPENROUTER_API_KEY to use OpenRouter.")
        self._model = model.strip() or DEFAULT_MODEL
        fallback = fallback_model.strip() or FALLBACK_MODEL
        self._fallback_model = fallback if fallback != self._model else None

    @classmethod
    def from_env(cls) -> Self:
        return cls(
            os.getenv("OPENROUTER_API_KEY", ""),
            os.getenv("OPENROUTER_MODEL", ""),
            os.getenv("OPENROUTER_FALLBACK_MODEL", FALLBACK_MODEL),
        )

    def complete(
        self,
        *,
        instructions: str,
        text: str,
        response_model: type[LlmResponse],
        response_schema: JsonObject | None = None,
    ) -> Completion:
        return self._complete(
            instructions,
            text,
            response_model.openrouter_schema_name,
            response_schema or openrouter_json_schema(response_model),
        )

    def complete_document(
        self,
        *,
        instructions: str,
        text: str,
        document: ModelDocument,
        response_model: type[LlmResponse],
        response_schema: JsonObject | None = None,
    ) -> Completion:
        encoded = b64encode(document.content).decode("ascii")
        data_url = f"data:{document.media_type};base64,{encoded}"
        attachment: dict[str, object]
        if document.media_type == "application/pdf":
            attachment = {
                "type": "file",
                "file": {"filename": document.filename, "file_data": data_url},
            }
        else:
            attachment = {"type": "image_url", "image_url": {"url": data_url}}
        content: list[dict[str, object]] = [
            {"type": "text", "text": text},
            attachment,
        ]
        return self._complete(
            instructions,
            content,
            response_model.openrouter_schema_name,
            response_schema or openrouter_json_schema(response_model),
        )

    def complete_text(self, *, instructions: str, text: str) -> Completion:
        return self._complete(instructions, text)

    def _complete(
        self,
        instructions: str,
        content: str | list[dict[str, object]],
        schema_name: str | None = None,
        schema: dict[str, object] | None = None,
    ) -> Completion:
        messages: list[Message] = [
            {"role": "system", "content": instructions},
            {"role": "user", "content": content},
        ]
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "provider": {"require_parameters": True, "ignore": ["azure"]},
        }
        if self._fallback_model is not None:
            payload["models"] = [self._model, self._fallback_model]
        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            }
        return self._call_with_fallback(messages, payload, _parse_completion)

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "research_findings",
    ) -> ToolTurn:
        payload: Message = {
            "model": self._model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "provider": {"require_parameters": True, "ignore": ["azure"]},
            "max_completion_tokens": 2048,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name,
                    "strict": True,
                    "schema": final_schema,
                },
            },
        }
        if self._fallback_model is not None:
            payload["models"] = [self._model, self._fallback_model]
        return self._call_with_fallback(messages, payload, _parse_turn)

    def _call_with_fallback[T](
        self,
        messages: list[Message],
        payload: dict[str, object],
        parse: Callable[[object], T],
    ) -> T:
        responded_model: str | None = None
        try:
            with model_span(self._model, messages) as span:
                body = self._request(payload)
                if isinstance(body, dict):
                    model = body.get("model")
                    if isinstance(model, str):
                        responded_model = model
                record_model_response(span, body)
                return parse(body)
        except OpenRouterError:
            if self._fallback_model is None or responded_model == self._fallback_model:
                raise
            fallback_payload = {
                key: value for key, value in payload.items() if key != "models"
            }
            fallback_payload["model"] = self._fallback_model
            with model_span(self._fallback_model, messages) as span:
                body = self._request(fallback_payload)
                record_model_response(span, body)
                return parse(body)

    def _request(self, payload: dict[str, object]) -> object:
        request = Request(
            CHAT_COMPLETIONS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
        try:
            with urlopen(request, timeout=case_timeout(REQUEST_TIMEOUT)) as response:
                chunks = bytearray()
                while chunk := response.read1(65536):
                    check_deadline()
                    chunks.extend(chunk)
                check_deadline()
                body: object = json.loads(chunks)
        except HTTPError as error:
            raise OpenRouterError(f"OpenRouter returned HTTP {error.code}.") from error
        except CaseDeadlineExceeded:
            raise
        except (OSError, HTTPException) as error:
            raise OpenRouterError(
                "Could not complete the OpenRouter request."
            ) from error
        except ValueError as error:
            raise OpenRouterError("OpenRouter returned invalid JSON.") from error

        return body


def _parse_completion(body: object) -> Completion:
    error_message = "OpenRouter returned an incomplete or unsuccessful reply."
    if not isinstance(body, dict):
        raise OpenRouterError(error_message)

    model = body.get("model")
    usage = body.get("usage")
    if not isinstance(model, str) or not isinstance(usage, dict):
        raise OpenRouterError(error_message)
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    if type(prompt_tokens) is not int or type(completion_tokens) is not int:
        raise OpenRouterError(error_message)

    choices = body.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise OpenRouterError(error_message)
    choice = choices[0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise OpenRouterError(error_message)
    message = choice.get("message")
    if not isinstance(message, dict):
        raise OpenRouterError(error_message)
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise OpenRouterError(error_message)

    provider = body.get("provider")
    cost = usage.get("cost")
    cost_is_number = isinstance(cost, int | float) and not isinstance(cost, bool)
    return Completion(
        content,
        model,
        provider if isinstance(provider, str) else None,
        prompt_tokens,
        completion_tokens,
        float(cost) if cost_is_number else None,
    )


def _parse_turn(body: object) -> ToolTurn:
    try:
        if not isinstance(body, dict):
            raise ValueError
        (choice,) = body["choices"]
        turn = ToolTurn.model_validate({**body, "message": choice["message"]})
        expected = "tool_calls" if turn.message.tool_calls else "stop"
        if choice["finish_reason"] != expected:
            raise ValueError
        return turn
    except (ValueError, KeyError, TypeError) as error:
        raise OpenRouterError("Invalid or incomplete tool-calling response.") from error
