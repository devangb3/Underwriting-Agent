"""Expose the loop budgets used by each command as optional CLI arguments."""

from argparse import ArgumentParser, ArgumentTypeError, Namespace
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from functools import partial

from src import config

# Each entry gives the minimum accepted value and the command-line help.
LIMITS = {
    "max_retries": (0, "Retries allowed after the initial attempt"),
    "max_research_turns": (1, "Model turns allowed per research investigation"),
    "max_research_tool_calls": (0, "Tool calls allowed per research investigation"),
    "max_scoring_turns": (1, "Model turns allowed per risk assessment"),
    "max_recommendation_rounds": (1, "Draft and evaluation rounds allowed per review"),
}


def _integer_at_least(value: str, minimum: int) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise ArgumentTypeError("must be an integer") from error
    if number < minimum:
        raise ArgumentTypeError(f"must be at least {minimum}")
    return number


@contextmanager
def parse_with_limits(
    parser: ArgumentParser, *names: str
) -> Generator[Namespace, None, None]:
    for name in names:
        minimum, description = LIMITS[name]
        parser.add_argument(
            "--" + name.replace("_", "-"),
            type=partial(_integer_at_least, minimum=minimum),
            default=getattr(config, name.upper()),
            help=f"{description} (default: %(default)s)",
        )
    args = parser.parse_args()
    with ExitStack() as restore:
        for name in names:
            setting = name.upper()
            restore.callback(setattr, config, setting, getattr(config, setting))
            setattr(config, setting, getattr(args, name))
        yield args
