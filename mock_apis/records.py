"""Read the dated source fixtures for the underwriting evidence tools."""

import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).parent
type Row = dict[str, object]


class EvidenceResult(BaseModel):
    provider: str
    fixture_version: str
    premises_id: str
    as_of: date
    records: list[Row]


class UnknownRecord(LookupError):
    pass


class InvalidLossPeriod(ValueError):
    pass


def list_premises() -> dict[str, list[Row]]:
    """List insured premises and their location identifiers."""
    return {"records": json.loads((ROOT / "premises.json").read_text())}


def _records(source: str, premises_id: str, as_of: date) -> list[Row]:
    by_site: dict[str, list[Row]] = json.loads(
        (ROOT / source / "records.json").read_text()
    )
    if premises_id not in by_site:
        raise UnknownRecord("Unknown premises")
    return [
        row
        for row in by_site[premises_id]
        if str(row["available_at"]) <= as_of.isoformat()
    ]


def _result(
    source: str,
    premises_id: str,
    as_of: date,
    rows: list[Row],
    catalog: bool,
    query: str,
    document_ids: list[str] | None,
) -> EvidenceResult:
    terms = query.casefold().split()
    records: list[Row] = []
    for row in rows:
        if document_ids is not None and row["id"] not in document_ids:
            continue
        if terms:
            body = json.dumps(row, ensure_ascii=False).casefold()
            if not all(term in body for term in terms):
                continue
        if catalog:
            if not terms and row.get("attachment"):
                continue
            row = {key: row[key] for key in ("id", "title", "available_at")}
        records.append(row)
    return EvidenceResult(
        provider=source,
        fixture_version="2",
        premises_id=premises_id,
        as_of=as_of,
        records=records,
    )


def inspections(
    premises_id: str,
    as_of: date,
    catalog: bool = False,
    query: str = "",
    document_ids: list[str] | None = None,
) -> EvidenceResult:
    """Search dated inspections. Set catalog for titles or document_ids to open records."""
    return _result(
        "inspections",
        premises_id,
        as_of,
        _records("inspections", premises_id, as_of),
        catalog,
        query,
        document_ids,
    )


def service_records(
    premises_id: str,
    as_of: date,
    catalog: bool = False,
    query: str = "",
    document_ids: list[str] | None = None,
    system_id: str | None = None,
) -> EvidenceResult:
    """Search contractor records, optionally scoped to one equipment system."""
    rows = _records("service-records", premises_id, as_of)
    if system_id is not None:
        rows = [row for row in rows if row["system_id"] == system_id]
    return _result(
        "service-records", premises_id, as_of, rows, catalog, query, document_ids
    )


def loss_runs(
    premises_id: str,
    insured_id: str,
    as_of: date,
    covered_from: date,
    covered_through: date,
    catalog: bool = False,
    query: str = "",
    document_ids: list[str] | None = None,
) -> EvidenceResult:
    """Search carrier loss runs overlapping the requested insured coverage period."""
    if not covered_from <= covered_through <= as_of:
        raise InvalidLossPeriod("Invalid loss period")
    rows = _records("loss-runs", premises_id, as_of)
    if not any(
        site["id"] == premises_id and site["insured_id"] == insured_id
        for site in list_premises()["records"]
    ):
        raise UnknownRecord("Unknown insured at premises")
    matches = [
        row
        for row in rows
        if row["insured_id"] == insured_id
        and str(row["covered_from"]) <= covered_through.isoformat()
        and str(row["covered_through"]) >= covered_from.isoformat()
    ]
    return _result(
        "loss-runs", premises_id, as_of, matches, catalog, query, document_ids
    )
