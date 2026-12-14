"""One-time takeover of local demo databases from before Alembic (`db-adopt`, ROADMAP_pilot P2).

Before P2 the application patched the schema at every start: `create_all`, missing columns
added, NOT NULL constraints relaxed, the U6 image move. These helpers now run only once per old
database: they bring it to the schema of the models, then the database is marked as migrated.
From then on every schema change happens by migration (docs/MIGRATIONS.md).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import Enum

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import DDL, Column, Engine, inspect, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.engine import Connection
from sqlmodel import Session, SQLModel

from app.core.migrations import SchemaState, head_revision, schema_state, stamp
from app.core.models import AuditEntry

# Database-level guard: also blocks raw SQL and bulk statements that bypass the ORM.
_AUDIT_TABLE = AuditEntry.__tablename__
_SQLITE_AUDIT_TRIGGERS = [
    DDL(
        f"CREATE TRIGGER IF NOT EXISTS {_AUDIT_TABLE}_no_update BEFORE UPDATE ON {_AUDIT_TABLE} "
        "BEGIN SELECT RAISE(ABORT, 'audit entries are immutable'); END"
    ),
    DDL(
        f"CREATE TRIGGER IF NOT EXISTS {_AUDIT_TABLE}_no_delete BEFORE DELETE ON {_AUDIT_TABLE} "
        "BEGIN SELECT RAISE(ABORT, 'audit entries are immutable'); END"
    ),
]


def _sql_literal(column: Column[object], default: object) -> str | None:
    """SQL literal for a scalar Python default (enums as stored by SQLAlchemy: by name)."""
    if isinstance(default, Enum):
        value = default.name if isinstance(column.type, SAEnum) else str(default.value)
        return "'" + value.replace("'", "''") + "'"
    if isinstance(default, bool):
        return str(int(default))
    if isinstance(default, int | float):
        return str(default)
    if isinstance(default, str):
        return "'" + default.replace("'", "''") + "'"
    return None


def add_missing_columns(engine: Engine) -> list[str]:
    """Add columns that newer versions of the models define to existing tables.

    `create_all` only creates missing tables. This small additive step keeps existing local
    demo databases usable after a model gained a column; it never drops or changes columns.
    Returns the added columns as `table.column`.
    """
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    added: list[str] = []
    with engine.begin() as connection:
        for table in SQLModel.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                ddl_type = column.type.compile(dialect=engine.dialect)
                clause = f"ALTER TABLE {table.name} ADD COLUMN {column.name} {ddl_type}"
                literal = _sql_literal(column, getattr(column.default, "arg", None))
                if not column.nullable and literal is not None:
                    clause += f" NOT NULL DEFAULT {literal}"
                connection.execute(text(clause))
                added.append(f"{table.name}.{column.name}")
    return added


def relax_not_null_columns(engine: Engine) -> list[str]:
    """Make columns nullable that newer models declare optional (SQLite only).

    SQLite cannot drop a NOT NULL constraint with ALTER TABLE, so the affected table is rebuilt
    from the model: rename, create, copy the common columns, drop the old one. Data is kept.
    Returns the relaxed columns as `table.column`.
    """
    if engine.dialect.name != "sqlite":
        return []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    relaxed: list[str] = []
    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=OFF"))
        connection.commit()
        try:
            for table in SQLModel.metadata.sorted_tables:
                if table.name not in existing_tables or table.name == _AUDIT_TABLE:
                    continue
                present = {c["name"]: c for c in inspector.get_columns(table.name)}
                columns = [
                    c.name
                    for c in table.columns
                    if c.name in present and c.nullable and not present[c.name]["nullable"]
                ]
                if not columns:
                    continue
                old = f"_old_{table.name}"
                common = ", ".join(c.name for c in table.columns if c.name in present)
                with connection.begin():
                    connection.execute(text(f"ALTER TABLE {table.name} RENAME TO {old}"))
                    for index in table.indexes:
                        connection.execute(text(f"DROP INDEX IF EXISTS {index.name}"))
                    table.create(connection)
                    connection.execute(
                        # Names come from the model metadata, never from input.
                        text(f"INSERT INTO {table.name} ({common}) SELECT {common} FROM {old}")  # noqa: S608
                    )
                    connection.execute(text(f"DROP TABLE {old}"))
                relaxed += [f"{table.name}.{name}" for name in columns]
        finally:
            connection.execute(text("PRAGMA foreign_keys=ON"))
            connection.commit()
    return relaxed


def _create_audit_triggers(connection: Connection) -> None:
    for ddl in _SQLITE_AUDIT_TRIGGERS:
        connection.execute(ddl)


def schema_differences(engine: Engine) -> list[str]:
    """Differences between the database and the models (empty = schema matches the code)."""
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": False})
        return [str(diff) for diff in compare_metadata(context, SQLModel.metadata)]


class AdoptionError(RuntimeError):
    """The database cannot or need not be taken over."""


# Data steps of the modules that used to run at start-up (e.g. the U6 image move of social).
DataStep = Callable[[Session], object]


@dataclass
class AdoptionReport:
    added_columns: list[str] = field(default_factory=list)
    relaxed_columns: list[str] = field(default_factory=list)
    revision: str = ""


def adopt_legacy_database(engine: Engine, data_steps: Sequence[DataStep] = ()) -> AdoptionReport:
    """Bring a pre-Alembic database to the current schema and mark it as migrated.

    Data is kept: tables are only created, columns only added, tables rebuilt with all rows.
    The database is stamped with the newest revision only if its schema then matches the
    models exactly; otherwise nothing is stamped and the differences are reported.
    """
    state = schema_state(engine)
    if state != SchemaState.LEGACY:
        raise AdoptionError(
            "Keine Übernahme nötig: Die Datenbank ist leer oder wird bereits per Migration "
            "verwaltet (stattdessen „db-upgrade“ ausführen)."
        )
    SQLModel.metadata.create_all(engine)
    report = AdoptionReport(
        added_columns=add_missing_columns(engine), relaxed_columns=relax_not_null_columns(engine)
    )
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            _create_audit_triggers(connection)
    with Session(engine) as session:
        for step in data_steps:
            step(session)
    differences = schema_differences(engine)
    if differences:
        raise AdoptionError(
            "Die Datenbank weicht nach der Übernahme noch vom Datenmodell ab und wurde nicht "
            "als migriert markiert: " + "; ".join(differences)
        )
    report.revision = head_revision(engine)
    stamp(engine, report.revision)
    return report
