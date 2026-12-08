"""Run restaurant applications through intake, enrichment, scoring and recommendation."""

import json
from argparse import ArgumentParser
from datetime import date
from pathlib import Path
from uuid import uuid4

from src.agents.recommendation.policy import (
    DEFAULT_POLICY_VERSION,
    PolicyError,
    load_policy,
)
from src.agents.risk_scoring.rubric import DEFAULT_RUBRIC, RubricError, get_rubric
from src.controllers.pipeline import run_review
from src.models.language_model import ModelError
from src.models.review import Review
from src.observability import configure_tracing, log_failure
from src.providers.review_models import review_models
from src.views.cli_limits import LIMITS, parse_with_limits


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "applications", nargs="+", type=Path, help="UTF-8 application text files"
    )
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--rubric", default=DEFAULT_RUBRIC.version)
    parser.add_argument("--policy", default=DEFAULT_POLICY_VERSION)
    with parse_with_limits(parser, *LIMITS) as args:
        try:
            rubric = get_rubric(args.rubric)
            policy = load_policy(args.policy)
            models = review_models()
        except (RubricError, PolicyError, ModelError) as error:
            parser.exit(2, f"{error}\n")
        configure_tracing()
        failed = False
        for path in args.applications:
            try:
                narrative = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                print(json.dumps({"file": str(path), "error": str(error)}), flush=True)
                failed = True
                continue
            case_id = str(uuid4())
            try:
                review = run_review(
                    narrative,
                    args.as_of,
                    models,
                    rubric=rubric,
                    policy=policy,
                    case_id=case_id,
                )
                result = review.model_dump(mode="json")
            except Exception as exc:
                log_failure("batch case", exc, case_id)
                result = Review(
                    case_id=case_id,
                    as_of=args.as_of,
                    escalation="An unexpected processing error requires an underwriter.",
                    failed_stage="intake",
                ).model_dump(mode="json")
            print(
                json.dumps({"file": str(path), **result}),
                flush=True,
            )
            failed |= result["failed_stage"] is not None
        if failed:
            parser.exit(1)


if __name__ == "__main__":
    main()
