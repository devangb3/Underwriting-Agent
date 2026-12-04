import json
from datetime import date

from src.agents.intake.errors import IntakeError
from src.agents.intake.prompts import load_prompt
from src.models.domain import Application
from src.models.language_model import Completion, StructuredModel
from src.models.schemas import ApplicationClaims, load_llm_json
from src.observability import observed
from src.providers.openrouter import OpenRouterError

INTAKE_INSTRUCTIONS = load_prompt("application_system.txt")


@observed("intake.extract_application", "AGENT", "narrative")
def extract_application(
    narrative: str, model: StructuredModel
) -> tuple[Application, Completion]:
    if not narrative.strip():
        raise IntakeError("Application text is required.")
    request = narrative
    for attempt in range(2):
        try:
            completion = model.complete(
                instructions=INTAKE_INSTRUCTIONS,
                text=request,
                response_model=ApplicationClaims,
            )
        except (OpenRouterError, TimeoutError):
            if attempt:
                raise
            continue
        try:
            application = application_from_reply(completion.content)
            return application, completion
        except IntakeError as error:
            if attempt:
                raise
            request = json.dumps(
                {
                    "application": narrative,
                    "validation_feedback": str(error),
                    "task": "Correct the extraction using only the original application.",
                }
            )
    raise AssertionError("Validation loop ended without a result")


def application_from_reply(content: str) -> Application:
    claims = load_llm_json(ApplicationClaims, content)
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
    )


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
