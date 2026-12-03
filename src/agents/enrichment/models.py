"""Source records, model responses, and the report returned by enrichment."""

from datetime import date

from pydantic import BaseModel

from src.models.schemas import ForbidExtra, LlmResponse


class Premises(BaseModel):
    id: str
    insured_id: str
    address: str
    restaurant: str


class Evidence(BaseModel):
    provider: str
    fixture_version: str
    premises_id: str
    as_of: date
    records: list[dict[str, object]]


class Summary(LlmResponse):
    openrouter_schema_name = "research_findings"
    findings: str
    evidence_ids: list[str]
    open_questions: list[str]


class Report(ForbidExtra):
    premises_id: str
    as_of: date
    evidence: list[Evidence]
    summary: Summary
    trace: list[dict[str, object]]
    missing_documents: list[str]
