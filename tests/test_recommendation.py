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

    assert (result.memo, evaluator.complete_text.call_count) == (
        APPROVE,
        2,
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


@pytest.mark.parametrize(
    ("ids", "missing", "message"),
    [
        (["unknown"], None, "unopened"),
        ([], None, "Identify the missing evidence"),
        ([], "No inspection", "single category"),
    ],
)
def test_rubric_rejects_unsupported_cooking_assessment(bakery, ids, missing, message):
    from src.agents.risk_scoring.rubric import AssessmentError

    case, assessment = bakery
    finding = assessment.findings.cooking
    finding.evidence_ids = ids
    finding.missing_evidence = missing

    with pytest.raises(AssessmentError, match=message):
        calculate(
            case.premises_id,
            case.as_of,
            assessment.findings,
            set(RecordStore(case).records),
        )


def test_saved_case_recommendation_cli(bakery, monkeypatch, tmp_path, capsys):
    import runpy
    import sys

    from src.agents.recommendation.agent import Result

    case, assessment = bakery
    packet = tmp_path / "packet.json"
    report = tmp_path / "assessment.json"
    packet.write_text(case.model_dump_json())
    report.write_text(assessment.model_dump_json())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    decide = Mock(
        return_value=Result(case.premises_id, case.as_of.isoformat(), memo=APPROVE)
    )
    monkeypatch.setattr("src.agents.recommendation.agent.recommendation_agent", decide)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setattr(sys, "argv", ["recommend", str(packet), str(report)])

    runpy.run_module("src.agents.recommendation.__main__", run_name="__main__")

    assert (decide.call_args.args[:2], json.loads(capsys.readouterr().out)["memo"]) == (
        (case, assessment),
        APPROVE,
    )


def test_saved_case_scoring_cli(bakery, monkeypatch, tmp_path, capsys):
    import runpy
    import sys

    case, assessment = bakery
    packet = tmp_path / "packet.json"
    packet.write_text(case.model_dump_json())
    score = Mock(return_value=assessment)
    monkeypatch.setattr("src.agents.risk_scoring.agent.score_risk", score)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(sys, "argv", ["score", str(packet)])

    runpy.run_module("src.agents.risk_scoring.__main__", run_name="__main__")

    assert (score.call_args.args[0], json.loads(capsys.readouterr().out)) == (
        case,
        assessment.model_dump(mode="json"),
    )
