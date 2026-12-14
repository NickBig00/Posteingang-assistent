"""Alembic environment: the schema of all modules, run on the engine of the application.

`app.core.migrations` passes its engine in `config.attributes["engine"]`; the `alembic`
command line (new migrations, see docs/MIGRATIONS.md) uses env DATABASE_URL instead.
"""

from alembic import context
from sqlalchemy import Engine
from sqlmodel import SQLModel

# Register the tables of core and all modules with the shared metadata.
import app.core.db  # noqa: F401
import app.inbox.models  # noqa: F401
import app.social  # noqa: F401
from app.core.db import make_engine

target_metadata = SQLModel.metadata


def run_migrations() -> None:
    engine: Engine = context.config.attributes.get("engine") or make_engine()
    with engine.begin() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite cannot alter columns in place: Alembic rebuilds the table ("batch").
            render_as_batch=True,
            compare_type=True,
        )
        context.run_migrations()


run_migrations()
