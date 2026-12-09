import json
import runpy
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.agents.recommendation.agent import Result, recommendation_agent
from src.agents.recommendation.policy import Policy, PolicyError, load_policy
from src.agents.risk_scoring.records import Case, RecordError, RecordStore
from src.agents.risk_scoring.rubric import (
    Assessment,
    Finding,
    Findings,
    Scenario,
    calculate,
)
from src.models.language_model import Completion
from src.providers.s3_results import ResultStoreError


def _completion(name, body):
    return Completion(body, name, "fixture", 100, 20, 0.001)


class _TextModel:
    def __init__(self, respond: Callable[[str], Completion]):
        self._respond = respond
        self.calls = 0
        self.instructions: list[str] = []
        self.texts: list[str] = []

    def complete_text(self, *, instructions: str, text: str) -> Completion:
        self.calls += 1
        self.instructions.append(instructions)
        self.texts.append(text)
        return self._respond(text)


def _unexpected_review(_text: str) -> Completion:
    raise AssertionError("Review model should not run")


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
ACCEPT = _completion("evaluator", "ACCEPT")
REVISE = _completion(
    "evaluator",
    "BL1 covers only the current carrier. Include BL0 for the predecessor period.",
)


def test_recommendation_supported_first_draft_releases_memo(bakery):
    optimizer = _TextModel(lambda _: _completion("optimizer", APPROVE))
    evaluator = _TextModel(lambda _: ACCEPT)

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo == APPROVE


def _recommendation_after_critique(bakery):
    initial = "APPROVE. BL1 confirms three claim-free years."

    def propose(text: str) -> Completion:
        request = json.loads(text)
        corrected = request.get("draft") == initial and "BL0" in request.get(
            "feedback", ""
        )
        return _completion("optimizer", APPROVE if corrected else initial)

    optimizer = _TextModel(propose)
    replies = iter((REVISE, ACCEPT))
    evaluator = _TextModel(lambda _: next(replies))

    result = recommendation_agent(*bakery, optimizer, evaluator)

    return result, evaluator


def test_recommendation_after_critique_releases_revised_memo(
    bakery,
):
    result, _ = _recommendation_after_critique(bakery)

    assert result.memo == APPROVE


def test_recommendation_after_critique_requests_second_review(
    bakery,
):
    _, evaluator = _recommendation_after_critique(bakery)

    assert evaluator.calls == 2


def _recommendation_unresolved_disagreement(bakery):
    optimizer = _TextModel(lambda _: _completion("optimizer", APPROVE))
    evaluator = _TextModel(lambda _: REVISE)

    result = recommendation_agent(*bakery, optimizer, evaluator)

    return result, evaluator


def test_recommendation_unresolved_disagreement_withholds_memo(bakery):
    result, _ = _recommendation_unresolved_disagreement(bakery)

    assert result.memo is None


def test_recommendation_unresolved_disagreement_reports_escalation(bakery):
    result, _ = _recommendation_unresolved_disagreement(bakery)

    assert result.escalation == REVISE.content


def test_recommendation_unresolved_disagreement_bounds_reviews(bakery):
    _, evaluator = _recommendation_unresolved_disagreement(bakery)

    assert evaluator.calls == 2


def test_recommendation_conditional_acceptance_withholds_memo(bakery):
    optimizer = _TextModel(lambda _: _completion("optimizer", APPROVE))
    evaluator = _TextModel(
        lambda _: _completion(
            "evaluator", "Accept only after checking the loss period."
        )
    )

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo is None


def test_recommendation_mismatched_premises_raises_record_error(bakery):
    case, assessment = bakery
    other = assessment.model_copy(update={"premises_id": "another"})

    with pytest.raises(RecordError, match="different reviews"):
        recommendation_agent(
            case, other, _TextModel(_unexpected_review), _TextModel(_unexpected_review)
        )


def _recommendation_provider_timeout(bakery):
    def timeout(_text: str) -> Completion:
        raise TimeoutError("timed out")

    optimizer = _TextModel(timeout)

    result = recommendation_agent(*bakery, optimizer, _TextModel(_unexpected_review))

    return result, optimizer


def test_recommendation_provider_timeout_reports_escalation(bakery):
    result, _ = _recommendation_provider_timeout(bakery)

    assert result.escalation == "Recommendation review failed: timed out"


def test_recommendation_provider_timeout_retries_optimizer(bakery):
    _, optimizer = _recommendation_provider_timeout(bakery)

    assert optimizer.calls == 2


@pytest.mark.parametrize(
    ("ids", "missing", "message"),
    [
        (["unknown"], None, "unopened"),
        ([], None, "Identify the missing evidence"),
        ([], "No inspection", "single category"),
    ],
    ids=["unopened-record", "unexplained-missing-evidence", "unsupported-category"],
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


def _saved_case_recommendation_cli(bakery, monkeypatch, tmp_path):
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

    return decide, case, assessment


def test_saved_case_recommendation_cli_passes_saved_packet_and_report(
    bakery, monkeypatch, tmp_path
):
    decide, case, assessment = _saved_case_recommendation_cli(
        bakery, monkeypatch, tmp_path
    )

    assert decide.call_args.args[:2] == (case, assessment)


def test_saved_case_recommendation_cli_prints_memo(
    bakery, monkeypatch, tmp_path, capsys
):
    _saved_case_recommendation_cli(bakery, monkeypatch, tmp_path)

    assert json.loads(capsys.readouterr().out)["memo"] == APPROVE


def _saved_case_scoring_cli(bakery, monkeypatch, tmp_path):
    case, assessment = bakery
    packet = tmp_path / "packet.json"
    packet.write_text(case.model_dump_json())
    score = Mock(return_value=assessment)
    monkeypatch.setattr("src.agents.risk_scoring.agent.score_risk", score)
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.delenv("RESULTS_BUCKET", raising=False)
    monkeypatch.setattr(sys, "argv", ["score", str(packet)])

    runpy.run_module("src.agents.risk_scoring.__main__", run_name="__main__")

    return score, case, assessment


class _FakeAssessmentStore:
    def __init__(self, *, error: ResultStoreError | None = None) -> None:
        self.saved: list[Assessment] = []
        self._error = error

    def save(self, assessment: Assessment) -> str:
        if self._error is not None:
            raise self._error
        self.saved.append(assessment)
        return "s3://assessments/risk-scoring/B12/2026-11-11/run.json"


def _scoring_cli_with_store(bakery, monkeypatch, tmp_path, store):
    case, assessment = bakery
    packet = tmp_path / "packet.json"
    packet.write_text(case.model_dump_json())
    monkeypatch.setattr(
        "src.agents.risk_scoring.agent.score_risk", Mock(return_value=assessment)
    )
    monkeypatch.setattr("src.observability.configure_tracing", Mock())
    monkeypatch.setattr(
        "src.providers.s3_results.results_store_from_env", lambda: store
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture")
    monkeypatch.setattr(sys, "argv", ["score", str(packet)])

    runpy.run_module("src.agents.risk_scoring.__main__", run_name="__main__")

    return assessment


def test_saved_case_scoring_cli_with_results_bucket_saves_assessment(
    bakery, monkeypatch, tmp_path
):
    store = _FakeAssessmentStore()

    assessment = _scoring_cli_with_store(bakery, monkeypatch, tmp_path, store)

    assert store.saved == [assessment]


def test_saved_case_scoring_cli_with_results_bucket_reports_object_uri(
    bakery, monkeypatch, tmp_path, capsys
):
    store = _FakeAssessmentStore()

    _scoring_cli_with_store(bakery, monkeypatch, tmp_path, store)

    assert "s3://assessments/risk-scoring/B12/2026-11-11/run.json" in (
        capsys.readouterr().err
    )


def test_saved_case_scoring_cli_store_failure_exits_with_status_one(
    bakery, monkeypatch, tmp_path
):
    store = _FakeAssessmentStore(error=ResultStoreError("AccessDenied"))

    with pytest.raises(SystemExit) as exit_info:
        _scoring_cli_with_store(bakery, monkeypatch, tmp_path, store)

    assert exit_info.value.code == 1


def test_saved_case_scoring_cli_passes_saved_packet(bakery, monkeypatch, tmp_path):
    score, case, _ = _saved_case_scoring_cli(bakery, monkeypatch, tmp_path)

    assert score.call_args.args[0] == case


def test_saved_case_scoring_cli_prints_assessment(
    bakery, monkeypatch, tmp_path, capsys
):
    _, _, assessment = _saved_case_scoring_cli(bakery, monkeypatch, tmp_path)

    assert json.loads(capsys.readouterr().out) == assessment.model_dump(mode="json")


CUSTOM_POLICY = Policy(
    version="P2",
    instructions="Approve complete assessments scoring three or less.",
)


def _recommendation_with_custom_policy(bakery):
    optimizer = _TextModel(lambda _: _completion("optimizer", APPROVE))
    evaluator = _TextModel(lambda _: ACCEPT)

    result = recommendation_agent(*bakery, optimizer, evaluator, policy=CUSTOM_POLICY)

    return result, optimizer, evaluator


def test_load_policy_default_version_loads_p1():
    policy = load_policy("P1")

    assert policy.version == "P1"


def test_load_policy_custom_directory_loads_custom_policy(tmp_path):
    (tmp_path / "P2.txt").write_text("Approve score three or less.", encoding="utf-8")

    policy = load_policy("P2", policies_dir=tmp_path)

    assert policy == Policy(version="P2", instructions="Approve score three or less.")


def test_load_policy_unknown_version_raises_policy_error(tmp_path):
    with pytest.raises(PolicyError, match="Unknown policy version"):
        load_policy("P99", policies_dir=tmp_path)


@pytest.mark.parametrize(
    "version",
    ["", "   ", "../optimize", "P1/nested"],
    ids=["empty", "whitespace", "path-traversal", "slash"],
)
def test_load_policy_invalid_version_raises_policy_error(version):
    with pytest.raises(PolicyError, match="Invalid policy version"):
        load_policy(version)


@pytest.mark.parametrize(
    ("version", "instructions", "message"),
    [
        (" ", "Approve <= 3.", "version must be non-empty"),
        ("P2", "   ", "instructions must be non-empty"),
    ],
    ids=["blank-version", "blank-instructions"],
)
def test_policy_invalid_config_raises_policy_error(version, instructions, message):
    with pytest.raises(PolicyError, match=message):
        Policy(version=version, instructions=instructions)


def test_recommendation_custom_policy_records_policy_version(bakery):
    result, _, _ = _recommendation_with_custom_policy(bakery)

    assert result.policy == "P2"


def test_recommendation_custom_policy_sends_instructions_to_optimizer(bakery):
    _, optimizer, _ = _recommendation_with_custom_policy(bakery)

    assert CUSTOM_POLICY.instructions in optimizer.instructions[0]


def test_recommendation_custom_policy_sends_instructions_to_evaluator(bakery):
    _, _, evaluator = _recommendation_with_custom_policy(bakery)

    assert CUSTOM_POLICY.instructions in evaluator.instructions[0]


def test_recommendation_custom_policy_sends_version_in_payload(bakery):
    _, optimizer, _ = _recommendation_with_custom_policy(bakery)

    assert json.loads(optimizer.texts[0])["policy"] == "P2"


@pytest.mark.parametrize("draft", ["", "APPROVE", "DENY. Failed controls."])
def test_evaluator_accept_cannot_release_invalid_bakery_memo(bakery, draft):
    optimizer = _TextModel(lambda _: _completion("optimizer", draft))
    evaluator = _TextModel(lambda _: ACCEPT)

    result = recommendation_agent(*bakery, optimizer, evaluator)

    assert result.memo is None


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        ("APPROVE. The repair is complete.", None),
        (
            "REFER. Obtain the signed F1 field test S22.",
            "REFER. Obtain the signed F1 field test S22.",
        ),
    ],
    ids=["unsupported-approval", "supported-referral"],
)
def test_evaluator_accept_checks_missing_field_test(draft, expected):
    case = Case.model_validate_json(Path("examples/risk_scoring/D17.json").read_bytes())
    assessment = Assessment.model_validate_json(
        Path("examples/assessments/D17-historical.json").read_bytes()
    )
    optimizer = _TextModel(lambda _: _completion("optimizer", draft))

    result = recommendation_agent(
        case, assessment, optimizer, _TextModel(lambda _: ACCEPT)
    )

    assert result.memo == expected


def test_historical_fryer_range_cannot_be_released_even_with_correct_referral():
    case = Case.model_validate_json(Path("examples/risk_scoring/F24.json").read_bytes())
    assessment = Assessment.model_validate_json(
        Path("examples/assessments/F24-historical.json").read_bytes()
    )
    optimizer = _TextModel(
        lambda _: _completion("optimizer", "REFER. Resolve order F-318.")
    )

    result = recommendation_agent(
        case, assessment, optimizer, _TextModel(lambda _: ACCEPT)
    )

    assert result.memo is None


def test_november_four_witnessed_failure_releases_denial():
    from datetime import date

    from mock_apis import records

    day = date(2026, 11, 4)
    batches = [
        records.inspections("D17", day),
        records.service_records("D17", day),
        records.loss_runs("D17", "INS-D17", day, date(2023, 11, 1), date(2026, 10, 31)),
    ]
    case = Case.model_validate(
        {
            "premises_id": "D17",
            "as_of": day,
            "evidence": [b.model_dump() for b in batches],
            "summary": {
                "findings": "F1 failed witnessed retest.",
                "evidence_ids": ["DI5"],
                "open_questions": [],
            },
            "missing_documents": ["service-records:W21"],
        }
    )
    assessment = Assessment.model_validate_json(
        Path("examples/assessments/D17-nov4.json").read_bytes()
    )
    optimizer = _TextModel(
        lambda _: _completion(
            "optimizer", "DENY. DI5 verifies the failed F1 retest on the active line."
        )
    )

    result = recommendation_agent(
        case, assessment, optimizer, _TextModel(lambda _: ACCEPT)
    )

    assert result.decision == "DENY"


@pytest.mark.parametrize(
    ("label", "expected"),
    [("DENY", None), ("REFER", "REFER")],
    ids=["deny-blocked", "refer-released"],
)
def test_open_order_takes_precedence_over_failed_test(label, expected):
    case = Case.model_validate_json(Path("examples/risk_scoring/F24.json").read_bytes())
    historical = Assessment.model_validate_json(
        Path("examples/assessments/F24-historical.json").read_bytes()
    )
    findings = historical.findings
    findings.suppression = Finding(
        reason="FI1 failed; FD2 confirms no repair.",
        evidence_ids=["FI1", "FD2"],
        missing_evidence=None,
    )
    findings.scenarios = [s for s in findings.scenarios if s.suppression == "failed"]
    assessment = calculate(
        case.premises_id, case.as_of, findings, set(RecordStore(case).records)
    )
    optimizer = _TextModel(
        lambda _: _completion(
            "optimizer", f"{label}. Obtain a witnessed retest and closure of F-318."
        )
    )

    result = recommendation_agent(
        case, assessment, optimizer, _TextModel(lambda _: ACCEPT)
    )

    assert result.decision == expected
