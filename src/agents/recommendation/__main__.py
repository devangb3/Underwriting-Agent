"""Review a saved case packet and its risk assessment."""

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path

from src.agents.recommendation.agent import recommendation_agent
from src.agents.recommendation.policy import (
    DEFAULT_POLICY_VERSION,
    PolicyError,
    load_policy,
)
from src.agents.risk_scoring.records import Case
from src.agents.risk_scoring.rubric import Assessment
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouter
from src.views.cli_limits import parse_with_limits

if __name__ == "__main__":
    configure_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("assessment", type=Path)
    parser.add_argument("--policy", default=DEFAULT_POLICY_VERSION)
    with parse_with_limits(parser, "max_recommendation_rounds") as args:
        try:
            policy = load_policy(args.policy)
        except PolicyError as error:
            parser.exit(2, f"{error}\n")
        key = os.getenv("OPENROUTER_API_KEY", "")
        result = recommendation_agent(
            Case.model_validate_json(args.packet.read_bytes()),
            Assessment.model_validate_json(args.assessment.read_bytes()),
            OpenRouter(key, "anthropic/claude-sonnet-5.5"),
            OpenRouter(key, "openai/gpt-6.2-sol"),
            policy=policy,
        )
        print(json.dumps(asdict(result), indent=2))
