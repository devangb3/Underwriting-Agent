"""Extract structured applicant claims from the latest intake input."""

from typing import Protocol

from src.agents.intake.prompts import load_prompt
from src.agents.intake.validation import validated_reply
from src.models.language_model import Completion, ModelDocument, StructuredModel
from src.models.schemas import IntakeTurnClaims, LlmResponse

TURN_INSTRUCTIONS = load_prompt("turn_system.txt")


class IntakeModel(StructuredModel, Protocol):
    def complete_document(
        self,
        *,
        instructions: str,
        text: str,
        document: ModelDocument,
        response_model: type[LlmResponse],
    ) -> Completion: ...


def extract_turn(
    context: str,
    model: IntakeModel,
    document: ModelDocument | None,
    *,
    incident_count: int,
) -> IntakeTurnClaims:
    def read(text: str) -> Completion:
        if document is None:
            return model.complete(
                instructions=TURN_INSTRUCTIONS,
                text=text,
                response_model=IntakeTurnClaims,
            )
        return model.complete_document(
            instructions=TURN_INSTRUCTIONS,
            text=text,
            document=document,
            response_model=IntakeTurnClaims,
        )

    return validated_reply(
        IntakeTurnClaims, context, read, {"incident_count": incident_count}
    )
