"""Run restaurant applications through intake, enrichment, scoring and recommendation."""

import json
from argparse import ArgumentParser
from datetime import date
from pathlib import Path

from src.controllers.pipeline import run_review
from src.observability import configure_tracing
from src.providers.openrouter import OpenRouterError
from src.providers.review_models import review_models
from src.views.cli_limits import LIMITS, parse_with_limits


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "applications", nargs="+", type=Path, help="UTF-8 application text files"
    )
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    with parse_with_limits(parser, *LIMITS) as args:
        try:
            models = review_models()
        except OpenRouterError as error:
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
            review = run_review(narrative, args.as_of, models)
            print(
                json.dumps({"file": str(path), **review.model_dump(mode="json")}),
                flush=True,
            )
            failed |= review.failed_stage is not None
        if failed:
            parser.exit(1)


if __name__ == "__main__":
    main()
