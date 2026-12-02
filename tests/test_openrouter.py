import json
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from src.agents.intake.agent import INTAKE_INSTRUCTIONS, INTAKE_SCHEMA
from src.providers.openrouter import OpenRouter, OpenRouterError
from src.views.cli import DINER_APPLICATION, main


@pytest.mark.parametrize(
    ("prompt", "restaurant", "repair", "model_override"),
    [
        (None, "Maple Diner", "2026-11-10", None),
        ("I own Cedar Bakery.", "Cedar Bakery", None, "test/model"),
    ],
)
def test_demo_calls_openrouter_and_refers_case(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prompt: str | None,
    restaurant: str,
    repair: str | None,
    model_override: str | None,
) -> None:
    model = model_override or "openai/gpt-6.1-terra"
    sent: list[tuple[str, str, str | None, object]] = []

    def send(request: Request, *, timeout: float) -> BytesIO:
        data = request.data
        if not isinstance(data, bytes):
            raise RuntimeError("Expected a request body")
        sent.append(
            (
                request.full_url,
                request.get_method(),
                request.get_header("Authorization"),
                json.loads(data),
            )
        )
        content = json.dumps({"restaurant": restaurant, "reported_repair": repair})
        response = json.dumps(
            {
                "model": model,
                "provider": "OpenAI",
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {
                    "prompt_tokens": 130,
                    "completion_tokens": 53,
                    "cost": 0.000395,
                },
            }
        )
        return BytesIO(response.encode("utf-8"))

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    if model_override is not None:
        monkeypatch.setenv("OPENROUTER_MODEL", model_override)
    argv = ["underwriting"] if prompt is None else ["underwriting", "--prompt", prompt]
    monkeypatch.setattr("sys.argv", argv)
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    main()

    assert (sent, capsys.readouterr().out) == (
        [
            (
                "https://openrouter.ai/api/v1/chat/completions",
                "POST",
                "Bearer test-key",
                {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": INTAKE_INSTRUCTIONS},
                        {"role": "user", "content": prompt or DINER_APPLICATION},
                    ],
                    "max_completion_tokens": 1024,
                    "provider": {"require_parameters": True, "ignore": ["azure"]},
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "application_claims",
                            "strict": True,
                            "schema": INTAKE_SCHEMA,
                        },
                    },
                },
            )
        ],
        f"Example | {restaurant} | Refer: request dated evidence confirming suppression "
        "is operational.\n",
    )


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(OpenRouterError, match="Set OPENROUTER_API_KEY"):
        OpenRouter.from_env()


def test_client_reports_http_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def send(request: Request, *, timeout: float) -> BytesIO:
        raise HTTPError(request.full_url, 429, "Too Many Requests", Message(), None)

    model = OpenRouter("test-key")
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError, match="HTTP 429"):
        model.complete(
            instructions="Extract claims", text="Diner", schema_name="claims", schema={}
        )


def test_client_rejects_truncated_model_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    def send(request: Request, *, timeout: float) -> BytesIO:
        return BytesIO(
            b'{"model":"test/model","choices":[{"finish_reason":"length",'
            b'"message":{"content":"partial response"}}],'
            b'"usage":{"prompt_tokens":130,"completion_tokens":1024}}'
        )

    model = OpenRouter("test-key", "test/model")
    monkeypatch.setattr("src.providers.openrouter.urlopen", send)

    with pytest.raises(OpenRouterError, match="incomplete or unsuccessful"):
        model.complete(
            instructions="Extract claims", text="Diner", schema_name="claims", schema={}
        )
