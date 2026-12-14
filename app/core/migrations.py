"""Schema changes with Alembic: create, upgrade and check the database schema.

The migrations live in `migrations/` (repository root). A new database is created from them
(`db-upgrade`); a local demo database from before Alembic is taken over once with `db-adopt`
(`app.core.legacy_db`). The application only starts on a database at the newest revision.
"""

from enum import StrEnum

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect

from app.core.config import PROJECT_ROOT

MIGRATIONS_DIR = PROJECT_ROOT / "migrations"
# Revision that describes the schema of the last version without Alembic (see legacy_db).
BASELINE_REVISION = "0001"
VERSION_TABLE = "alembic_version"
UPGRADE_HINT = "uv run python -m app.cli db-upgrade"
ADOPT_HINT = "uv run python -m app.cli db-adopt"


class SchemaState(StrEnum):
    EMPTY = "empty"  # no tables yet (e.g. new pilot server)
    LEGACY = "legacy"  # tables without Alembic version (demo database before P2)
    OUTDATED = "outdated"  # older revision than the code
    UNKNOWN = "unknown"  # revision the code does not know (newer code was rolled back?)
    CURRENT = "current"


class SchemaNotCurrentError(RuntimeError):
    """The database schema does not match the code; the message names the command to run."""


def alembic_config(engine: Engine) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.attributes["engine"] = engine
    return config


def head_revision(engine: Engine) -> str:
    head = ScriptDirectory.from_config(alembic_config(engine)).get_current_head()
    if head is None:
        raise RuntimeError("no migrations found")
    return head


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def migrate(engine: Engine, revision: str = "head") -> None:
    """Bring the schema to `revision` (default: newest). Existing data is kept."""
    command.upgrade(alembic_config(engine), revision)


def stamp(engine: Engine, revision: str) -> None:
    """Record `revision` as applied without running it (used when adopting a legacy database)."""
    command.stamp(alembic_config(engine), revision)


def schema_state(engine: Engine) -> SchemaState:
    tables = {t for t in inspect(engine).get_table_names() if not t.startswith("sqlite_")}
    if not tables:
        return SchemaState.EMPTY
    if VERSION_TABLE not in tables:
        return SchemaState.LEGACY
    current = current_revision(engine)
    script = ScriptDirectory.from_config(alembic_config(engine))
    if current == script.get_current_head():
        return SchemaState.CURRENT
    known = {rev.revision for rev in script.walk_revisions()}
    if current is not None and current not in known:
        return SchemaState.UNKNOWN
    return SchemaState.OUTDATED


def require_current_schema(engine: Engine) -> None:
    """Refuse to work on a database whose schema does not match the code (clear message)."""
    state = schema_state(engine)
    if state == SchemaState.CURRENT:
        return
    messages = {
        SchemaState.EMPTY: f"Die Datenbank ist leer. Bitte zuerst „{UPGRADE_HINT}“ ausführen.",
        SchemaState.OUTDATED: "Die Datenbank ist nicht auf dem aktuellen Stand. Bitte "
        f"„{UPGRADE_HINT}“ ausführen (vorher ein Backup anlegen).",
        SchemaState.LEGACY: "Die Datenbank stammt aus der Zeit vor den Migrationen. Bitte "
        f"einmalig „{ADOPT_HINT}“ ausführen (vorher eine Kopie der Datei anlegen).",
        SchemaState.UNKNOWN: "Die Datenbank hat einen neueren Stand als dieser Programmstand. "
        "Bitte den passenden Programmstand einspielen oder das Backup zurückspielen.",
    }
    raise SchemaNotCurrentError(messages[state])
