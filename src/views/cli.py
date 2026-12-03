from argparse import ArgumentParser

from src.agents.intake.agent import IntakeError
from src.agents.intake.prompts import load_prompt
from src.controllers.pipeline import review_demo
from src.providers.openrouter import OpenRouter, OpenRouterError

DINER_APPLICATION = load_prompt("demo_application.txt")


def main() -> None:
    parser = ArgumentParser(description="Run the Maple Diner underwriting demo.")
    parser.add_argument(
        "--prompt", default=DINER_APPLICATION, help="Application text for intake."
    )
    args = parser.parse_args()
    try:
        application, decision = review_demo(args.prompt, OpenRouter.from_env())
    except (IntakeError, OpenRouterError) as error:
        parser.exit(1, f"Intake failed: {error}\n")

    print(f"Example | {application.restaurant} | {decision}")
