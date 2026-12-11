import json
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from pathlib import Path

import pytest

from src import config
from src.agents.risk_scoring.agent import ScoringError, score_risk
from src.agents.risk_scoring.records import Case, ReadRequest, RecordError, RecordStore
from src.agents.risk_scoring.rubric import POINTS, R1, Rubric, RubricError, get_rubric
from src.models.tool_chat import Message, ToolTurn

PACKETS = Path(__file__).resolve().parents[1] / "examples" / "risk_scoring"


def _packet(site: str) -> Case:
    return Case.model_validate_json((PACKETS / f"{site}.json").read_bytes())


def test_open_requested_record():
    store = RecordStore(_packet("F24"))

    result = store.get_records(ReadRequest(ids=["FS1"]))

    assert result[0].model_dump()["kind"] == "exhaust"


def test_unknown_record_fails():
    store = RecordStore(_packet("B12"))

    with pytest.raises(RecordError, match="Unknown record IDs"):
        store.get_records(ReadRequest(ids=["BI1", "FS1"]))


def _turn(content=None, calls=()):
    return ToolTurn.model_validate(
        dict(
            model="fixture",
            usage=dict(prompt_tokens=6, completion_tokens=3),
            message=dict(role="assistant", content=content, tool_calls=list(calls)),
        )
    )


def _lookup(call_id, ids):
    return _turn(
        calls=[
            dict(
                id=call_id,
                type="function",
                function=dict(name="get_records", arguments=json.dumps({"ids": ids})),
            )
        ]
    )


class _ToolModel:
    def __init__(self, respond: Callable[[list[Message]], ToolTurn]):
        self._respond = respond
        self.requests: list[list[Message]] = []

    def tool_turn(
        self,
        messages: list[Message],
        tools: list[Message],
        final_schema: Message,
        schema_name: str = "risk_findings",
    ) -> ToolTurn:
        self.requests.append(deepcopy(messages))
        return self._respond(messages)


def _offline(_messages: list[Message]) -> ToolTurn:
    raise TimeoutError


def _scoring_model(
    exposure,
    cooking,
    suppression,
    exhaust,
    carrier,
    controls,
    loss_finding,
    loss_categories,
):
    def respond(messages: list[Message]) -> ToolTurn:
        last = messages[-1]
        if last["role"] == "user":
            ids = list(dict.fromkeys([*cooking, *suppression, *exhaust, carrier]))
            return _lookup("initial", ids)
        result = json.loads(str(last["content"]))
        if last["tool_call_id"] == "initial":
            history = next(record for record in result if record["id"] == carrier)
            references = [ref.split(":")[1] for ref in history["references"]]
            return _lookup("carrier_followup", references)

        # Use only records actually returned by the follow-up. An absent
        # attachment leaves the carrier listing as the sole loss citation.
        citations = [carrier]
        if isinstance(result, list):
            citations.extend(record["id"] for record in result)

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
        return _turn(json.dumps(dict(**findings, scenarios=scenarios)))

    return _ToolModel(respond)


def _score_risk_with_saved_packet(
    site,
    exposure,
    cooking,
    suppression,
    exhaust,
    loss_ids,
    controls,
    loss_reason,
):
    case = _packet(site)
    model = _scoring_model(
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

    return assessment


SCORING_CASE_DATA = [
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
]
SCORING_CASE_IDS = ["bakery", "takeaway", "diner"]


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
    ),
    [case[:-1] for case in SCORING_CASE_DATA],
    ids=SCORING_CASE_IDS,
)
def test_score_risk_with_saved_packet_cites_loss_evidence(
    site,
    exposure,
    cooking,
    suppression,
    exhaust,
    loss_ids,
    controls,
    loss_reason,
):
    assessment = _score_risk_with_saved_packet(
        site,
        exposure,
        cooking,
        suppression,
        exhaust,
        loss_ids,
        controls,
        loss_reason,
    )

    assert assessment.findings.losses.evidence_ids == loss_ids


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
    SCORING_CASE_DATA,
    ids=SCORING_CASE_IDS,
)
def test_score_risk_with_saved_packet_computes_possible_totals(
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
    assessment = _score_risk_with_saved_packet(
        site,
        exposure,
        cooking,
        suppression,
        exhaust,
        loss_ids,
        controls,
        loss_reason,
    )

    assert assessment.possible_totals == expected


def _score_risk_with_missing_incident_disposition():
    case = _packet("F24")
    carrier_batch = next(
        batch for batch in case.evidence if batch.provider == "loss-runs"
    )
    carrier_batch.records = [
        record for record in carrier_batch.records if record.id != "FA1"
    ]
    missing = "Adjuster disposition for occurrence C-118"
    model = _scoring_model(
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

    return losses, missing, assessment, model


def test_score_risk_with_missing_incident_disposition_cites_carrier_record():
    losses, _, _, _ = _score_risk_with_missing_incident_disposition()

    assert losses.evidence_ids == ["FL1"]


def test_score_risk_with_missing_incident_disposition_describes_missing_evidence():
    losses, missing, _, _ = _score_risk_with_missing_incident_disposition()

    assert losses.missing_evidence == missing


def test_score_risk_with_missing_incident_disposition_computes_score_range():
    _, _, assessment, _ = _score_risk_with_missing_incident_disposition()

    assert assessment.possible_totals == [14, 15]


def test_score_risk_with_missing_incident_disposition_reports_unknown_record():
    _, _, _, model = _score_risk_with_missing_incident_disposition()
    feedback = json.loads(str(model.requests[-1][-1]["content"]))

    assert "Unknown record IDs" in feedback["error"]


def test_score_risk_on_provider_timeout_raises_scoring_error():
    model = _ToolModel(_offline)
    case = _packet("B12")

    with pytest.raises(ScoringError):
        score_risk(case, model)


def test_score_risk_on_first_turn_sends_metadata():
    model = _ToolModel(_offline)
    case = _packet("B12")

    with suppress(ScoringError):
        score_risk(case, model)
    first = json.loads(str(model.requests[0][1]["content"]))

    assert set(first["record_index"][0]) == {"id", "title", "provider", "available_at"}


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("premises", "does not match"),
        ("date", "Future record"),
        ("conflict", "Conflicting versions"),
    ],
    ids=["different-premises", "future-record", "conflicting-records"],
)
def test_record_store_rejects_inconsistent_packet(change, error):
    from datetime import timedelta

    case = _packet("B12")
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
    case = _packet("B12")
    batch = case.evidence[0]
    record = batch.records[0]
    batch.records.append(record)

    store = RecordStore(case)

    assert [item["id"] for item in store.index].count(record.id) == 1


def test_score_risk_with_invalid_findings_raises_scoring_error():
    model = _ToolModel(lambda _: _turn("{}"))

    with pytest.raises(ScoringError, match="failed validation"):
        score_risk(_packet("B12"), model)


def test_score_risk_with_invalid_findings_requests_corrections_up_to_limit():
    model = _ToolModel(lambda _: _turn("{}"))

    with suppress(ScoringError):
        score_risk(_packet("B12"), model)

    assert len(model.requests) == config.MAX_RETRIES + 1


def test_score_risk_with_unknown_tool_raises_at_budget_limit():
    reply = _lookup("lookup", ["BI1"])
    reply.message.tool_calls[0].function.name = "unknown"
    model = _ToolModel(lambda _: reply)

    with pytest.raises(ScoringError, match="budget exhausted"):
        score_risk(_packet("B12"), model)


def test_score_risk_with_unknown_tool_returns_feedback():
    reply = _lookup("lookup", ["BI1"])
    reply.message.tool_calls[0].function.name = "unknown"
    model = _ToolModel(lambda _: reply)

    with suppress(ScoringError):
        score_risk(_packet("B12"), model)

    assert json.loads(str(model.requests[-1][-1]["content"])) == {
        "error": "Unknown scoring tool."
    }


CUSTOM_RUBRIC = Rubric(
    version="R2",
    points={
        "cooking": {"oven_reheat": 1, "open_flame": 3, "frying_wok_solid_fuel": 6},
        "suppression": {"current": 0, "inapplicable": 0, "failed": 12},
        "exhaust": {"current": 0, "inapplicable": 0, "overdue_or_defective": 4},
        "losses": {"zero": 0, "one": 2, "two_or_more": 5},
    },
    instructions="Apply R2 weighting notes.",
)


def _score_bakery_with_custom_rubric():
    case = _packet("B12")
    model = _scoring_model(
        "oven_reheat",
        ["BI1", "BA2"],
        ["BS1", "BT2"],
        ["BH1"],
        "BL1",
        ["current"],
        ("Three claim-free years.", None),
        ["zero"],
    )

    assessment = score_risk(case, model, rubric=CUSTOM_RUBRIC)

    return assessment, model


def test_get_rubric_known_version_returns_rubric():
    rubric = get_rubric("R1")

    assert rubric == R1


def test_get_rubric_unknown_version_raises_rubric_error():
    with pytest.raises(RubricError, match="Unknown rubric version"):
        get_rubric("R99")


@pytest.mark.parametrize(
    ("version", "points", "instructions", "message"),
    [
        (" ", POINTS, None, "version must be non-empty"),
        (
            "R2",
            {k: v for k, v in POINTS.items() if k != "losses"},
            None,
            "missing factor 'losses'",
        ),
        (
            "R2",
            {**POINTS, "cooking": {"oven_reheat": 0, "open_flame": 2}},
            None,
            "missing category 'cooking.frying_wok_solid_fuel'",
        ),
        (
            "R2",
            {**POINTS, "losses": {"zero": -1, "one": 1, "two_or_more": 3}},
            None,
            "non-negative integer",
        ),
        (
            "R2",
            {**POINTS, "losses": {"zero": True, "one": 1, "two_or_more": 3}},
            None,
            "non-negative integer",
        ),
        ("R2", POINTS, "   ", "instructions must be non-empty"),
    ],
    ids=[
        "blank-version",
        "missing-factor",
        "missing-category",
        "negative-weight",
        "boolean-weight",
        "blank-instructions",
    ],
)
def test_rubric_invalid_config_raises_rubric_error(
    version, points, instructions, message
):
    with pytest.raises(RubricError, match=message):
        Rubric(version=version, points=points, instructions=instructions)


def test_score_risk_custom_rubric_records_rubric_version():
    assessment, _ = _score_bakery_with_custom_rubric()

    assert assessment.rubric == "R2"


def test_score_risk_custom_rubric_uses_custom_weights():
    assessment, _ = _score_bakery_with_custom_rubric()

    assert assessment.possible_totals == [1]


def test_score_risk_custom_rubric_appends_custom_instructions():
    _, model = _score_bakery_with_custom_rubric()

    assert "Apply R2 weighting notes." in str(model.requests[0][0]["content"])


def test_score_risk_custom_rubric_sends_rubric_version_in_request():
    _, model = _score_bakery_with_custom_rubric()
    payload = json.loads(str(model.requests[0][1]["content"]))

    assert payload["rubric"] == "R2"


def test_failed_fryer_without_repair_rejects_current_scenario():
    site, exposure, cooking, suppression, exhaust, losses, _, reason, _ = (
        SCORING_CASE_DATA[1]
    )

    with pytest.raises(ScoringError):
        _score_risk_with_saved_packet(
            site,
            exposure,
            cooking,
            suppression,
            exhaust,
            losses,
            ["current", "failed"],
            reason,
        )


def test_bakery_predecessor_gap_cannot_score_zero_losses():
    from src.agents.risk_scoring.evidence_rules import check_findings
    from src.agents.risk_scoring.rubric import AssessmentError

    case = _packet("B12")
    findings = _score_risk_with_saved_packet(*SCORING_CASE_DATA[0][:-1]).findings
    findings.losses.evidence_ids = ["BL1"]

    with pytest.raises(AssessmentError, match="2023-11-01"):
        check_findings(case, findings)
