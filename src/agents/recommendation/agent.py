"""Bounded evaluator–optimizer review of one assessed case."""

import json
from dataclasses import dataclass
from pathlib import Path

from src import config
from src.agents.recommendation.decision import (
    Decision,
    DecisionError,
    validate_decision,
)
from src.agents.recommendation.policy import (
    DEFAULT_POLICY_VERSION,
    Policy,
    default_policy,
)
from src.agents.risk_scoring.records import Case, RecordError, RecordStore
from src.agents.risk_scoring.rubric import Assessment, AssessmentError
from src.models.language_model import ModelError, TextModel
from src.observability import observed, record_value, tracer
from src.retry import wait_before_retry

PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class Result:
    premises_id: str
    as_of: str
    policy: str = DEFAULT_POLICY_VERSION
    memo: str | None = None
    escalation: str | None = None
    decision: Decision | None = None


def _call(
    model: TextModel,
    role: str,
    payload: dict[str, object],
    policy: Policy,
) -> str:
    instructions = (
        f"{policy.instructions.rstrip()}\n{(PROMPTS / f'{role}.txt').read_text()}"
    )
    with tracer.start_as_current_span(
        role, attributes={"openinference.span.kind": "AGENT"}
    ) as span:
        record_value(span, "input", payload)
        completion = model.complete_text(
            instructions=instructions, text=json.dumps(payload)
        )
        record_value(span, "output", completion.content)
    return completion.content.strip()


@observed("recommendation", "AGENT", "case", "assessment")
def recommendation_agent(
    case: Case,
    assessment: Assessment,
    optimizer: TextModel,
    evaluator: TextModel,
    *,
    policy: Policy | None = None,
) -> Result:
    if (case.premises_id, case.as_of) != (assessment.premises_id, assessment.as_of):
        raise RecordError("Assessment and evidence belong to different reviews.")
    RecordStore(case)  # Validate evidence identity and cutoff before review.
    active_policy = default_policy() if policy is None else policy
    packet: dict[str, object] = {
        "policy": active_policy.version,
        "assessment": assessment.model_dump(mode="json"),
        "case": case.model_dump(mode="json"),
    }
    request = packet.copy()
    result = Result(
        case.premises_id, case.as_of.isoformat(), policy=active_policy.version
    )
    feedback = "Recommendation review budget exhausted."
    for round_index in range(config.MAX_RECOMMENDATION_ROUNDS):
        try:
            memo = _call(optimizer, "optimize", request, active_policy)
            request = {**packet, "draft": memo}
            feedback = _call(evaluator, "evaluate", request, active_policy)
            if feedback.casefold() == "accept":
                result.decision = validate_decision(
                    memo, active_policy, case, assessment
                )
                result.memo = memo
                return result
        except (DecisionError, AssessmentError) as error:
            feedback = str(error)
        except (ModelError, TimeoutError) as error:
            feedback = f"Recommendation review failed: {error}"
            if round_index + 1 < config.MAX_RECOMMENDATION_ROUNDS:
                wait_before_retry(round_index)
        request["feedback"] = feedback
    result.escalation = feedback
    return result
