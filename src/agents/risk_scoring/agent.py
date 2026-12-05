"""Standalone evidence inspection and structured risk assessment."""

import json
from pathlib import Path

from src import config
from src.agents.risk_scoring.records import Case, ReadRequest, RecordStore
from src.agents.risk_scoring.rubric import (
    DEFAULT_RUBRIC,
    Assessment,
    Findings,
    Rubric,
    calculate,
    validate_factor_sources,
)
from src.models.language_model import ModelError
from src.models.tool_chat import Message, ToolModel
from src.observability import observed, record_value, tool_span
from src.retry import CaseDeadlineExceeded, check_deadline, wait_before_retry

PROMPT = Path(__file__).parent / "prompts" / "score.txt"
TOOL: Message = {
    "type": "function",
    "function": {
        "name": "get_records",
        "description": "Open case records by their indexed IDs.",
        "parameters": ReadRequest.model_json_schema(),
    },
}


class ScoringError(RuntimeError):
    """The case needs review after the bounded scoring attempt."""


@observed("risk_scoring", "AGENT", "case")
def score_risk(
    case: Case, model: ToolModel, *, rubric: Rubric = DEFAULT_RUBRIC
) -> Assessment:
    store = RecordStore(case)
    request = case.model_dump(mode="json", exclude={"evidence"})
    request["rubric"] = rubric.version
    request["record_index"] = store.index
    system_prompt = PROMPT.read_text()
    if rubric.instructions is not None:
        system_prompt = f"{system_prompt.rstrip()}\n\n{rubric.instructions}"
    messages: list[Message] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(request)},
    ]
    retries = 0
    for _ in range(config.MAX_SCORING_TURNS):
        check_deadline()
        try:
            message = model.tool_turn(
                messages, [TOOL], Findings.model_json_schema(), "risk_findings"
            ).message
        except CaseDeadlineExceeded:
            raise
        except (ModelError, TimeoutError) as error:
            if retries >= config.MAX_RETRIES:
                raise ScoringError("Risk scoring unavailable after retry.") from error
            wait_before_retry(retries)
            retries += 1
            continue
        messages.append(message.model_dump(exclude_unset=True))
        if not message.tool_calls:
            try:
                findings = Findings.model_validate_json(message.content or "")
                validate_factor_sources(findings, store)
                return calculate(
                    case.premises_id,
                    case.as_of,
                    findings,
                    store.opened,
                    rubric=rubric,
                )
            except ValueError as error:
                if retries >= config.MAX_RETRIES:
                    raise ScoringError("Risk assessment failed validation.") from error
                retries += 1
                messages.append({"role": "user", "content": str(error)})
                continue
        for call in message.tool_calls:
            try:
                with tool_span(call) as span:
                    if call.function.name != "get_records":
                        raise ValueError("Unknown scoring tool.")
                    rows = store.get_records(
                        ReadRequest.model_validate_json(call.function.arguments)
                    )
                    content = json.dumps([r.model_dump(mode="json") for r in rows])
                    record_value(span, "output", content)
            except ValueError as error:
                content = json.dumps({"error": str(error)})
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": content}
            )
    raise ScoringError("Inspection budget exhausted. Refer for human review.")
