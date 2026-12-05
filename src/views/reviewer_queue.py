"""Inspect and claim underwriting referrals from the local reviewer inbox."""

import json
from argparse import ArgumentParser

from src.models.review_queue import ReviewQueue
from src.observability import log_failure


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list", help="List unclaimed reviews")
    show = commands.add_parser("show", help="Read a review and its supporting material")
    show.add_argument("case_id")
    claim = commands.add_parser("claim", help="Assign a review to an operator")
    claim.add_argument("case_id")
    claim.add_argument("--reviewer", required=True)
    args = parser.parse_args()
    queue = ReviewQueue.from_env()
    try:
        if args.action == "list":
            for review in queue.pending():
                print(review.model_dump_json())
        elif args.action == "show":
            item = queue.get(args.case_id)
            if item is None:
                parser.exit(1, "Review item was not found.\n")
            print(item.model_dump_json(indent=2))
        elif not args.reviewer.strip():
            parser.error("A reviewer is required.")
        elif queue.claim(args.case_id, args.reviewer.strip()):
            print(
                json.dumps({"case_id": args.case_id, "reviewer": args.reviewer.strip()})
            )
        else:
            parser.exit(
                1, "The review item was not found or has already been claimed.\n"
            )
    except Exception as exc:
        log_failure("reviewer inbox", exc)
        parser.exit(1, "The reviewer inbox could not be read or updated.\n")


if __name__ == "__main__":
    main()
