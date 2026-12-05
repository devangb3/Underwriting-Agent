import json
from datetime import date
from unittest.mock import Mock

import pytest

from src.agents.intake.errors import IntakeError
from src.controllers.pipeline import run_review
from src.models.domain import Application, PropertyField
from src.models.language_model import Completion
from src.models.review import ReviewModels
from src.models.tool_chat import ToolCall, ToolTurn
from src.views.intake_request import parse_review

CUTOFF = date(2026, 11, 11)


def _completion(content):
    return Completion(content, "fixture", None, 1, 1, None)


def _turn(*calls, content=None):
    return ToolTurn.model_validate(
        {
            "model": "fixture",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "message": {"role": "assistant", "tool_calls": calls, "content": content},
        }
    )


def _call(tool, **args):
    return ToolCall.model_validate(
        {
            "id": tool,
            "type": "function",
            "function": {"name": tool, "arguments": json.dumps(args)},
        }
    )


def _pipeline_with_opened_evidence(site, name, inspection, exposure, control):
    intake, enrichment, scoring, optimizer, evaluator = (Mock() for _ in range(5))
    models = ReviewModels(intake, enrichment, scoring, optimizer, evaluator)
    intake.complete.return_value = _completion(
        json.dumps(
            {
                "restaurant": name,
                "reported_repair": None,
                "incidents": [],
                "property_details": [{"field": "premises", "answer": site}],
            }
        )
    )
    exhaust, carrier = {
        "B12": ("BH1", "BL1"),
        "F24": ("FS1", "FL1"),
        "D17": ("H14", "L08"),
    }[site]
    insured = f"INS-{site}"
    enrichment.tool_turn.side_effect = [
        _turn(_call("list_premises")),
        _turn(
            _call(
                "inspections",
                premises_id=site,
                as_of=CUTOFF.isoformat(),
                document_ids=[inspection],
            )
        ),
        _turn(
            _call(
                "service_records",
                premises_id=site,
                as_of=CUTOFF.isoformat(),
                document_ids=[exhaust],
            ),
            _call(
                "loss_runs",
                premises_id=site,
                insured_id=insured,
                as_of=CUTOFF.isoformat(),
                covered_from="2023-11-01",
                covered_through="2026-10-31",
                document_ids=[carrier],
            ),
        ),
        _turn(
            content=json.dumps(
                {
                    "findings": "Reviewed available records.",
                    "evidence_ids": [inspection, exhaust, carrier],
                    "open_questions": [],
                }
            )
        ),
    ]
    finding = {
        "reason": "Scripted factor",
        "evidence_ids": [inspection],
        "missing_evidence": None,
    }
    findings = {
        "cooking": finding,
        "suppression": finding,
        "exhaust": {**finding, "evidence_ids": [exhaust]},
        "losses": {**finding, "evidence_ids": [carrier]},
    }
    scoring.tool_turn.side_effect = [
        _turn(_call("get_records", ids=[inspection, exhaust, carrier])),
        _turn(
            content=json.dumps(
                {
                    **findings,
                    "scenarios": [
                        {
                            "cooking": exposure,
                            "suppression": control,
                            "exhaust": "current",
                            "losses": "zero",
                        }
                    ],
                }
            )
        ),
    ]
    optimizer.complete_text.return_value = _completion(
        "REFER: Request the remaining carrier history."
    )
    evaluator.complete_text.return_value = _completion("ACCEPT")

    review = run_review(f"{name}, premises {site}", CUTOFF, models)

    packet = json.loads(evaluator.complete_text.call_args.kwargs["text"])

    return review, packet


REVIEW_CASE_DATA = [
    ("B12", "Juniper Oven Bakery", "BI1", "oven_reheat", "current", 0),
    ("F24", "Copper Basket Takeaway", "FI1", "frying_wok_solid_fuel", "failed", 14),
    ("D17", "Maple Diner", "I41", "frying_wok_solid_fuel", "failed", 14),
]
REVIEW_CASE_IDS = ["bakery", "takeaway", "diner"]
REVIEW_SCENARIOS = pytest.mark.parametrize(
    ("site", "name", "inspection", "exposure", "control"),
    [case[:5] for case in REVIEW_CASE_DATA],
    ids=REVIEW_CASE_IDS,
)


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@REVIEW_SCENARIOS
def test_pipeline_with_opened_evidence_returns_memo(
    site, name, inspection, exposure, control
):
    review, _ = _pipeline_with_opened_evidence(
        site, name, inspection, exposure, control
    )

    assert review.memo == "REFER: Request the remaining carrier history."


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@REVIEW_SCENARIOS
def test_pipeline_with_opened_evidence_forwards_opened_record(
    site, name, inspection, exposure, control
):
    _, packet = _pipeline_with_opened_evidence(
        site, name, inspection, exposure, control
    )

    assert packet["case"]["evidence"][0]["records"][0]["id"] == inspection


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@pytest.mark.parametrize(
    ("site", "name", "inspection", "exposure", "control", "score"),
    REVIEW_CASE_DATA,
    ids=REVIEW_CASE_IDS,
)
def test_pipeline_with_opened_evidence_forwards_possible_totals(
    site, name, inspection, exposure, control, score
):
    _, packet = _pipeline_with_opened_evidence(
        site, name, inspection, exposure, control
    )

    assert packet["assessment"]["possible_totals"] == [score]


@pytest.mark.integration
@pytest.mark.usefixtures("services")
@REVIEW_SCENARIOS
def test_pipeline_with_opened_evidence_forwards_fixture_version(
    site, name, inspection, exposure, control
):
    _, packet = _pipeline_with_opened_evidence(
        site, name, inspection, exposure, control
    )

    assert packet["case"]["evidence"][0]["fixture_version"] == "2"


def _pipeline_on_intake_timeout():
    intake, downstream = Mock(), Mock()
    intake.complete.side_effect = TimeoutError("provider unavailable")
    models = ReviewModels(intake, downstream, downstream, downstream, downstream)

    review = run_review("Application", CUTOFF, models)

    return intake, review, downstream


def test_pipeline_on_intake_timeout_retries_once():
    intake, _, _ = _pipeline_on_intake_timeout()

    assert intake.complete.call_count == 2


def test_pipeline_on_intake_timeout_fails_at_intake():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.failed_stage == "intake"


def test_pipeline_on_intake_timeout_reports_provider_error():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.escalation == "Automated intake could not complete."


def test_pipeline_on_intake_timeout_withholds_memo():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.memo is None


def test_pipeline_on_intake_timeout_skips_downstream():
    _, _, downstream = _pipeline_on_intake_timeout()

    assert downstream.mock_calls == []


def _pipeline_with_unknown_premises():
    enrichment, downstream = Mock(), Mock()
    enrichment.tool_turn.return_value = _turn(_call("list_premises"))
    models = ReviewModels(downstream, enrichment, downstream, downstream, downstream)
    application = Application(
        "Unknown restaurant", property_details={PropertyField.PREMISES: "XXX"}
    )

    review = run_review(application, CUTOFF, models)

    return review, downstream


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_pipeline_with_unknown_premises_fails_at_enrichment():
    review, _ = _pipeline_with_unknown_premises()

    assert review.failed_stage == "enrichment"


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_pipeline_with_unknown_premises_withholds_memo():
    review, _ = _pipeline_with_unknown_premises()

    assert review.memo is None


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_pipeline_with_unknown_premises_skips_downstream():
    _, downstream = _pipeline_with_unknown_premises()

    assert downstream.mock_calls == []


def _web_draft():
    claim = {"value": "unknown", "alternative": None}
    return {
        "restaurant": {"value": "Diner", "alternative": None},
        "repair": claim,
        "property_details": {key.value: claim.copy() for key in PropertyField},
    }


def _parse_review_with_completed_draft():
    draft = _web_draft()

    application, cutoff, status = parse_review({"draft": draft, "as_of": "2026-11-11"})

    return application, cutoff, status


def test_parse_review_with_completed_draft_preserves_restaurant():
    application, _, _ = _parse_review_with_completed_draft()

    assert application.restaurant == "Diner"


def test_parse_review_with_completed_draft_leaves_repair_date_unset():
    application, _, _ = _parse_review_with_completed_draft()

    assert application.reported_repair is None


def test_parse_review_with_completed_draft_preserves_cutoff():
    _, cutoff, _ = _parse_review_with_completed_draft()

    assert cutoff == CUTOFF


def test_parse_review_with_completed_draft_reports_unknown_repair():
    _, _, status = _parse_review_with_completed_draft()

    assert status == "unknown"


def test_conflicted_interview_cannot_begin_review():
    draft = _web_draft()
    draft["property_details"]["premises"]["alternative"] = "Other premises"

    with pytest.raises(IntakeError, match="outstanding intake"):
        parse_review({"draft": draft, "as_of": "2026-11-11"})


def _web_review_with_completed_draft(monkeypatch):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import Request, urlopen

    from src.views.web import IntakeHandler

    enrichment, unused = Mock(), Mock()
    enrichment.tool_turn.return_value = _turn(_call("list_premises"))
    models = ReviewModels(unused, enrichment, unused, unused, unused)
    monkeypatch.setattr("src.views.web.review_models", lambda: models)
    body = json.dumps({"draft": _web_draft(), "as_of": CUTOFF.isoformat()}).encode()
    with ThreadingHTTPServer(("127.0.0.1", 0), IntakeHandler) as server:
        thread = Thread(target=server.handle_request)
        thread.start()
        request = Request(
            f"http://127.0.0.1:{server.server_port}/api/review",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=5) as response:
                result = json.load(response)
        finally:
            thread.join(timeout=5)

    return result, unused


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_web_review_with_completed_draft_reaches_enrichment(monkeypatch):
    result, _ = _web_review_with_completed_draft(monkeypatch)

    assert result["failed_stage"] == "enrichment"


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_web_review_with_completed_draft_preserves_cutoff(monkeypatch):
    result, _ = _web_review_with_completed_draft(monkeypatch)

    assert result["as_of"] == CUTOFF.isoformat()


@pytest.mark.integration
@pytest.mark.usefixtures("services")
def test_web_review_with_completed_draft_skips_unused_models(monkeypatch):
    _, unused = _web_review_with_completed_draft(monkeypatch)

    assert unused.mock_calls == []


def _batch_cli_with_missing_file(tmp_path, monkeypatch, capsys):
    import sys

    from src.views.review import main

    model = Mock()
    models = ReviewModels(model, model, model, model, model)
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    monkeypatch.setattr("src.views.review.review_models", lambda: models)
    monkeypatch.setattr("src.views.review.configure_tracing", lambda: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "review",
            "--as-of",
            CUTOFF.isoformat(),
            str(tmp_path / "missing.txt"),
            str(empty),
        ],
    )

    stopped = None
    try:
        main()
    except SystemExit as error:
        stopped = error.code

    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    return stopped, rows


def test_batch_cli_with_missing_file_exits_with_error(tmp_path, monkeypatch, capsys):
    stopped, _ = _batch_cli_with_missing_file(tmp_path, monkeypatch, capsys)

    assert stopped == 1


def test_batch_cli_with_missing_file_reports_missing_file(
    tmp_path, monkeypatch, capsys
):
    _, rows = _batch_cli_with_missing_file(tmp_path, monkeypatch, capsys)

    assert "error" in rows[0]


def test_batch_cli_with_missing_file_processes_next_file(tmp_path, monkeypatch, capsys):
    _, rows = _batch_cli_with_missing_file(tmp_path, monkeypatch, capsys)

    assert rows[1]["failed_stage"] == "intake"


def test_pipeline_on_model_error_escalates_at_intake():
    from src.models.language_model import ModelError

    intake, downstream = Mock(), Mock()
    intake.complete.side_effect = ModelError("custom provider failed")
    models = ReviewModels(intake, downstream, downstream, downstream, downstream)

    review = run_review("Application", CUTOFF, models)

    assert review.failed_stage == "intake"


def test_pipeline_on_evidence_error_escalates_at_enrichment():
    from src.models.evidence_gateway import EvidenceError

    class _UnavailableGateway:
        def tools(self) -> list[dict[str, object]]:
            raise EvidenceError("evidence offline")

        def call(self, tool: str, arguments: dict[str, object]) -> dict[str, object]:
            raise AssertionError("call must not run")

    unused = Mock()
    models = ReviewModels(unused, unused, unused, unused, unused)
    application = Application(
        "Maple Diner", property_details={PropertyField.PREMISES: "D17"}
    )

    review = run_review(application, CUTOFF, models, evidence=_UnavailableGateway())

    assert review.failed_stage == "enrichment"


@pytest.mark.parametrize(
    ("target", "stage"),
    [
        ("extract_application", "intake"),
        ("research", "enrichment"),
        ("score_risk", "risk_scoring"),
        ("recommendation_agent", "recommendation"),
    ],
)
def test_unexpected_stage_failure_withholds_memo(monkeypatch, target, stage):
    from src.controllers import pipeline

    report = Mock(premises_id="B12")
    report.model_dump.return_value = {}
    assessment = None
    monkeypatch.setattr(
        pipeline, "extract_application", Mock(return_value=(Mock(), None))
    )
    monkeypatch.setattr(pipeline, "research", Mock(return_value=report))
    monkeypatch.setattr(pipeline, "Case", Mock())
    monkeypatch.setattr(pipeline, "score_risk", Mock(return_value=assessment))
    monkeypatch.setattr(
        pipeline, target, Mock(side_effect=RuntimeError("private input"))
    )
    models = ReviewModels(*(Mock() for _ in range(5)))

    result = run_review("Application", CUTOFF, models, case_id="test-case")

    assert (result.case_id, result.failed_stage, result.memo, result.escalation) == (
        "test-case",
        stage,
        None,
        "An unexpected processing error requires an underwriter.",
    )


@pytest.mark.parametrize("cutoff", [0, "2026-11-11T00:00:00", "20261111"])
def test_review_rejects_non_date_wire_formats(cutoff):
    with pytest.raises(IntakeError, match="review date"):
        parse_review({"draft": _web_draft(), "as_of": cutoff})


def test_expired_review_budget_returns_a_case_for_handoff(monkeypatch):
    from src.controllers.handoff import handoff

    model = Mock()
    models = ReviewModels(model, model, model, model, model)
    monkeypatch.setattr("src.config.MAX_REVIEW_SECONDS", 0.0)
    submission = "Example application"

    review = handoff(run_review(submission, CUTOFF, models), {"narrative": submission})

    assert (review.reason_code, review.handoff_status, review.memo) == (
        "deadline_exceeded",
        "queued",
        None,
    )


def test_batch_continues_with_next_file_after_unexpected_exception(
    tmp_path, monkeypatch, capsys
):
    import sys

    from src.models.review import Review, Verdict
    from src.views import review as cli

    files = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for file in files:
        file.write_text("Example application")
    monkeypatch.setattr(cli, "review_models", Mock())
    monkeypatch.setattr(cli, "configure_tracing", Mock())
    monkeypatch.setattr(
        cli,
        "run_review",
        Mock(
            side_effect=[
                RuntimeError("unexpected"),
                Review(case_id="second", as_of=CUTOFF, verdict=Verdict.APPROVE),
            ]
        ),
    )
    monkeypatch.setattr(
        sys, "argv", ["review", "--as-of", CUTOFF.isoformat(), *map(str, files)]
    )

    with pytest.raises(SystemExit):
        cli.main()
    results = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert [row["handoff_status"] for row in results] == ["queued", None]
