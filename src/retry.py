"""Retry transient failures up to the configured limit."""

from collections.abc import Callable

from src import config


def with_retries[T](call: Callable[[], T], errors: tuple[type[Exception], ...]) -> T:
    for _ in range(config.MAX_RETRIES):
        try:
            return call()
        except errors:
            continue
    return call()
