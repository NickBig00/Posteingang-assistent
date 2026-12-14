"""Database commands of the command line interface: migrations and the legacy takeover.

`db-upgrade` creates a new database or brings it to the newest migration; `db-adopt` takes
over a local demo database from before Alembic once (docs/MIGRATIONS.md).
"""

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy import Engine

from app.core.db import engine as default_engine
from app.core.legacy_db import AdoptionError, DataStep, adopt_legacy_database
from app.core.migrations import (
    ADOPT_HINT,
    SchemaNotCurrentError,
    SchemaState,
    current_revision,
    head_revision,
    migrate,
    require_current_schema,
    schema_state,
)

COMMANDS = frozenset({"db-upgrade", "db-adopt", "db-status"})

STATE_LABELS = {
    SchemaState.EMPTY: "leer (noch keine Tabellen)",
    SchemaState.LEGACY: "aus der Zeit vor den Migrationen – einmalig „db-adopt“ ausführen",
    SchemaState.OUTDATED: "veraltet – „db-upgrade“ ausführen",
    SchemaState.UNKNOWN: "unbekannter, neuerer Stand",
    SchemaState.CURRENT: "aktuell",
}


def check_schema(engine: Engine) -> bool:
    """For other commands: print a clear message instead of working on a wrong schema."""
    try:
        require_current_schema(engine)
    except SchemaNotCurrentError as error:
        print(error, file=sys.stderr)
        return False
    return True


def main(argv: list[str], data_steps: Sequence[DataStep] = (), engine: Engine | None = None) -> int:
    engine = engine or default_engine
    parser = argparse.ArgumentParser(prog="app.cli", description="Datenbank")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("db-upgrade", help="Datenbank anlegen bzw. alle Migrationen ausführen")
    commands.add_parser("db-adopt", help="Demo-Datenbank aus der Zeit vor Alembic übernehmen")
    commands.add_parser("db-status", help="Stand der Datenbank anzeigen")
    args = parser.parse_args(argv)

    state = schema_state(engine)
    if args.command == "db-status":
        print(f"Datenbank: {STATE_LABELS[state]}")
        print(f"Revision: {current_revision(engine) or '–'} (neueste: {head_revision(engine)})")
        return 0
    if args.command == "db-upgrade":
        if state == SchemaState.LEGACY:
            print(f"Alte Demo-Datenbank: bitte einmalig „{ADOPT_HINT}“ ausführen.", file=sys.stderr)
            return 1
        if state == SchemaState.UNKNOWN:
            print(STATE_LABELS[state], file=sys.stderr)
            return 1
        before = current_revision(engine)
        migrate(engine)
        print(f"Datenbank auf Revision {head_revision(engine)} (vorher: {before or 'leer'}).")
        return 0
    try:
        report = adopt_legacy_database(engine, data_steps)
    except AdoptionError as error:
        print(error, file=sys.stderr)
        return 1
    print(
        f"Datenbank übernommen und als Revision {report.revision} markiert "
        f"({len(report.added_columns)} Spalten ergänzt, "
        f"{len(report.relaxed_columns)} Spalten optional gemacht)."
    )
    return 0
