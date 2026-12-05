"""Scope model-requested reads to the applicant and retain the evidence actually seen."""

import json
from dataclasses import dataclass, field
from datetime import date

from pydantic import StrictBool, ValidationError

from src.agents.enrichment.models import Evidence, Premises, Report, Summary
from src.agents.enrichment.sources import (
    SOURCES,
    resolve,
    validate_evidence,
)
from src.models.domain import Application
from src.models.evidence_gateway import EvidenceGateway, ToolArgumentError
from src.models.schemas import ForbidExtra
from src.models.tool_chat import ToolCall


class EvidenceQuery(ForbidExtra):
    premises_id: str
    as_of: str
    catalog: StrictBool = False
    query: str = ""
    document_ids: list[str] | None = None


class ServiceQuery(EvidenceQuery):
    system_id: str | None = None


class LossQuery(EvidenceQuery):
    insured_id: str
    covered_from: str
    covered_through: str


QUERIES: dict[str, type[EvidenceQuery]] = {
    "inspections": EvidenceQuery,
    "service_records": ServiceQuery,
    "loss_runs": LossQuery,
}


@dataclass
class Investigation:
    application: Application
    cutoff: date
    client: EvidenceGateway
    site: Premises | None = None
    evidence: list[Evidence] = field(default_factory=list)
    missing: set[str] = field(default_factory=set)
    searched: set[str] = field(default_factory=set)

    def execute(self, call: ToolCall) -> dict[str, object]:
        tool = call.function.name
        args = json.loads(call.function.arguments)
        if not isinstance(args, dict):
            raise ToolArgumentError("Tool arguments must be a JSON object.")
        if tool == "list_premises":
            if args:
                raise ToolArgumentError("The premises directory takes no arguments.")
            self.site = resolve(self.application, self.client.call(tool, args))
            return {"records": [self.site.model_dump()]}
        source = tool.replace("_", "-")
        query_type = QUERIES.get(tool)
        if query_type is None:
            raise ToolArgumentError(f"Unknown evidence tool {tool}.")
        if self.site is None:
            raise ToolArgumentError(
                "Identify the applicant with list_premises before accessing case records."
            )
        if (
            args.get("premises_id") != self.site.id
            or args.get("as_of") != self.cutoff.isoformat()
        ):
            raise ToolArgumentError(
                "Use the matched premises and the supplied review date."
            )
        if source == "loss-runs" and args.get("insured_id") != self.site.insured_id:
            raise ToolArgumentError("Use the matched insured ID.")
        try:
            query = query_type.model_validate(args)
            if isinstance(query, LossQuery):
                start = date.fromisoformat(query.covered_from)
                end = date.fromisoformat(query.covered_through)
                if not start <= end <= self.cutoff:
                    raise ValueError("Invalid loss period.")
        except (ValidationError, ValueError) as exc:
            raise ToolArgumentError(
                "Use valid fields and dates for this evidence tool."
            ) from exc
        args = query.model_dump(exclude_unset=True)
        data = self.client.call(tool, args)
        batch = validate_evidence(source, self.site, self.cutoff, args, data)
        self.searched.add(source)
        if not args.get("catalog"):
            self.evidence.append(batch)
            found = {row["id"] for row in batch.records}
            self.missing.update(
                f"{source}:{key}"
                for key in query.document_ids or []
                if key not in found
            )
        return data

    def finish(self, content: str) -> Report:
        summary = Summary.model_validate_json(content)
        if not self.site or not self.searched:
            raise ValueError(
                "Verify the premises and consult evidence before reporting."
            )
        ids = {str(row["id"]) for batch in self.evidence for row in batch.records}
        citations = set(summary.evidence_ids)
        if citations - ids or (ids and not citations):
            raise ValueError(
                f"Cite only opened documents. Available IDs are {sorted(ids)}."
            )
        for source in self.searched:
            source_ids = {
                str(row["id"])
                for batch in self.evidence
                if batch.provider == source
                for row in batch.records
            }
            if source_ids and not citations.intersection(source_ids):
                raise ValueError(
                    f"Cite relevant evidence from {source}: {sorted(source_ids)}."
                )
        if (
            self.missing or len(self.searched) < len(SOURCES) or not ids
        ) and not summary.open_questions:
            raise ValueError("Identify outstanding evidence gaps in open_questions.")
        return Report(
            premises_id=self.site.id,
            as_of=self.cutoff,
            evidence=self.evidence,
            summary=summary,
            missing_documents=sorted(self.missing),
        )
