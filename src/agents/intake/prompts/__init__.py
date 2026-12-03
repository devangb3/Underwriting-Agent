"""Load intake prompts and fill their runtime values."""

import json
from functools import cache
from importlib.resources import files
from string import Template


@cache
def load_prompt(filename: str) -> str:
    return (
        files(__package__).joinpath(filename).read_text(encoding="utf-8").rstrip("\n")
    )


def render_text_prompt(filename: str, **values: str) -> str:
    return Template(load_prompt(filename)).substitute(values)


def render_json_prompt(filename: str, **values: object) -> str:
    encoded = {
        key: json.dumps(value, ensure_ascii=False) for key, value in values.items()
    }
    return render_text_prompt(filename, **encoded)
