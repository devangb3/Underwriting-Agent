"""Pydantic models for LLM structured output and intake API payloads."""

from datetime import date
from typing import Annotated, ClassVar, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
)

from src.agents.intake.errors import IntakeError
from src.models.domain import PropertyField

IncidentAccount = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

type JsonObject = dict[str, object]
type IntakeField = Literal["restaurant", "repair", "incidents"] | PropertyField


class ForbidExtra(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LlmResponse(ForbidExtra):
    openrouter_schema_name: ClassVar[str]


class PropertyAnswer(ForbidExtra):
    field: PropertyField
    answer: IncidentAccount


class IncidentUpdate(ForbidExtra):
    index: Annotated[int, Field(strict=True, ge=0)]
    account: IncidentAccount


class ApplicationClaims(LlmResponse):
    openrouter_schema_name = "application_claims"

    restaurant: str | None
    property_details: list[PropertyAnswer]
    incidents: list[IncidentAccount]
    reported_repair: (
        Annotated[
            str, Field(json_schema_extra={"pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"})
        ]
        | None
    )


class IntakeTurnClaims(LlmResponse):
    openrouter_schema_name = "intake_turn"

    action: Literal["collect", "decline"]

    restaurant: str | None
    property_details: list[PropertyAnswer]
    incidents: list[IncidentAccount]
    incident_updates: list[IncidentUpdate]
    repair: str | None

    @field_validator("incident_updates")
    @classmethod
    def valid_incident_updates(
        cls, updates: list[IncidentUpdate], info: ValidationInfo
    ) -> list[IncidentUpdate]:
        indexes = {update.index for update in updates}
        if len(indexes) != len(updates):
            raise ValueError("Return at most one update per existing incident.")
        if info.context and any(
            index >= info.context["incident_count"] for index in indexes
        ):
            raise ValueError(
                "Use a zero-based index of an incident in the supplied draft."
            )
        return updates

    @field_validator("repair")
    @classmethod
    def valid_repair(cls, value: str | None) -> str | None:
        if value is None or value in ("unknown", "date_needed", "not_repaired"):
            return value
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError(
                "Use a stated repair date in YYYY-MM-DD format or the applicable repair status."
            ) from error
        if parsed.isoformat() != value:
            raise ValueError("Use YYYY-MM-DD for a repair date.")
        return value

    @field_validator("restaurant")
    @classmethod
    def valid_name(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= len(value.strip()) <= 200:
            raise ValueError("Use a restaurant name of 1 to 200 characters or null.")
        return value

    @field_validator("property_details")
    @classmethod
    def distinct_fields(cls, value: list[PropertyAnswer]) -> list[PropertyAnswer]:
        if len({item.field for item in value}) != len(value):
            raise ValueError(
                "Combine all statements about each property field into one answer."
            )
        return value


class IntakeQuestion(LlmResponse):
    openrouter_schema_name = "intake_question"

    field: IntakeField
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        Field(
            description="A brief applicant-facing question about the selected field and applicable equipment. Allow unknown or inapplicable answers."
        )
    )

    @field_validator("field")
    @classmethod
    def eligible_field(cls, value: IntakeField, info: ValidationInfo) -> IntakeField:
        if info.context and value not in info.context["unresolved"]:
            raise ValueError(
                f"Choose an unresolved, applicable field from {info.context['unresolved']}."
            )
        return value


class ClaimPayload(ForbidExtra):
    value: str | None
    alternative: str | None


class DraftPayload(ForbidExtra):
    property_details: dict[PropertyField, ClaimPayload] = {}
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


QUESTION_TOPICS: dict[IntakeField, str] = {
    "restaurant": "Applicant's restaurant name",
    "incidents": "Applicant's account of events, including an explicit statement of no incidents",
    "repair": "Stated date of the suppression repair, or explicit uncertainty",
    PropertyField.PREMISES: "Site identifier or covered address and suite",
    PropertyField.COOKING_EQUIPMENT: "Active appliances, cooking methods and line identifiers",
    PropertyField.FIRE_CONTROLS: "Protection serving the equipment actually reported",
    PropertyField.INSPECTION_TEST: "Affected line, inspection date, result and open defects",
    PropertyField.EXHAUST_SERVICE: "Hood and duct service, scope and date",
    PropertyField.LOSS_HISTORY: "Reported losses or explicit loss-free history",
    PropertyField.LOSS_PERIOD: "Period covered by the history, normally three years or since opening",
    PropertyField.POST_REPAIR_TEST: "Repaired line, subsequent functional test date and result, if known",
}


def intake_question_schema(unresolved: list[IntakeField]) -> JsonObject:
    schema = openrouter_json_schema(IntakeQuestion)
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return schema
    properties["field"] = {
        "type": "string",
        "enum": unresolved,
        "description": "\n".join(
            f"{key}: {QUESTION_TOPICS[key]}" for key in unresolved
        ),
    }
    return schema


def load_llm_json[TModel: BaseModel](model: type[TModel], content: str) -> TModel:
    try:
        return model.model_validate_json(content)
    except ValidationError as error:
        if any(issue["type"] == "json_invalid" for issue in error.errors()):
            raise IntakeError("Intake returned invalid JSON.") from error
        raise IntakeError("Intake returned invalid application claims.") from error
