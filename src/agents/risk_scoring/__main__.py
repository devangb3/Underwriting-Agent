"""Score one saved case packet."""

import argparse
from pathlib import Path

from src.agents.risk_scoring.agent import score_risk
from src.agents.risk_scoring.records import Case
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouter

if __name__ == "__main__":
    configure_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    args = parser.parse_args()
    case = Case.model_validate_json(args.packet.read_bytes())
    print(score_risk(case, OpenRouter.from_env()).model_dump_json(indent=2))
