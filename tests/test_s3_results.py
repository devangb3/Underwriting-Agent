"""Unit tests for the S3 assessment store."""

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from botocore.exceptions import ClientError

from src.agents.risk_scoring.rubric import Assessment
from src.providers.s3_results import (
    DEFAULT_PREFIX,
    ResultStoreError,
    S3AssessmentStore,
    results_store_from_env,
)

ASSESSMENT = Assessment.model_validate_json(
    (
        Path(__file__).resolve().parents[1] / "examples/assessments/D17-nov4.json"
    ).read_bytes()
)
RUN_TIME = datetime(2026, 12, 9, 15, 6, 57, tzinfo=UTC)
EXPECTED_KEY = "risk-scoring/D17/2026-11-04/20261209T150657Z.json"


class _FakeS3Client:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.requests: list[dict[str, object]] = []
        self._error = error

    def put_object(self, **kwargs: object) -> Mapping[str, object]:
        self.requests.append(dict(kwargs))
        if self._error is not None:
            raise self._error
        return {"ETag": '"fixture"'}


def _store(
    client: _FakeS3Client, bucket: str = "assessments", prefix: str = DEFAULT_PREFIX
) -> S3AssessmentStore:
    return S3AssessmentStore(bucket, prefix, client=client, clock=lambda: RUN_TIME)


def _access_denied() -> ClientError:
    return ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "PutObject"
    )


def test_s3_store_save_returns_object_uri():
    store = _store(_FakeS3Client())

    uri = store.save(ASSESSMENT)

    assert uri == f"s3://assessments/{EXPECTED_KEY}"


def test_s3_store_save_writes_to_configured_bucket():
    client = _FakeS3Client()

    _store(client).save(ASSESSMENT)

    assert client.requests[0]["Bucket"] == "assessments"


def test_s3_store_save_keys_object_by_premises_date_and_run_time():
    client = _FakeS3Client()

    _store(client).save(ASSESSMENT)

    assert client.requests[0]["Key"] == EXPECTED_KEY


def test_s3_store_save_body_round_trips_to_assessment():
    client = _FakeS3Client()

    _store(client).save(ASSESSMENT)

    body = cast(bytes, client.requests[0]["Body"])
    assert Assessment.model_validate_json(body) == ASSESSMENT


def test_s3_store_save_marks_object_as_json():
    client = _FakeS3Client()

    _store(client).save(ASSESSMENT)

    assert client.requests[0]["ContentType"] == "application/json"


def test_s3_store_key_for_trims_slashes_from_prefix():
    store = _store(_FakeS3Client(), prefix="/team/scores/")

    key = store.key_for(ASSESSMENT)

    assert key == "team/scores/D17/2026-11-04/20261209T150657Z.json"


def test_s3_store_key_for_empty_prefix_starts_at_premises():
    store = _store(_FakeS3Client(), prefix="")

    key = store.key_for(ASSESSMENT)

    assert key == "D17/2026-11-04/20261209T150657Z.json"


def test_s3_store_blank_bucket_raises_result_store_error():
    with pytest.raises(ResultStoreError, match="RESULTS_BUCKET"):
        _store(_FakeS3Client(), bucket="  ")


def test_s3_store_client_error_raises_result_store_error():
    store = _store(_FakeS3Client(error=_access_denied()))

    with pytest.raises(ResultStoreError, match="AccessDenied"):
        store.save(ASSESSMENT)


def test_results_store_from_env_without_bucket_returns_none(monkeypatch):
    monkeypatch.delenv("RESULTS_BUCKET", raising=False)

    store = results_store_from_env()

    assert store is None


def test_results_store_from_env_blank_bucket_returns_none(monkeypatch):
    monkeypatch.setenv("RESULTS_BUCKET", "   ")

    store = results_store_from_env()

    assert store is None


def test_results_store_from_env_uses_bucket_variable(monkeypatch):
    monkeypatch.setenv("RESULTS_BUCKET", "team-assessments")
    monkeypatch.setenv("AWS_REGION", "us-east-1")

    store = results_store_from_env()

    assert getattr(store, "bucket", None) == "team-assessments"


def test_results_store_from_env_defaults_prefix(monkeypatch):
    monkeypatch.setenv("RESULTS_BUCKET", "team-assessments")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.delenv("RESULTS_PREFIX", raising=False)

    store = results_store_from_env()

    assert getattr(store, "prefix", None) == DEFAULT_PREFIX


def test_results_store_from_env_uses_prefix_variable(monkeypatch):
    monkeypatch.setenv("RESULTS_BUCKET", "team-assessments")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("RESULTS_PREFIX", "nightly")

    store = results_store_from_env()

    assert getattr(store, "prefix", None) == "nightly"
