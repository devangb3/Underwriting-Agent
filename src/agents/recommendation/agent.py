"""Bounded evaluator–optimizer review of one assessed case."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from src.agents.risk_scoring.records import Case, RecordError, RecordStore
from src.agents.risk_scoring.rubric import Assessment
from src.models.language_model import Completion, TextModel
from src.providers.openrouter import OpenRouterError

PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class Call:
    role: str
    duration_seconds: float
    completion: Completion


@dataclass
class Result:
    premises_id: str
    as_of: str
    policy: str = "P1"
    memo: str | None = None
    escalation: str | None = None
    calls: list[Call] = field(default_factory=list)


def _call(
    model: TextModel,
    role: str,
    payload: dict[str, object],
    result: Result,
) -> str:
    instructions = (PROMPTS / "policy.txt").read_text() + (
        PROMPTS / f"{role}.txt"
    ).read_text()
    start = monotonic()
    completion = model.complete_text(
        instructions=instructions, text=json.dumps(payload)
    )
    result.calls.append(Call(role, monotonic() - start, completion))
    return completion.content.strip()


def recommendation_agent(
    case: Case,
    assessment: Assessment,
    optimizer: TextModel,
    evaluator: TextModel,
) -> Result:
    if (case.premises_id, case.as_of) != (assessment.premises_id, assessment.as_of):
        raise RecordError("Assessment and evidence belong to different reviews.")
    RecordStore(case)  # Validate evidence identity and cutoff before review.
    packet: dict[str, object] = {
        "assessment": assessment.model_dump(mode="json"),
        "case": case.model_dump(mode="json"),
    }
    request = packet.copy()
    result = Result(case.premises_id, case.as_of.isoformat())
    for _ in range(2):
        try:
            memo = _call(optimizer, "optimize", request, result)
            request = {**packet, "draft": memo}
            feedback = _call(evaluator, "evaluate", request, result)
            if feedback.casefold() == "accept":
                result.memo = memo
                return result
        except (OpenRouterError, TimeoutError) as error:
            feedback = f"Recommendation review failed: {error}"
        request["feedback"] = feedback
    result.escalation = feedback
    return result
