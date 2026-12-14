"""Database engine and session handling. The schema comes from migrations (app.core.migrations)."""

import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, event
from sqlmodel import Session, create_engine

from app.core import members as _members  # noqa: F401 - registers the shared member table
from app.core import models as _models  # noqa: F401 - registers the audit tables
from app.core import users as _users  # noqa: F401 - registers the account tables

DEFAULT_DATABASE_URL = "sqlite:///./data/posteingang.db"


def _enable_sqlite_foreign_keys(dbapi_connection: object, _record: object) -> None:
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def make_engine(url: str | None = None) -> Engine:
    """Create an engine for `url` (default: env `DATABASE_URL` or local SQLite file)."""
    url = url or os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    connect_args: dict[str, object] = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        db_path = url.removeprefix("sqlite:///")
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine


engine = make_engine()


def get_session() -> Iterator[Session]:
    """FastAPI dependency yielding a database session."""
    with Session(engine) as session:
        yield session
