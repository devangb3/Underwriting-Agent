"""Durable work items for the local underwriting reviewer inbox."""

import json
from collections.abc import Generator
from contextlib import closing, contextmanager
from os import getenv
from pathlib import Path
from sqlite3 import Connection, connect

from pydantic import BaseModel

from src.models.review import Review


class ReviewConflict(ValueError):
    """The case ID already belongs to a different submission."""


class ReviewItem(BaseModel):
    review: Review
    submission: dict[str, object]
    evidence: dict[str, object] | None
    reviewer: str | None


class ReviewQueue:
    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def from_env(cls) -> "ReviewQueue":
        return cls(Path(getenv("UNDERWRITING_REVIEW_DB", "data/intake/review.sqlite3")))

    @contextmanager
    def _connect(self) -> Generator[Connection, None, None]:
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with closing(connect(self.path, timeout=2)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS reviewer_items (
                    case_id TEXT PRIMARY KEY,
                    submission TEXT NOT NULL,
                    evidence TEXT,
                    review TEXT NOT NULL,
                    reviewer TEXT
                )
                """)
            yield db

    @staticmethod
    def _submission(submission: dict[str, object]) -> str:
        return json.dumps(submission, sort_keys=True, separators=(",", ":"))

    def find(self, case_id: str, submission: dict[str, object]) -> Review | None:
        if not self.path.exists():
            return None
        with self._connect() as db:
            return self._existing(db, case_id, self._submission(submission))

    @staticmethod
    def _existing(db: Connection, case_id: str, submission: str) -> Review | None:
        row = db.execute(
            "SELECT submission, review FROM reviewer_items WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        if row is None:
            return None
        if row[0] != submission:
            raise ReviewConflict("Use a new case ID for a changed submission.")
        return Review.model_validate_json(row[1])

    def enqueue(self, review: Review, submission: dict[str, object]) -> Review:
        queued = review.model_copy(update={"handoff_status": "queued"})
        body = self._submission(submission)
        evidence = review.evidence_snapshot
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO reviewer_items (case_id, submission, evidence, review)
                VALUES (?, ?, ?, ?) ON CONFLICT(case_id) DO NOTHING
                """,
                (
                    review.case_id,
                    body,
                    json.dumps(evidence) if evidence is not None else None,
                    queued.model_dump_json(),
                ),
            )
            existing = self._existing(db, review.case_id, body)
            if existing is None:
                raise RuntimeError(
                    "The reviewer item could not be read after insertion."
                )
        return existing

    def pending(self) -> list[Review]:
        with self._connect() as db:
            return [
                Review.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT review FROM reviewer_items WHERE reviewer IS NULL ORDER BY rowid"
                )
            ]

    def get(self, case_id: str) -> ReviewItem | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT submission, evidence, review, reviewer FROM reviewer_items WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            if row is None:
                return None
            return ReviewItem(
                submission=json.loads(row[0]),
                evidence=json.loads(row[1]) if row[1] is not None else None,
                review=Review.model_validate_json(row[2]),
                reviewer=row[3],
            )

    def claim(self, case_id: str, reviewer: str) -> bool:
        with self._connect() as db:
            result = db.execute(
                """
                UPDATE reviewer_items SET reviewer = ?
                WHERE case_id = ? AND (reviewer IS NULL OR reviewer = ?)
                """,
                (reviewer, case_id, reviewer),
            )
            return result.rowcount == 1
