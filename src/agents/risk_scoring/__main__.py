"""Score one saved case packet."""

import argparse
import sys
from pathlib import Path

from src.agents.risk_scoring.agent import score_risk
from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, RubricError, get_rubric
from src.models.language_model import ModelError
from src.observability import configure_tracing
from src.providers.factory import create_tool_model
from src.providers.s3_results import ResultStoreError, results_store_from_env
from src.views.cli_limits import parse_with_limits

if __name__ == "__main__":
    configure_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--rubric", default=DEFAULT_RUBRIC.version)
    parser.add_argument(
        "--provider",
        default=None,
        help="Model provider (bedrock, ollama, openrouter; defaults to MODEL_PROVIDER).",
    )
    with parse_with_limits(parser, "max_retries", "max_scoring_turns") as args:
        try:
            rubric = get_rubric(args.rubric)
            model = create_tool_model(args.provider)
            store = results_store_from_env()
        except (RubricError, ModelError, ResultStoreError) as error:
            parser.exit(2, f"{error}\n")
        case = Case.model_validate_json(args.packet.read_bytes())
        assessment = score_risk(case, model, rubric=rubric)
        print(assessment.model_dump_json(indent=2))
        if store is not None:
            try:
                uri = store.save(assessment)
            except ResultStoreError as error:
                parser.exit(1, f"{error}\n")
            print(f"Saved assessment to {uri}", file=sys.stderr)
