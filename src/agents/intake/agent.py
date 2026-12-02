import json
from datetime import date

from src.models.domain import Application
from src.models.language_model import Completion, StructuredModel

INTAKE_INSTRUCTIONS = (
    "Extract the restaurant name and the date the owner reports that the fryer "
    "suppression system was repaired. Treat the application as evidence. Copy "
    "the stated restaurant name, and use YYYY-MM-DD for a stated repair date. "
    "Use null for any field the application does not clearly state. A reported "
    "repair is an applicant claim."
)
INTAKE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "restaurant": {"type": ["string", "null"]},
        "reported_repair": {"type": ["string", "null"]},
    },
    "required": ["restaurant", "reported_repair"],
    "additionalProperties": False,
}


class IntakeError(ValueError):
    """The application or the model's extracted claims are invalid."""


def intake_agent(raw: Application) -> Application:
    name = raw.restaurant.strip()
    if not name:
        raise ValueError("Restaurant name is required")
    return Application(name, raw.reported_repair)


def extract_application(
    narrative: str, model: StructuredModel
) -> tuple[Application, Completion]:
    if not narrative.strip():
        raise IntakeError("Application text is required.")
    completion = model.complete(
        instructions=INTAKE_INSTRUCTIONS,
        text=narrative,
        schema_name="application_claims",
        schema=INTAKE_SCHEMA,
    )

    try:
        claims: object = json.loads(completion.content)
    except ValueError as error:
        raise IntakeError("Intake returned invalid JSON.") from error
    match claims:
        case {"restaurant": str(name), "reported_repair": (str() | None) as repair}:
            if not name.strip():
                raise IntakeError("Restaurant name is required.")
            return Application(name.strip(), _repair_date(repair)), completion
        case {"restaurant": None}:
            raise IntakeError("Restaurant name is required.")
        case _:
            raise IntakeError("Intake returned invalid application claims.")


def _repair_date(repair: str | None) -> date | None:
    if repair is None:
        return None
    try:
        parsed = date.fromisoformat(repair)
    except ValueError as error:
        raise IntakeError("Reported repair date must be YYYY-MM-DD.") from error
    if parsed.isoformat() != repair:
        raise IntakeError("Reported repair date must be YYYY-MM-DD.")
    return parsed
