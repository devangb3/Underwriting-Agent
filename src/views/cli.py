from argparse import ArgumentParser

from src.agents.intake.agent import IntakeError
from src.controllers.pipeline import review_demo
from src.providers.openrouter import OpenRouter, OpenRouterError

DINER_APPLICATION_PROMPT = "I own Maple Diner. We had our fryer suppression system repaired on November 10, 2026"


def main() -> None:
    parser = ArgumentParser(description="Run the Maple Diner underwriting demo.")
    parser.add_argument(
        "--prompt",
        default=DINER_APPLICATION_PROMPT,
        help="Application text for intake.",
    )
    args = parser.parse_args()
    try:
        application, decision = review_demo(args.prompt, OpenRouter.from_env())
    except (IntakeError, OpenRouterError) as error:
        parser.exit(1, f"Intake failed: {error}\n")

    print(f"Example | {application.restaurant} | {decision}")
