"""SQLAlchemy 2 metadata base, session factory, and PostgreSQL readiness helpers."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from auditra.config import Settings, get_settings


class Base(DeclarativeBase):
    """Declarative base for Auditra AI SQLAlchemy models."""


def build_engine(settings: Settings | None = None) -> Engine:
    """Create a SQLAlchemy engine with bounded connection timeout for PostgreSQL."""
    resolved = settings or get_settings()
    connect_args: dict[str, int] = {}
    if resolved.database_url.startswith("postgresql"):
        connect_args["connect_timeout"] = resolved.db_connect_timeout_seconds

    return create_engine(
        resolved.database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy 2 session factory bound to the given engine."""
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


@contextmanager
def session_scope(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    """Provide a transactional session scope for CLI and background operations."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_ready(engine: Engine, timeout_ms: int = 2000) -> bool:
    """Run a bounded connectivity check against the configured database."""
    try:
        with engine.connect() as conn:
            if engine.dialect.name == "postgresql":
                with conn.begin():
                    # Bound the readiness query so a stalled DB never hangs health checks.
                    conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))
                    conn.execute(text("SELECT 1"))
            else:
                conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False
