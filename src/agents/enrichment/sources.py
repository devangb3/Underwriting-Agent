import re
from datetime import date

from pydantic import TypeAdapter, ValidationError

from src.agents.enrichment.models import Evidence, Premises
from src.models.domain import Application, PropertyField

UNIT = re.compile(
    r"(?:\b(?:suite\b|ste\b\.?|unit\b)\s*#?\s*|(?<!\w)#\s*)([a-z0-9-]+)\b", re.I
)

SOURCES = ("inspections", "service-records", "loss-runs")


class ResearchError(RuntimeError):
    pass


def resolve(application: Application, directory: dict[str, object]) -> Premises:
    try:
        sites = TypeAdapter(list[Premises]).validate_python(directory.get("records"))
    except ValidationError as error:
        raise ResearchError("Invalid premises directory.") from error
    address = application.property_details.get(PropertyField.PREMISES, "").casefold()
    matches = [
        s
        for s in sites
        if re.search(r"\b" + re.escape(s.id.casefold()) + r"\b", address)
        or re.search(r"\b" + re.escape(s.address.casefold()) + r"\b", address)
    ]
    supplied_suites = set(UNIT.findall(address))
    if (
        len(matches) != 1
        or supplied_suites - set(UNIT.findall(matches[0].address.casefold()))
        or matches[0].restaurant.casefold() != application.restaurant.casefold()
    ):
        raise ResearchError(
            "Confirm the insured name and exact premises ID or address before searching records."
        )
    return matches[0]


def validate_evidence(
    source: str,
    site: Premises,
    cutoff: date,
    params: dict[str, object],
    response: dict[str, object],
) -> Evidence:
    document_ids = params.get("document_ids")
    catalog = params.get("catalog", False)
    try:
        result = Evidence.model_validate(response)
        if (result.provider, result.premises_id, result.as_of) != (
            source,
            site.id,
            cutoff,
        ):
            raise ValueError
        for row in result.records:
            if (
                not isinstance(row.get("id"), str)
                or date.fromisoformat(str(row["available_at"])) > cutoff
            ):
                raise ValueError
            if isinstance(document_ids, list) and row["id"] not in document_ids:
                raise ValueError
            if catalog:
                if not isinstance(row.get("title"), str):
                    raise ValueError
                continue
            references = row.get("references", [])
            if not isinstance(references, list) or any(
                not isinstance(ref, str)
                or not re.fullmatch(
                    r"(inspections|service-records|loss-runs):[A-Za-z0-9_-]+", ref
                )
                for ref in references
            ):
                raise ValueError
            if source == "loss-runs":
                if (
                    row.get("insured_id") != site.insured_id
                    or not isinstance(row.get("occurrences"), list)
                    or date.fromisoformat(str(row["covered_from"]))
                    > date.fromisoformat(str(params["covered_through"]))
                    or date.fromisoformat(str(row["covered_through"]))
                    < date.fromisoformat(str(params["covered_from"]))
                ):
                    raise ValueError
            elif (
                not isinstance(row.get("system_id"), str)
                or date.fromisoformat(str(row["performed_at"])) > cutoff
            ):
                raise ValueError
        return result
    except (ValueError, KeyError) as error:
        raise ResearchError(f"Invalid evidence from {source}.") from error
