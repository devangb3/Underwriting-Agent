"""Pydantic models for LLM structured output and intake API payloads."""

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from src.agents.intake.errors import IntakeError

IncidentAccount = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

type JsonObject = dict[str, object]
type IntakeField = Literal["restaurant", "repair", "incidents"]


class ForbidExtra(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LlmResponse(ForbidExtra):
    openrouter_schema_name: ClassVar[str]


class ApplicationClaims(LlmResponse):
    openrouter_schema_name = "application_claims"

    restaurant: str | None
    incidents: list[IncidentAccount]
    reported_repair: str | None


class IntakeTurnClaims(LlmResponse):
    openrouter_schema_name = "intake_turn"

    restaurant: str | None
    incidents: list[IncidentAccount]
    repair: str | None


class IntakeQuestion(LlmResponse):
    openrouter_schema_name = "intake_question"

    field: IntakeField
    text: str


class ClaimPayload(ForbidExtra):
    value: str | None
    alternative: str | None


class DraftPayload(ForbidExtra):
    restaurant: ClaimPayload
    incidents: tuple[IncidentAccount, ...] = ()
    repair: ClaimPayload


class AttachmentPayload(ForbidExtra):
    name: str
    base64: str


class QuestionPayload(ForbidExtra):
    field: IntakeField
    text: str


class IntakeRequestPayload(ForbidExtra):
    message: str
    draft: DraftPayload | None
    question: QuestionPayload | None = None
    attachment: AttachmentPayload | None


def openrouter_json_schema(model: type[LlmResponse]) -> JsonObject:
    return model.model_json_schema()


def intake_question_schema(unresolved: list[IntakeField]) -> JsonObject:
    schema = openrouter_json_schema(IntakeQuestion)
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return schema
    properties["field"] = {"type": "string", "enum": unresolved}
    return schema


def load_llm_json[TModel: BaseModel](model: type[TModel], content: str) -> TModel:
    try:
        return model.model_validate_json(content)
    except ValidationError as error:
        if any(issue["type"] == "json_invalid" for issue in error.errors()):
            raise IntakeError("Intake returned invalid JSON.") from error
        raise IntakeError("Intake returned invalid application claims.") from error
