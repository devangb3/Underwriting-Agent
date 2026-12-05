"""Score one saved case packet."""

import argparse
from pathlib import Path

from src.agents.risk_scoring.agent import score_risk
from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, RubricError, get_rubric
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouter
from src.views.cli_limits import parse_with_limits

if __name__ == "__main__":
    configure_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--rubric", default=DEFAULT_RUBRIC.version)
    with parse_with_limits(parser, "max_retries", "max_scoring_turns") as args:
        try:
            rubric = get_rubric(args.rubric)
        except RubricError as error:
            parser.exit(2, f"{error}\n")
        case = Case.model_validate_json(args.packet.read_bytes())
        print(
            score_risk(case, OpenRouter.from_env(), rubric=rubric).model_dump_json(
                indent=2
            )
        )
