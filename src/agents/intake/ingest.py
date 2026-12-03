"""Extract structured applicant claims from the latest intake input."""

from typing import Protocol

from src.agents.intake.prompts import load_prompt
from src.models.language_model import Completion, ModelDocument, StructuredModel
from src.models.schemas import IntakeTurnClaims, LlmResponse, load_llm_json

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
    context: str, model: IntakeModel, document: ModelDocument | None
) -> IntakeTurnClaims:
    if document is None:
        completion = model.complete(
            instructions=TURN_INSTRUCTIONS,
            text=context,
            response_model=IntakeTurnClaims,
        )
    else:
        completion = model.complete_document(
            instructions=TURN_INSTRUCTIONS,
            text=context,
            document=document,
            response_model=IntakeTurnClaims,
        )
    return load_llm_json(IntakeTurnClaims, completion.content)
