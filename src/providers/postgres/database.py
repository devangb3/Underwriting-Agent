"""Database engine factory and startup table initialization.

Defaults to local/Docker Compose PostgreSQL via DATABASE_URL.
To migrate to Amazon RDS PostgreSQL, point DATABASE_URL (e.g., via AWS Secrets
Manager in an ECS Task Definition) at the RDS endpoint without changing code.
"""

import os

from sqlalchemy import Engine, create_engine

from src.providers.postgres.orm import Base

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://underwriting:underwriting@127.0.0.1:5432/underwriting"
)


def database_url_from_env() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def create_db_engine(url: str | None = None) -> Engine:
    resolved = database_url_from_env() if url is None else url
    return create_engine(resolved, pool_pre_ping=True, future=True)


def init_db(engine: Engine) -> None:
    """Create workflow tables if they do not already exist."""
    Base.metadata.create_all(engine)
