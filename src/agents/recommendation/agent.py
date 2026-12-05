"""Bounded evaluator–optimizer review of one assessed case."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from src import config
from src.agents.recommendation.policy import (
    DEFAULT_POLICY_VERSION,
    Policy,
    default_policy,
)
from src.agents.risk_scoring.records import Case, RecordError, RecordStore
from src.agents.risk_scoring.rubric import (
    Assessment,
    AssessmentError,
    Rubric,
    calculate,
    get_rubric,
    validate_factor_sources,
)
from src.models.language_model import ModelError, TextModel
from src.models.review import Verdict
from src.observability import log_failure, observed, record_value, span_scope
from src.retry import CaseDeadlineExceeded, check_deadline, wait_before_retry

PROMPTS = Path(__file__).parent / "prompts"
VERDICT_LINE = re.compile(r"^(APPROVE|DENY|REFER)(?:[.:—–-]\s*|\s+)(\S.*)$", re.I)


@dataclass
class Result:
    premises_id: str
    as_of: str
    policy: str = DEFAULT_POLICY_VERSION
    memo: str | None = None
    escalation: str | None = None
    verdict: Verdict | None = None


def _call(
    model: TextModel,
    role: str,
    payload: dict[str, object],
    policy: Policy,
) -> str:
    check_deadline()
    instructions = (
        f"{policy.instructions.rstrip()}\n{(PROMPTS / f'{role}.txt').read_text()}"
    )
    with span_scope(role, {"openinference.span.kind": "AGENT"}) as span:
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
    rubric: Rubric | None = None,
) -> Result:
    if (case.premises_id, case.as_of) != (assessment.premises_id, assessment.as_of):
        raise RecordError("Assessment and evidence belong to different reviews.")
    store = RecordStore(case)
    active_rubric = get_rubric(assessment.rubric) if rubric is None else rubric
    validate_factor_sources(assessment.findings, store)
    verified = calculate(
        case.premises_id,
        case.as_of,
        assessment.findings,
        set(store.records),
        active_rubric,
    )
    if verified != assessment:
        raise AssessmentError(
            "The saved assessment does not match the rubric calculation."
        )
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
            first_line = memo.partition("\n")[0]
            match = VERDICT_LINE.fullmatch(first_line)
            if match is None:
                feedback = "Start the memo with a valid verdict followed by a reason."
            else:
                feedback = _call(evaluator, "evaluate", request, active_policy)
                if feedback.casefold() == "accept":
                    result.memo = memo
                    result.verdict = Verdict(match[1].upper())
                    return result
        except CaseDeadlineExceeded:
            raise
        except (ModelError, TimeoutError) as error:
            log_failure("recommendation model", error)
            feedback = "The recommendation model is unavailable."
            if round_index + 1 < config.MAX_RECOMMENDATION_ROUNDS:
                wait_before_retry(round_index)
        request["feedback"] = feedback
    result.escalation = feedback
    return result
