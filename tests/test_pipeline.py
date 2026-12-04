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


def completion(content):
    return Completion(content, "fixture", None, 1, 1, None)


def turn(*calls, content=None):
    return ToolTurn.model_validate(
        {
            "model": "fixture",
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "message": {"role": "assistant", "tool_calls": calls, "content": content},
        }
    )


def call(tool, **args):
    return ToolCall.model_validate(
        {
            "id": tool,
            "type": "function",
            "function": {"name": tool, "arguments": json.dumps(args)},
        }
    )


@pytest.mark.parametrize(
    ("site", "name", "inspection", "exposure", "control", "score"),
    [
        ("B12", "Juniper Oven Bakery", "BI1", "oven_reheat", "current", 0),
        ("F24", "Copper Basket Takeaway", "FI1", "frying_wok_solid_fuel", "failed", 14),
        ("D17", "Maple Diner", "I41", "frying_wok_solid_fuel", "failed", 14),
    ],
)
def test_pipeline_carries_opened_evidence_to_final_review(
    services, site, name, inspection, exposure, control, score
):
    intake, enrichment, scoring, optimizer, evaluator = (Mock() for _ in range(5))
    models = ReviewModels(intake, enrichment, scoring, optimizer, evaluator)
    intake.complete.return_value = completion(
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
        turn(call("list_premises")),
        turn(
            call(
                "inspections",
                premises_id=site,
                as_of=CUTOFF.isoformat(),
                document_ids=[inspection],
            )
        ),
        turn(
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
        turn(call("get_records", ids=[inspection])),
        turn(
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
    optimizer.complete_text.return_value = completion(
        "Refer for the outstanding records."
    )
    evaluator.complete_text.return_value = completion("ACCEPT")

    review = run_review(f"{name}, premises {site}", CUTOFF, models)

    packet = json.loads(evaluator.complete_text.call_args.kwargs["text"])
    assert (
        review.memo,
        packet["case"]["evidence"][0]["records"][0]["id"],
        packet["assessment"]["possible_totals"],
        packet["case"]["evidence"][0]["fixture_version"],
    ) == ("Refer for the outstanding records.", inspection, [score], "2")


def test_pipeline_retries_intake_timeout_then_stops():
    intake, downstream = Mock(), Mock()
    intake.complete.side_effect = TimeoutError("provider unavailable")
    models = ReviewModels(intake, downstream, downstream, downstream, downstream)

    review = run_review("Application", CUTOFF, models)

    assert (
        intake.complete.call_count,
        review.failed_stage,
        review.escalation,
        review.memo,
        downstream.mock_calls,
    ) == (2, "intake", "provider unavailable", None, [])


def test_unknown_premises_stops_before_scoring(services):
    enrichment, downstream = Mock(), Mock()
    enrichment.tool_turn.return_value = turn(call("list_premises"))
    models = ReviewModels(downstream, enrichment, downstream, downstream, downstream)
    application = Application(
        "Unknown restaurant", property_details={PropertyField.PREMISES: "XXX"}
    )

    review = run_review(application, CUTOFF, models)

    assert (review.failed_stage, review.memo, downstream.mock_calls) == (
        "enrichment",
        None,
        [],
    )


def web_draft():
    claim = {"value": "unknown", "alternative": None}
    return {
        "restaurant": {"value": "Diner", "alternative": None},
        "repair": claim,
        "property_details": {key.value: claim.copy() for key in PropertyField},
    }


def test_completed_interview_preserves_reported_uncertainty():
    draft = web_draft()

    application, cutoff, status = parse_review({"draft": draft, "as_of": "2026-11-11"})

    assert (application.restaurant, application.reported_repair, cutoff, status) == (
        "Diner",
        None,
        CUTOFF,
        "unknown",
    )


def test_conflicted_interview_cannot_begin_review():
    draft = web_draft()
    draft["property_details"]["premises"]["alternative"] = "Other premises"

    with pytest.raises(IntakeError, match="outstanding intake"):
        parse_review({"draft": draft, "as_of": "2026-11-11"})


def test_web_review_submits_completed_draft(services, monkeypatch):
    from http.server import ThreadingHTTPServer
    from threading import Thread
    from urllib.request import Request, urlopen

    from src.views.web import IntakeHandler

    enrichment, unused = Mock(), Mock()
    enrichment.tool_turn.return_value = turn(call("list_premises"))
    models = ReviewModels(unused, enrichment, unused, unused, unused)
    monkeypatch.setattr("src.views.web.review_models", lambda: models)
    body = json.dumps({"draft": web_draft(), "as_of": CUTOFF.isoformat()}).encode()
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

    assert (result["failed_stage"], result["as_of"], unused.mock_calls) == (
        "enrichment",
        CUTOFF.isoformat(),
        [],
    )


def test_cli_continues_after_file_error(tmp_path, monkeypatch, capsys):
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

    with pytest.raises(SystemExit) as stopped:
        main()

    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert (stopped.value.code, "error" in rows[0], rows[1]["failed_stage"]) == (
        1,
        True,
        "intake",
    )
