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


@pytest.mark.parametrize(
    ("site", "ids", "cooking", "controls", "expected"),
    [
        ("B12", ["BI1", "BS1", "BH1", "BL0"], "oven_reheat", ["current"], [0]),
        (
            "F24",
            ["FI1", "FI1", "FS1", "FL1"],
            "frying_wok_solid_fuel",
            ["failed"],
            [14],
        ),
        (
            "D17",
            ["I41", "W21", "H14", "L08"],
            "frying_wok_solid_fuel",
            ["current", "failed"],
            [4, 14],
        ),
    ],
)
def test_score_saved_packet(site, ids, cooking, controls, expected):
    case = packet(site)
    fields = ["cooking", "suppression", "exhaust", "losses"]
    findings = {
        k: dict(
            reason="Reviewed scoped record",
            evidence_ids=[key],
            missing_evidence="F1 field test"
            if k == "suppression" and len(controls) > 1
            else None,
        )
        for k, key in zip(fields, ids, strict=True)
    }
    scenarios = [
        dict(cooking=cooking, suppression=c, exhaust="current", losses="zero")
        for c in controls
    ]
    lookup = dict(
        id="read",
        type="function",
        function=dict(name="get_records", arguments=json.dumps({"ids": ids})),
    )
    model = Mock()
    model.tool_turn.side_effect = [
        turn(calls=[lookup]),
        turn(json.dumps(dict(**findings, scenarios=scenarios))),
    ]

    assessment = score_risk(case, model)

    assert assessment.possible_totals == expected


def test_first_turn_contains_only_case_context_and_metadata():
    model = Mock()
    model.tool_turn.side_effect = TimeoutError()
    case = packet("B12")

    with pytest.raises(ScoringError):
        score_risk(case, model)
    first = json.loads(model.tool_turn.call_args_list[0].args[0][1]["content"])

    assert set(first["record_index"][0]) == {"id", "title", "provider", "available_at"}
