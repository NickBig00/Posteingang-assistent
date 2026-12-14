"""Backup commands of the command line interface (run inside the container by deploy/*.sh).

`backup-snapshot` writes a consistent snapshot, `backup-verify` checks one (hashes, SQLite
integrity), `backup-restore` puts one in place while the application is stopped.
"""

import argparse
import os
import sys
from pathlib import Path

from sqlalchemy import Engine

from app.core.backup import BackupError, SnapshotInfo, create_snapshot, restore_snapshot
from app.core.backup import verify_snapshot as verify
from app.core.db import DEFAULT_DATABASE_URL
from app.core.db import engine as default_engine
from app.core.storage import storage_dir

COMMANDS = frozenset({"backup-snapshot", "backup-verify", "backup-restore"})


def _describe(info: SnapshotInfo) -> str:
    return (
        f"Stand {info.created_at}, Schema-Revision {info.revision or '–'}, "
        f"{info.file_count} Dateien"
    )


def main(argv: list[str], engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="Backup")
    commands = parser.add_subparsers(dest="command", required=True)
    snapshot = commands.add_parser("backup-snapshot", help="Konsistenten Schnappschuss schreiben")
    snapshot.add_argument("target", type=Path)
    check = commands.add_parser("backup-verify", help="Schnappschuss prüfen")
    check.add_argument("snapshot", type=Path)
    restore = commands.add_parser(
        "backup-restore", help="Schnappschuss wiederherstellen (Anwendung vorher stoppen)"
    )
    restore.add_argument("snapshot", type=Path)
    restore.add_argument(
        "--ersetzen",
        action="store_true",
        help="vorhandene Daten beiseitelegen (umbenennen, nicht löschen) und ersetzen",
    )
    args = parser.parse_args(argv)
    database_url = os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    try:
        if args.command == "backup-snapshot":
            info = create_snapshot(
                engine or default_engine, database_url, storage_dir(), args.target
            )
            print(f"Schnappschuss geschrieben: {_describe(info)}.")
        elif args.command == "backup-verify":
            print(f"Schnappschuss vollständig und unverändert: {_describe(verify(args.snapshot))}.")
        else:
            info = restore_snapshot(
                args.snapshot, database_url, storage_dir(), replace=args.ersetzen
            )
            print(
                f"Wiederhergestellt: {_describe(info)}. Danach „db-upgrade“ ausführen, "
                "falls der Programmstand neuer ist, und die Anwendung starten."
            )
    except BackupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0
