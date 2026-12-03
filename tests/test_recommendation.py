import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.agents.recommendation.agent import recommendation_agent
from src.agents.risk_scoring.records import Case, RecordError, RecordStore
from src.agents.risk_scoring.rubric import Finding, Findings, Scenario, calculate
from src.models.language_model import Completion


def completion(name, body):
    return Completion(body, name, "fixture", 100, 20, 0.001)


@pytest.fixture
def bakery():
    path = Path(__file__).resolve().parents[1] / "examples/risk_scoring/B12.json"
    case = Case.model_validate_json(path.read_bytes())

    def finding(reason, *ids):
        return Finding(reason=reason, evidence_ids=list(ids), missing_evidence=None)

    findings = Findings(
        cooking=finding("Suite B has electric ovens only.", "BI1", "BA2"),
        suppression=finding("Oven controls passed.", "BS1", "BT2"),
        exhaust=finding("Exhaust service is current.", "BH1"),
        losses=finding("Three years claim free.", "BL1", "BL0"),
        scenarios=[
            Scenario(
                cooking="oven_reheat",
                suppression="current",
                exhaust="current",
                losses="zero",
            )
        ],
    )
    return case, calculate(
        case.premises_id, case.as_of, findings, set(RecordStore(case).records)
    )


APPROVE = "APPROVE. Verified oven controls and three claim-free years support a score of zero (BI1, BS1, BL1, BL0)."
ACCEPT = completion("evaluator", "ACCEPT")
REVISE = completion(
    "evaluator",
    "BL1 covers only the current carrier. Include BL0 for the predecessor period.",
)


def test_accepts_supported_first_draft(bakery):
    optimizer = Mock()
    optimizer.complete_text.return_value = completion("optimizer", APPROVE)
    evaluator = Mock()
    evaluator.complete_text.return_value = ACCEPT

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo == APPROVE


def test_revision_uses_specific_feedback_and_gets_independent_review(bakery):
    optimizer = Mock()
    initial = "APPROVE. BL1 confirms three claim-free years."

    def propose(**kwargs):
        request = json.loads(kwargs["text"])
        corrected = request.get("draft") == initial and "BL0" in request.get(
            "feedback", ""
        )
        return completion("optimizer", APPROVE if corrected else initial)

    optimizer.complete_text.side_effect = propose
    evaluator = Mock()
    evaluator.complete_text.side_effect = [REVISE, ACCEPT]

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert (result.memo, [call.role for call in result.calls]) == (
        APPROVE,
        ["optimize", "evaluate", "optimize", "evaluate"],
    )


def test_unresolved_disagreement_escalates(bakery):
    optimizer = Mock()
    optimizer.complete_text.return_value = completion("optimizer", APPROVE)
    evaluator = Mock()
    evaluator.complete_text.return_value = REVISE

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert (result.memo, result.escalation, evaluator.complete_text.call_count) == (
        None,
        REVISE.content,
        2,
    )


def test_accept_in_critique_does_not_release_draft(bakery):
    optimizer = Mock()
    optimizer.complete_text.return_value = completion("optimizer", APPROVE)
    evaluator = Mock()
    evaluator.complete_text.return_value = completion(
        "evaluator", "Accept only after checking the loss period."
    )

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo is None


def test_wrong_premises_rejected(bakery):
    case, assessment = bakery
    other = assessment.model_copy(update={"premises_id": "another"})

    with pytest.raises(RecordError, match="different reviews"):
        recommendation_agent(case, other, Mock(), Mock())


def test_provider_timeout_escalates(bakery):
    optimizer = Mock()
    optimizer.complete_text.side_effect = TimeoutError("timed out")

    result = recommendation_agent(*bakery, optimizer, Mock())

    assert (result.escalation, optimizer.complete_text.call_count) == (
        "Recommendation review failed: timed out",
        2,
    )
