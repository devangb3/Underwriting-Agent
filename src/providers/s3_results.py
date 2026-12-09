"""Store risk assessments as JSON objects in Amazon S3."""

import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Protocol

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from src.agents.risk_scoring.rubric import Assessment

DEFAULT_PREFIX = "risk-scoring"
DEFAULT_REGION = "us-east-1"


class ResultStoreError(RuntimeError):
    """The assessment store is misconfigured or the upload failed."""


class PutObjectClient(Protocol):
    """Minimal subset of the boto3 S3 client used by this store."""

    def put_object(self, **kwargs: object) -> Mapping[str, object]: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


class S3AssessmentStore:
    def __init__(
        self,
        bucket: str,
        prefix: str = DEFAULT_PREFIX,
        *,
        client: PutObjectClient,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._bucket = bucket.strip()
        if not self._bucket:
            raise ResultStoreError("Set RESULTS_BUCKET to a non-empty bucket name.")
        self._prefix = prefix.strip("/ ")
        self._client = client
        self._clock = clock

    @property
    def bucket(self) -> str:
        return self._bucket

    @property
    def prefix(self) -> str:
        return self._prefix

    def key_for(self, assessment: Assessment) -> str:
        """Return `<prefix>/<premises>/<as_of>/<UTC timestamp>.json`."""
        stamp = self._clock().strftime("%Y%m%dT%H%M%SZ")
        parts = [assessment.premises_id, assessment.as_of.isoformat(), f"{stamp}.json"]
        return "/".join([self._prefix, *parts] if self._prefix else parts)

    def save(self, assessment: Assessment) -> str:
        """Upload the assessment and return its `s3://` URI."""
        key = self.key_for(assessment)
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=assessment.model_dump_json(indent=2).encode(),
                ContentType="application/json",
            )
        except (BotoCoreError, ClientError) as error:
            raise ResultStoreError(
                f"Could not save assessment to s3://{self._bucket}/{key}: {error}"
            ) from error
        return f"s3://{self._bucket}/{key}"


def results_store_from_env() -> S3AssessmentStore | None:
    """Build a store from RESULTS_BUCKET, or return None when it is unset."""
    bucket = os.getenv("RESULTS_BUCKET", "").strip()
    if not bucket:
        return None
    region = (
        os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or DEFAULT_REGION
    )
    return S3AssessmentStore(
        bucket,
        os.getenv("RESULTS_PREFIX", DEFAULT_PREFIX),
        client=boto3.client("s3", region_name=region),
    )
