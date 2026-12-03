"""Load intake model instructions."""

from functools import cache
from importlib.resources import files


@cache
def load_prompt(filename: str) -> str:
    return (
        files(__package__).joinpath(filename).read_text(encoding="utf-8").rstrip("\n")
    )
