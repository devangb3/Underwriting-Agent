"""Retry transient failures with exponential backoff up to the configured limit."""

from collections.abc import Callable
from time import sleep as default_sleep

from src import config


def backoff_delay(attempt: int, base: float | None = None) -> float:
    initial = config.RETRY_BACKOFF_SECONDS if base is None else base
    if initial <= 0:
        return 0.0
    return initial * (2**attempt)


def wait_before_retry(
    attempt: int,
    *,
    sleep: Callable[[float], None] = default_sleep,
    backoff: float | None = None,
) -> float:
    delay = backoff_delay(attempt, backoff)
    if delay > 0:
        sleep(delay)
    return delay


def with_retries[T](
    call: Callable[[], T],
    errors: tuple[type[Exception], ...],
    *,
    sleep: Callable[[float], None] = default_sleep,
    backoff: float | None = None,
) -> T:
    for attempt in range(config.MAX_RETRIES):
        try:
            return call()
        except errors:
            wait_before_retry(attempt, sleep=sleep, backoff=backoff)
    return call()
