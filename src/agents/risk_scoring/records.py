"""Case-scoped, read-only access to a saved evidence packet."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from src.models.schemas import ForbidExtra


class Record(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    title: str
    available_at: date


class Batch(BaseModel):
    fixture_version: str | None = None
    premises_id: str
    as_of: date
    provider: str
    records: list[Record]


class CaseSummary(BaseModel):
    findings: str
    evidence_ids: list[str]
    open_questions: list[str]


class Case(BaseModel):
    premises_id: str
    as_of: date
    summary: CaseSummary
    missing_documents: list[str]
    evidence: list[Batch]


class ReadRequest(ForbidExtra):
    ids: list[str] = Field(min_length=1)


class RecordError(ValueError):
    """An evidence packet or requested identifier is invalid."""


class RecordStore:
    def __init__(self, case: Case) -> None:
        self.records: dict[str, Record] = {}
        self.index: list[dict[str, str]] = []
        self.opened: set[str] = set()
        for batch in case.evidence:
            if (batch.premises_id, batch.as_of) != (case.premises_id, case.as_of):
                raise RecordError("Evidence batch does not match this review.")
            for record in batch.records:
                if record.available_at > case.as_of:
                    raise RecordError(f"Future record {record.id} in case packet.")
                if record.id in self.records:
                    if self.records[record.id] != record:
                        raise RecordError(f"Conflicting versions of {record.id}.")
                    continue
                self.records[record.id] = record
                self.index.append(
                    dict(
                        provider=batch.provider,
                        id=record.id,
                        title=record.title,
                        available_at=record.available_at.isoformat(),
                    )
                )

    def get_records(self, request: ReadRequest) -> list[Record]:
        unknown = set(request.ids) - self.records.keys()
        if unknown:
            raise RecordError(f"Unknown record IDs: {sorted(unknown)}")
        self.opened.update(request.ids)
        return [self.records[key] for key in request.ids]
