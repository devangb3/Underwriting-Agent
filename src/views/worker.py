"""CLI entrypoint for running a durable underwriting stage worker."""

import signal
from argparse import ArgumentParser
from datetime import timedelta
from threading import Event
from typing import cast

from src.controllers.worker import (
    ALL_STAGES,
    PipelineStageExecutor,
    StageWorker,
    WorkerConfig,
)
from src.models.review import Stage
from src.observability import configure_tracing
from src.providers.postgres import (
    SqlAlchemyWorkflowStore,
    create_db_engine,
    database_url_from_env,
    init_db,
)
from src.providers.review_models import review_models
from src.views.cli_limits import LIMITS, parse_with_limits


def main() -> None:
    configure_tracing()
    parser = ArgumentParser(
        description="Run a durable underwriting stage worker backed by PostgreSQL."
    )
    parser.add_argument(
        "--stages",
        nargs="+",
        choices=ALL_STAGES,
        default=list(ALL_STAGES),
        help="Stages this worker claims (omit for all four stages, or pass one for a single-agent container).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Drain currently ready jobs and exit instead of polling continuously.",
    )
    parser.add_argument("--lease-seconds", type=int, default=60)
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--poll-interval", type=float, default=0.5)

    with parse_with_limits(parser, *LIMITS) as args:
        engine = create_db_engine(database_url_from_env())
        init_db(engine)
        store = SqlAlchemyWorkflowStore(engine)
        executor = PipelineStageExecutor(review_models())
        stages = tuple(cast(Stage, stage) for stage in args.stages)
        worker = StageWorker(
            store,
            executor,
            config=WorkerConfig(
                stages=stages,
                lease_ttl=timedelta(seconds=args.lease_seconds),
                max_attempts=args.max_attempts,
                max_workers=args.max_workers,
            ),
        )

        if args.once:
            processed = worker.drain()
            print(f"Processed {processed} job(s).", flush=True)
            return

        stop_event = Event()

        def _handle_stop(_signum: int, _frame: object) -> None:
            stop_event.set()

        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)
        print(
            f"Worker polling stages={','.join(stages)} (max_workers={args.max_workers})",
            flush=True,
        )
        worker.run_forever(stop_event, poll_interval_seconds=args.poll_interval)


if __name__ == "__main__":
    main()
