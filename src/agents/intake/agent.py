from datetime import date

from src.agents.intake.errors import IntakeError
from src.agents.intake.prompts import load_prompt
from src.models.domain import Application
from src.models.language_model import Completion, StructuredModel
from src.models.schemas import ApplicationClaims, load_llm_json

INTAKE_INSTRUCTIONS = load_prompt("application_system.txt")


def intake_agent(raw: Application) -> Application:
    name = raw.restaurant.strip()
    if not name:
        raise ValueError("Restaurant name is required")
    return Application(name, raw.reported_repair, raw.incidents, raw.property_details)


def extract_application(
    narrative: str, model: StructuredModel
) -> tuple[Application, Completion]:
    if not narrative.strip():
        raise IntakeError("Application text is required.")
    completion = model.complete(
        instructions=INTAKE_INSTRUCTIONS,
        text=narrative,
        response_model=ApplicationClaims,
    )
    claims = load_llm_json(ApplicationClaims, completion.content)
    if claims.restaurant is None:
        raise IntakeError("Restaurant name is required.")
    name = claims.restaurant.strip()
    if not name:
        raise IntakeError("Restaurant name is required.")
    return Application(
        name,
        parse_repair_date(claims.reported_repair),
        tuple(claims.incidents),
        {item.field: item.answer for item in claims.property_details},
    ), completion


def parse_repair_date(repair: str | None) -> date | None:
    if repair is None:
        return None
    try:
        parsed = date.fromisoformat(repair)
    except ValueError as error:
        raise IntakeError("Reported repair date must be YYYY-MM-DD.") from error
    if parsed.isoformat() != repair:
        raise IntakeError("Reported repair date must be YYYY-MM-DD.")
    return parsed
