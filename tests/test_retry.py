import pytest

from src import config
from src.retry import backoff_delay, wait_before_retry, with_retries


@pytest.mark.parametrize(
    ("attempt", "expected"),
    [(0, 0.5), (1, 1.0), (2, 2.0)],
    ids=["first-retry", "second-retry", "third-retry"],
)
def test_backoff_delay_doubles_per_attempt(attempt: int, expected: float) -> None:
    delay = backoff_delay(attempt, base=0.5)

    assert delay == pytest.approx(expected)


@pytest.mark.parametrize(
    "base",
    [0.0, -1.0],
    ids=["zero", "negative"],
)
def test_backoff_delay_nonpositive_base_returns_zero(base: float) -> None:
    delay = backoff_delay(2, base=base)

    assert delay == 0.0


def test_wait_before_retry_zero_backoff_skips_sleep() -> None:
    def _unexpected_sleep(seconds: float) -> None:
        raise AssertionError(f"sleep must not run, got {seconds}")

    delay = wait_before_retry(0, sleep=_unexpected_sleep, backoff=0.0)

    assert delay == 0.0


def test_with_retries_first_attempt_succeeds_without_sleeping() -> None:
    def _unexpected_sleep(seconds: float) -> None:
        raise AssertionError(f"sleep must not run, got {seconds}")

    result = with_retries(
        lambda: "ok",
        (TimeoutError,),
        sleep=_unexpected_sleep,
        backoff=0.5,
    )

    assert result == "ok"


def test_with_retries_transient_error_recovers_after_retry() -> None:
    attempts = 0
    delays: list[float] = []

    def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("temporary outage")
        return "recovered"

    result = with_retries(
        _flaky,
        (TimeoutError,),
        sleep=delays.append,
        backoff=0.5,
    )

    assert result == "recovered"


def test_with_retries_transient_error_waits_with_exponential_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config, "MAX_RETRIES", 3)
    attempts = 0
    delays: list[float] = []

    def _flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts <= 3:
            raise TimeoutError("temporary outage")
        return "recovered"

    with_retries(_flaky, (TimeoutError,), sleep=delays.append, backoff=0.5)

    assert delays == [0.5, 1.0, 2.0]


def test_with_retries_persistent_error_raises_after_budget_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config, "MAX_RETRIES", 2)
    delays: list[float] = []

    def _always_fails() -> str:
        raise TimeoutError("provider unavailable")

    with pytest.raises(TimeoutError, match="provider unavailable"):
        with_retries(
            _always_fails,
            (TimeoutError,),
            sleep=delays.append,
            backoff=0.5,
        )


def test_with_retries_unlisted_error_propagates_without_sleeping() -> None:
    def _unexpected_sleep(seconds: float) -> None:
        raise AssertionError(f"sleep must not run, got {seconds}")

    def _bad_input() -> str:
        raise ValueError("invalid payload")

    with pytest.raises(ValueError, match="invalid payload"):
        with_retries(
            _bad_input,
            (TimeoutError,),
            sleep=_unexpected_sleep,
            backoff=0.5,
        )
