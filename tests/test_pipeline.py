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


def _pipeline_with_opened_evidence(
    services, site, name, inspection, exposure, control, score
):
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
            content=json.dumps(
                {
                    "findings": "Reviewed the inspection.",
                    "evidence_ids": [inspection],
                    "open_questions": ["Contractor and carrier records outstanding."],
                }
            )
        ),
    ]
    finding = {
        "reason": "Scripted factor",
        "evidence_ids": [inspection],
        "missing_evidence": None,
    }
    findings = dict.fromkeys(("cooking", "suppression", "exhaust", "losses"), finding)
    scoring.tool_turn.side_effect = [
        _turn(_call("get_records", ids=[inspection])),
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
        "Refer for the outstanding records."
    )
    evaluator.complete_text.return_value = _completion("ACCEPT")

    review = run_review(f"{name}, premises {site}", CUTOFF, models)

    packet = json.loads(evaluator.complete_text.call_args.kwargs["text"])

    return review, packet


REVIEW_CASES = pytest.mark.parametrize(
    ("site", "name", "inspection", "exposure", "control", "score"),
    [
        ("B12", "Juniper Oven Bakery", "BI1", "oven_reheat", "current", 0),
        ("F24", "Copper Basket Takeaway", "FI1", "frying_wok_solid_fuel", "failed", 14),
        ("D17", "Maple Diner", "I41", "frying_wok_solid_fuel", "failed", 14),
    ],
    ids=["bakery", "takeaway", "diner"],
)


@pytest.mark.integration
@REVIEW_CASES
def test_pipeline_with_opened_evidence_returns_memo(
    services, site, name, inspection, exposure, control, score
):
    review, _ = _pipeline_with_opened_evidence(
        services, site, name, inspection, exposure, control, score
    )

    assert review.memo == "Refer for the outstanding records."


@pytest.mark.integration
@REVIEW_CASES
def test_pipeline_with_opened_evidence_forwards_opened_record(
    services, site, name, inspection, exposure, control, score
):
    _, packet = _pipeline_with_opened_evidence(
        services, site, name, inspection, exposure, control, score
    )

    assert packet["case"]["evidence"][0]["records"][0]["id"] == inspection


@pytest.mark.integration
@REVIEW_CASES
def test_pipeline_with_opened_evidence_forwards_possible_totals(
    services, site, name, inspection, exposure, control, score
):
    _, packet = _pipeline_with_opened_evidence(
        services, site, name, inspection, exposure, control, score
    )

    assert packet["assessment"]["possible_totals"] == [score]


@pytest.mark.integration
@REVIEW_CASES
def test_pipeline_with_opened_evidence_forwards_fixture_version(
    services, site, name, inspection, exposure, control, score
):
    _, packet = _pipeline_with_opened_evidence(
        services, site, name, inspection, exposure, control, score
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

    assert review.escalation == "provider unavailable"


def test_pipeline_on_intake_timeout_withholds_memo():
    _, review, _ = _pipeline_on_intake_timeout()

    assert review.memo is None


def test_pipeline_on_intake_timeout_skips_downstream():
    _, _, downstream = _pipeline_on_intake_timeout()

    assert downstream.mock_calls == []


def _pipeline_with_unknown_premises(services):
    enrichment, downstream = Mock(), Mock()
    enrichment.tool_turn.return_value = _turn(_call("list_premises"))
    models = ReviewModels(downstream, enrichment, downstream, downstream, downstream)
    application = Application(
        "Unknown restaurant", property_details={PropertyField.PREMISES: "XXX"}
    )

    review = run_review(application, CUTOFF, models)

    return review, downstream


@pytest.mark.integration
def test_pipeline_with_unknown_premises_fails_at_enrichment(services):
    review, _ = _pipeline_with_unknown_premises(services)

    assert review.failed_stage == "enrichment"


@pytest.mark.integration
def test_pipeline_with_unknown_premises_withholds_memo(services):
    review, _ = _pipeline_with_unknown_premises(services)

    assert review.memo is None


@pytest.mark.integration
def test_pipeline_with_unknown_premises_skips_downstream(services):
    _, downstream = _pipeline_with_unknown_premises(services)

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


def _web_review_with_completed_draft(services, monkeypatch):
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
def test_web_review_with_completed_draft_reaches_enrichment(services, monkeypatch):
    result, _ = _web_review_with_completed_draft(services, monkeypatch)

    assert result["failed_stage"] == "enrichment"


@pytest.mark.integration
def test_web_review_with_completed_draft_preserves_cutoff(services, monkeypatch):
    result, _ = _web_review_with_completed_draft(services, monkeypatch)

    assert result["as_of"] == CUTOFF.isoformat()


@pytest.mark.integration
def test_web_review_with_completed_draft_skips_unused_models(services, monkeypatch):
    _, unused = _web_review_with_completed_draft(services, monkeypatch)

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
