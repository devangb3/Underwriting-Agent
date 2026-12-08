"""SQLAlchemy 2.x ORM tables for durable underwriting jobs and handoffs."""

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.models.workflow import JsonObject

JSON_PAYLOAD = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """Declarative base for underwriting workflow tables."""


class CaseRow(Base):
    __tablename__ = "cases"

    case_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_submission: Mapped[JsonObject] = mapped_column(JSON_PAYLOAD, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ReviewRow(Base):
    __tablename__ = "reviews"

    case_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("cases.case_id", ondelete="CASCADE"), primary_key=True
    )
    review_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    final_decision: Mapped[JsonObject | None] = mapped_column(
        JSON_PAYLOAD, nullable=True
    )
    failed_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    escalation: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class StageJobRow(Base):
    __tablename__ = "stage_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["case_id", "review_version"],
            ["reviews.case_id", "reviews.review_version"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "case_id",
            "review_version",
            "stage",
            name="uq_stage_jobs_case_version_stage",
        ),
        Index("ix_stage_jobs_poll", "status", "stage", "next_run_at"),
    )

    job_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_id: Mapped[str] = mapped_column(String(36), nullable=False)
    review_version: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    input_payload: Mapped[JsonObject] = mapped_column(JSON_PAYLOAD, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    lease_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class StageHandoffRow(Base):
    __tablename__ = "stage_handoffs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["case_id", "review_version"],
            ["reviews.case_id", "reviews.review_version"],
            ondelete="CASCADE",
        ),
    )

    case_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    review_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    stage: Mapped[str] = mapped_column(String(32), primary_key=True)
    output_payload: Mapped[JsonObject] = mapped_column(JSON_PAYLOAD, nullable=False)
    committed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class StageAttemptRow(Base):
    __tablename__ = "stage_attempts"

    attempt_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stage_jobs.job_id", ondelete="CASCADE"), nullable=False
    )
    case_id: Mapped[str] = mapped_column(String(36), nullable=False)
    review_version: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    queue_wait_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
