"""Release checks for evaluator-approved underwriting memos."""

import re
from enum import StrEnum

from src.agents.recommendation.policy import DEFAULT_POLICY_VERSION, Policy
from src.agents.risk_scoring.evidence_rules import (
    check_findings,
    control_states,
    has_open_order,
)
from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import R1, Assessment, AssessmentError, calculate


class Decision(StrEnum):
    APPROVE = "APPROVE"
    DENY = "DENY"
    REFER = "REFER"


class DecisionError(ValueError):
    """The memo cannot be released under the active policy."""


def _p1_decision(case: Case, assessment: Assessment) -> Decision:
    if has_open_order(case):
        return Decision.REFER
    findings = assessment.findings
    if "verified_failure" in control_states(case):
        return Decision.DENY
    if (
        case.missing_documents
        or case.summary.open_questions
        or any(
            f.missing_evidence
            for f in (
                findings.cooking,
                findings.suppression,
                findings.exhaust,
                findings.losses,
            )
        )
        or len(assessment.possible_totals) != 1
        or assessment.possible_totals[0] > 6
        or any(s.suppression == "failed" for s in findings.scenarios)
    ):
        return Decision.REFER
    return Decision.APPROVE


def validate_decision(
    memo: str, policy: Policy, case: Case, assessment: Assessment
) -> Decision:
    match = re.fullmatch(r"(APPROVE|DENY|REFER)\b[\s.:—-]+(.*)", memo, re.I | re.S)
    if not match or not re.search(r"\w", match[2]):
        raise DecisionError("Begin with a decision and provide a nonempty reason.")
    decision = Decision(match[1].upper())
    if policy.version == DEFAULT_POLICY_VERSION:
        check_findings(case, assessment.findings)
        if assessment.rubric == R1.version:
            ids = {r.id for batch in case.evidence for r in batch.records}
            verified = calculate(case.premises_id, case.as_of, assessment.findings, ids)
            if (
                assessment.possible_totals != verified.possible_totals
                or assessment.possible_points != verified.possible_points
            ):
                raise AssessmentError("Supplied scores differ from the R1 calculation.")
        expected = _p1_decision(case, assessment)
        if decision != expected:
            raise DecisionError(
                f"P1 requires {expected} for this evidence and assessment."
            )
    return decision
