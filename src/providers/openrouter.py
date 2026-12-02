import json
import os
from http.client import HTTPException
from typing import Self
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.models.language_model import Completion

CHAT_COMPLETIONS_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-6.1-terra"
REQUEST_TIMEOUT = 30


class OpenRouterError(RuntimeError):
    """OpenRouter configuration, request, or response failure."""


class OpenRouter:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        self._api_key = api_key.strip()
        if not self._api_key:
            raise OpenRouterError("Set OPENROUTER_API_KEY to run the demo.")
        self._model = model.strip() or DEFAULT_MODEL

    @classmethod
    def from_env(cls) -> Self:
        return cls(
            os.getenv("OPENROUTER_API_KEY", ""), os.getenv("OPENROUTER_MODEL", "")
        )

    def complete(
        self,
        *,
        instructions: str,
        text: str,
        schema_name: str,
        schema: dict[str, object],
    ) -> Completion:
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": text},
            ],
            "max_completion_tokens": 1024,
            "provider": {"require_parameters": True, "ignore": ["azure"]},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
        }
        request = Request(
            CHAT_COMPLETIONS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_unredirected_header("Authorization", f"Bearer {self._api_key}")
        try:
            with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                body: object = json.load(response)
        except HTTPError as error:
            raise OpenRouterError(f"OpenRouter returned HTTP {error.code}.") from error
        except (OSError, HTTPException) as error:
            raise OpenRouterError(
                "Could not complete the OpenRouter request."
            ) from error
        except ValueError as error:
            raise OpenRouterError("OpenRouter returned invalid JSON.") from error

        return _parse_completion(body)


def _parse_completion(body: object) -> Completion:
    match body:
        case {
            "model": str(model),
            "choices": [
                {"finish_reason": "stop", "message": {"content": str(content)}}
            ],
            "usage": {
                "prompt_tokens": int(prompt),
                "completion_tokens": int(generated),
            } as usage,
        } if content.strip() and type(prompt) is int and type(generated) is int:
            provider = body.get("provider")
            cost = usage.get("cost")
            return Completion(
                content,
                model,
                provider if isinstance(provider, str) else None,
                prompt,
                generated,
                float(cost)
                if isinstance(cost, int | float) and not isinstance(cost, bool)
                else None,
            )
        case _:
            raise OpenRouterError(
                "OpenRouter returned an incomplete or unsuccessful reply."
            )
