"""Let the model investigate through MCP tools until it submits a supported report."""

import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

from src.agents.enrichment.investigation import Investigation
from src.agents.enrichment.models import Report, Summary
from src.agents.enrichment.sources import ResearchError
from src.models.domain import Application
from src.models.tool_chat import Message, ToolModel, ToolTurn
from src.observability import observed, record_value, tool_span
from src.providers.evidence_mcp import ToolArgumentError, evidence_client
from src.providers.openrouter import OpenRouterError

PROMPT = Path(__file__).parent / "prompts" / "research.txt"


def _turn(
    model: ToolModel,
    messages: list[Message],
    tools: list[Message],
) -> ToolTurn:
    for attempt in range(2):
        try:
            return model.tool_turn(messages, tools, Summary.model_json_schema())
        except (OpenRouterError, TimeoutError):
            if attempt:
                raise
    raise AssertionError("Retry loop ended without a response")


def _investigate(
    case: Investigation, model: ToolModel, messages: list[Message]
) -> Report:
    tools = case.client.tools()
    calls = 0
    rejected_report = False
    MAX_STEPS = 24
    for _ in range(MAX_STEPS):
        message = _turn(model, messages, tools).message
        messages.append(message.model_dump(exclude_unset=True))
        if not message.tool_calls:
            try:
                return case.finish(message.content or "")
            except ValueError as error:
                if rejected_report:
                    raise ResearchError(
                        "Research summary could not be validated against the records."
                    ) from error
                rejected_report = True
                messages.append({"role": "user", "content": str(error)})
                continue
        rejected_report = False
        calls += len(message.tool_calls)
        if calls > 64:
            raise ResearchError("Research tool call limit exceeded.")
        for call in message.tool_calls:
            try:
                with tool_span(call) as span:
                    result = case.execute(call)
                    record_value(span, "output", result)
            except (json.JSONDecodeError, ToolArgumentError) as error:
                result = {"error": str(error)}
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)}
            )
    raise ResearchError("Research turn limit reached without a validated report.")


@observed("enrichment", "AGENT", "application", "cutoff", "repair_status")
def research(
    application: Application,
    cutoff: date,
    model: ToolModel,
    *,
    repair_status: str | None = None,
) -> Report:
    request = {
        "application": asdict(application),
        "repair_status": repair_status,
        "as_of": cutoff,
    }
    messages: list[Message] = [
        {"role": "system", "content": PROMPT.read_text()},
        {"role": "user", "content": json.dumps(request, default=str)},
    ]
    with evidence_client() as client:
        return _investigate(
            Investigation(application, cutoff, client),
            model,
            messages,
        )
