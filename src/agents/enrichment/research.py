"""Let the model investigate through MCP tools until it submits a supported report."""

import json
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from time import monotonic

from src.agents.enrichment.investigation import Investigation
from src.agents.enrichment.models import Report, Summary
from src.agents.enrichment.sources import ResearchError
from src.models.domain import Application
from src.models.tool_chat import Message, ToolModel, ToolTurn
from src.providers.evidence_mcp import ToolArgumentError, evidence_client
from src.providers.openrouter import OpenRouterError

PROMPT = Path(__file__).parent / "prompts" / "research.txt"


def _turn(
    model: ToolModel,
    messages: list[Message],
    tools: list[Message],
    trace: list[Message],
) -> ToolTurn:
    for attempt in range(2):
        start = monotonic()
        entry: Message = {
            "step": "research",
            "started_at": datetime.now(UTC).isoformat(),
            "input": list(messages),
        }
        trace.append(entry)
        try:
            turn = model.tool_turn(messages, tools, Summary.model_json_schema())
            entry.update(
                model=turn.model,
                output=turn.message.model_dump(exclude_unset=True),
                **turn.usage.model_dump(),
            )
            return turn
        except OpenRouterError as error:
            entry["error"] = str(error)
            if attempt:
                raise
        finally:
            entry["seconds"] = monotonic() - start
    raise AssertionError("Retry loop ended without a response")


def _investigate(
    case: Investigation, model: ToolModel, messages: list[Message], trace: list[Message]
) -> Report:
    tools = case.client.tools()
    calls = 0
    rejected_report = False
    MAX_STEPS = 24
    for _ in range(MAX_STEPS):
        message = _turn(model, messages, tools, trace).message
        messages.append(message.model_dump(exclude_unset=True))
        if not message.tool_calls:
            try:
                return case.finish(message.content or "", trace)
            except ValueError as error:
                trace[-1]["validation_error"] = str(error)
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
        executed: list[Message] = []
        trace[-1]["tools"] = executed
        for call in message.tool_calls:
            try:
                result = case.execute(call)
            except (json.JSONDecodeError, ToolArgumentError) as error:
                result = {"error": str(error)}
            executed.append(
                {
                    "id": call.id,
                    "name": call.function.name,
                    "arguments": call.function.arguments,
                    "result": result,
                }
            )
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)}
            )
    raise ResearchError("Research turn limit reached without a validated report.")


def research(
    application: Application,
    cutoff: date,
    model: ToolModel,
    *,
    repair_status: str | None = None,
    trace: list[Message] | None = None,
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
            trace if trace is not None else [],
        )
