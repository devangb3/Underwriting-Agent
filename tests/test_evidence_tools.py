from datetime import date
from pathlib import Path

import pytest

from mock_apis import records

DAY = date(2026, 11, 11)
START = date(2023, 11, 1)
END = date(2026, 10, 31)


def test_directory_identifies_each_insured() -> None:
    directory = records.list_premises()

    assert {row["id"]: row["insured_id"] for row in directory["records"]} == {
        "D17": "INS-D17",
        "B12": "INS-B12",
        "F24": "INS-F24",
    }


def test_empty_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "premises.json").write_text("[]")
    monkeypatch.setattr(records, "ROOT", tmp_path)

    directory = records.list_premises()

    assert directory == {"records": []}


def test_open_inspection_by_id() -> None:
    evidence = records.inspections("D17", DAY, document_ids=["I41"])

    assert [row["control"] for row in evidence.records] == ["fail"]


def test_unknown_inspection_document_is_an_evidence_gap() -> None:
    evidence = records.inspections("D17", DAY, document_ids=["missing"])

    assert evidence.records == []


def test_filter_service_by_equipment() -> None:
    evidence = records.service_records("D17", DAY, system_id="P2")

    assert [row["id"] for row in evidence.records] == ["DP2"]


def test_future_service_document_is_hidden() -> None:
    evidence = records.service_records("D17", DAY, document_ids=["S22"])

    assert evidence.records == []


def test_loss_runs_include_both_carriers() -> None:
    evidence = records.loss_runs("D17", "INS-D17", DAY, START, END)

    assert {row["id"] for row in evidence.records} == {"DL7", "L08"}


@pytest.mark.parametrize(
    "start,end",
    [(END, START), (START, date(2027, 1, 1))],
    ids=["reversed-window", "overlong-window"],
)
def test_invalid_coverage_window(start: date, end: date) -> None:
    with pytest.raises(records.InvalidLossPeriod):
        records.loss_runs("D17", "INS-D17", DAY, start, end)


def test_other_insured_cannot_read_premises_losses() -> None:
    with pytest.raises(records.UnknownRecord, match="Unknown insured"):
        records.loss_runs("D17", "INS-F24", DAY, START, END)


@pytest.mark.parametrize("source", ["inspections", "service_records", "loss_runs"])
def test_unknown_premises(source: str) -> None:
    with pytest.raises(records.UnknownRecord, match="Unknown premises"):
        if source == "loss_runs":
            records.loss_runs("unknown", "INS-F24", DAY, START, END)
        elif source == "service_records":
            records.service_records("unknown", DAY)
        else:
            records.inspections("unknown", DAY)


def test_compose_host_is_allowed_on_configured_port():
    from mock_apis.server import create_server

    security = create_server(port=49999, host="evidence").settings.transport_security

    assert security and security.allowed_hosts == ["evidence:49999"]


def test_client_requires_structured_evidence(monkeypatch):
    from unittest.mock import Mock

    from mcp.types import CallToolResult

    from src.providers.evidence_mcp import EvidenceClient, EvidenceClientError

    client = EvidenceClient("http://localhost", Mock(), Mock())
    monkeypatch.setattr(
        client, "_request", Mock(return_value=CallToolResult(content=[]))
    )

    with pytest.raises(EvidenceClientError, match="no structured evidence"):
        client.call("list_premises", {})


@pytest.mark.parametrize(
    ("day", "expected"), [(3, []), (4, ["fail"])], ids=["before-retest", "at-retest"]
)
def test_november_retest_obeys_cutoff(day, expected):
    evidence = records.inspections("D17", date(2026, 11, day), document_ids=["DI5"])

    assert [row["control"] for row in evidence.records] == expected
