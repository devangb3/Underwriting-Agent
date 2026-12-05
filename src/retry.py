"""Retry transient failures with exponential backoff up to the configured limit."""

from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from time import monotonic
from time import sleep as default_sleep

from src import config

_deadline: ContextVar[float | None] = ContextVar("case_deadline", default=None)


class CaseDeadlineExceeded(TimeoutError):
    """The elapsed time available to this case has been used."""


def case_timeout(limit: float) -> float:
    deadline = _deadline.get()
    if deadline is None:
        return limit
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise CaseDeadlineExceeded("The case exceeded its review time budget.")
    return min(limit, remaining)


def check_deadline() -> None:
    case_timeout(float("inf"))


def with_case_deadline[**P, T](call: Callable[P, T]) -> Callable[P, T]:
    @wraps(call)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        token = _deadline.set(monotonic() + config.MAX_REVIEW_SECONDS)
        try:
            return call(*args, **kwargs)
        finally:
            _deadline.reset(token)

    return run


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
    delay = case_timeout(backoff_delay(attempt, backoff))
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
        check_deadline()
        try:
            return call()
        except CaseDeadlineExceeded:
            raise
        except errors:
            wait_before_retry(attempt, sleep=sleep, backoff=backoff)
    check_deadline()
    return call()
