"""Run an independent evidence review from operator-supplied case details."""

from argparse import ArgumentParser
from datetime import date

from src.agents.enrichment.research import research
from src.agents.enrichment.sources import ResearchError
from src.models.domain import Application, PropertyField
from src.models.evidence_gateway import EvidenceError
from src.models.language_model import ModelError
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouter
from src.views.cli_limits import parse_with_limits


def main() -> None:
    configure_tracing()
    parser = ArgumentParser(
        description="Research a restaurant's underwriting evidence."
    )
    parser.add_argument("--restaurant", required=True)
    parser.add_argument("--premises", required=True, help="Premises ID or address")
    parser.add_argument("--reported-repair", type=date.fromisoformat)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    with parse_with_limits(
        parser, "max_retries", "max_research_turns", "max_research_tool_calls"
    ) as args:
        application = Application(
            restaurant=args.restaurant,
            reported_repair=args.reported_repair,
            property_details={PropertyField.PREMISES: args.premises},
        )
        try:
            report = research(application, args.as_of, OpenRouter.from_env())
        except (EvidenceError, ResearchError, ModelError) as error:
            parser.exit(1, f"Enrichment failed: {error}\n")
        print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
