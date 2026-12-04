import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.agents.risk_scoring.agent import ScoringError, score_risk
from src.agents.risk_scoring.records import Case, ReadRequest, RecordError, RecordStore
from src.models.tool_chat import ToolTurn

PACKETS = Path(__file__).resolve().parents[1] / "examples" / "risk_scoring"


def packet(site: str) -> Case:
    return Case.model_validate_json((PACKETS / f"{site}.json").read_bytes())


def test_open_requested_record():
    store = RecordStore(packet("F24"))

    result = store.get_records(ReadRequest(ids=["FS1"]))

    assert result[0].model_dump()["kind"] == "exhaust"


def test_unknown_record_fails():
    store = RecordStore(packet("B12"))

    with pytest.raises(RecordError, match="Unknown record IDs"):
        store.get_records(ReadRequest(ids=["BI1", "FS1"]))


def turn(content=None, calls=()):
    return ToolTurn.model_validate(
        dict(
            model="fixture",
            usage=dict(prompt_tokens=6, completion_tokens=3),
            message=dict(role="assistant", content=content, tool_calls=list(calls)),
        )
    )


def lookup(call_id, ids):
    return turn(
        calls=[
            dict(
                id=call_id,
                type="function",
                function=dict(name="get_records", arguments=json.dumps({"ids": ids})),
            )
        ]
    )


def scoring_model(
    exposure,
    cooking,
    suppression,
    exhaust,
    carrier,
    controls,
    loss_finding,
    loss_categories,
):
    def respond(messages, tools, schema):
        last = messages[-1]
        if last["role"] == "user":
            ids = list(dict.fromkeys([*cooking, *suppression, *exhaust, carrier]))
            return lookup("initial", ids)
        result = json.loads(last["content"])
        if last["tool_call_id"] == "initial":
            history = next(record for record in result if record["id"] == carrier)
            references = [ref.split(":")[1] for ref in history["references"]]
            return lookup("carrier_followup", references)

        # Use only records actually returned by the follow-up. An absent
        # attachment leaves the carrier listing as the sole loss citation.
        citations = [carrier]
        if isinstance(result, list):
            citations.extend(record["id"] for record in result)
        else:
            assert "Unknown record IDs" in result["error"]

        reason, missing = loss_finding
        findings = dict(
            cooking=dict(
                reason="Observed active equipment",
                evidence_ids=cooking,
                missing_evidence=None,
            ),
            suppression=dict(
                reason="Reviewed controls for active equipment",
                evidence_ids=suppression,
                missing_evidence="F1 field acceptance test"
                if len(controls) > 1
                else None,
            ),
            exhaust=dict(
                reason="Hood and duct cleaning documented",
                evidence_ids=exhaust,
                missing_evidence=None,
            ),
            losses=dict(
                reason=reason, evidence_ids=citations, missing_evidence=missing
            ),
        )
        scenarios = [
            dict(cooking=exposure, suppression=control, exhaust="current", losses=loss)
            for control in controls
            for loss in loss_categories
        ]
        return turn(json.dumps(dict(**findings, scenarios=scenarios)))

    model = Mock()
    model.tool_turn.side_effect = respond
    return model


@pytest.mark.parametrize(
    (
        "site",
        "exposure",
        "cooking",
        "suppression",
        "exhaust",
        "loss_ids",
        "controls",
        "loss_reason",
        "expected",
    ),
    [
        (
            "B12",
            "oven_reheat",
            ["BI1", "BA2"],
            ["BS1", "BT2"],
            ["BH1"],
            ["BL1", "BL0"],
            ["current"],
            "The current and predecessor carriers cover all three years with no occurrences.",
            [0],
        ),
        (
            "F24",
            "frying_wok_solid_fuel",
            ["FI1"],
            ["FI1", "FO2", "FD2"],
            ["FS1"],
            ["FL1", "FA1"],
            ["failed"],
            "The adjuster attributed C-118 to dishwasher steam with no ignition.",
            [14],
        ),
        (
            "D17",
            "frying_wok_solid_fuel",
            ["I41", "DI4"],
            ["I41", "W21"],
            ["H14"],
            ["L08", "DL7"],
            ["current", "failed"],
            "The current and pre-transfer runs cover all three years with no occurrences.",
            [4, 14],
        ),
    ],
)
def test_score_saved_packet(
    site,
    exposure,
    cooking,
    suppression,
    exhaust,
    loss_ids,
    controls,
    loss_reason,
    expected,
):
    case = packet(site)
    model = scoring_model(
        exposure,
        cooking,
        suppression,
        exhaust,
        loss_ids[0],
        controls,
        (loss_reason, None),
        ["zero"],
    )

    assessment = score_risk(case, model)

    assert (assessment.findings.losses.evidence_ids, assessment.possible_totals) == (
        loss_ids,
        expected,
    )


def test_missing_incident_disposition_leaves_fire_count_unresolved():
    case = packet("F24")
    carrier_batch = next(
        batch for batch in case.evidence if batch.provider == "loss-runs"
    )
    carrier_batch.records = [
        record for record in carrier_batch.records if record.id != "FA1"
    ]
    missing = "Adjuster disposition for occurrence C-118"
    model = scoring_model(
        "frying_wok_solid_fuel",
        ["FI1"],
        ["FI1", "FO2", "FD2"],
        ["FS1"],
        "FL1",
        ["failed"],
        (
            "The carrier lists one reopened smoke incident with an unconfirmed cause.",
            missing,
        ),
        ["zero", "one"],
    )

    assessment = score_risk(case, model)

    losses = assessment.findings.losses
    assert (
        losses.evidence_ids,
        losses.missing_evidence,
        assessment.possible_totals,
    ) == (["FL1"], missing, [14, 15])


def test_first_turn_contains_only_case_context_and_metadata():
    model = Mock()
    model.tool_turn.side_effect = TimeoutError()
    case = packet("B12")

    with pytest.raises(ScoringError):
        score_risk(case, model)
    first = json.loads(model.tool_turn.call_args_list[0].args[0][1]["content"])

    assert set(first["record_index"][0]) == {"id", "title", "provider", "available_at"}


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("premises", "does not match"),
        ("date", "Future record"),
        ("conflict", "Conflicting versions"),
    ],
)
def test_record_store_rejects_inconsistent_packet(change, error):
    from datetime import timedelta

    case = packet("B12")
    batch = case.evidence[0]
    record = batch.records[0]
    if change == "premises":
        batch.premises_id = "F24"
    elif change == "date":
        record.available_at = case.as_of + timedelta(days=1)
    else:
        batch.records.append(record.model_copy(update={"title": "Conflicting title"}))

    with pytest.raises(RecordError, match=error):
        RecordStore(case)


def test_identical_record_is_indexed_once():
    case = packet("B12")
    batch = case.evidence[0]
    record = batch.records[0]
    batch.records.append(record)

    store = RecordStore(case)

    assert [item["id"] for item in store.index].count(record.id) == 1


def test_scoring_requests_one_correction_for_invalid_findings():
    model = Mock()
    model.tool_turn.return_value = turn("{}")

    with pytest.raises(ScoringError, match="failed validation"):
        score_risk(packet("B12"), model)

    assert model.tool_turn.call_count == 2


def test_unknown_tool_returns_feedback_until_inspection_budget_expires():
    model = Mock()
    reply = lookup("lookup", ["BI1"])
    reply.message.tool_calls[0].function.name = "unknown"
    model.tool_turn.return_value = reply

    with pytest.raises(ScoringError, match="budget exhausted"):
        score_risk(packet("B12"), model)

    assert json.loads(model.tool_turn.call_args.args[0][-1]["content"]) == {
        "error": "Unknown scoring tool."
    }
