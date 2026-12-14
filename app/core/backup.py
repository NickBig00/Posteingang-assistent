"""Consistent backup snapshots and their restore (ROADMAP_pilot P5, docs/DEPLOYMENT.md).

A snapshot is a directory with
- `db/<name>.db`: the SQLite database, copied with SQLite's online backup function (consistent
  even while the application writes),
- `files/`: the stored files and images (STORAGE_DIR),
- `manifest.json`: time, schema revision and a SHA-256 hash per file.

Encryption, storage outside the server and retention are done by restic in `deploy/backup.sh`;
this module only produces and checks the content. Only SQLite is supported (PostgreSQL later).
"""

import hashlib
import json
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine

from app.core.migrations import SchemaState, current_revision, schema_state
from app.core.models import utcnow

MANIFEST = "manifest.json"
DB_DIR = "db"
FILES_DIR = "files"
FORMAT_VERSION = 1


class BackupError(RuntimeError):
    """The snapshot cannot be created, is damaged or cannot be restored."""


@dataclass(frozen=True)
class SnapshotInfo:
    created_at: str
    revision: str | None
    database: str
    file_count: int


def sqlite_path(database_url: str) -> Path:
    """File of a `sqlite:///…` URL; other databases are not supported yet."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix) or database_url == prefix:
        raise BackupError("Backups werden derzeit nur für eine SQLite-Datei unterstützt")
    path = database_url.removeprefix(prefix)
    if path == ":memory:":
        raise BackupError("Eine Datenbank im Arbeitsspeicher kann nicht gesichert werden")
    return Path(path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): _sha256(path)
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != MANIFEST
    }


def _integrity_ok(db_file: Path) -> bool:
    connection = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        return connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        connection.close()


def create_snapshot(
    engine: Engine, database_url: str, storage_dir: Path, target: Path, now: datetime | None = None
) -> SnapshotInfo:
    """Write a consistent snapshot of database and files into the new directory `target`."""
    source_db = sqlite_path(database_url)
    if not source_db.is_file():
        raise BackupError("Datenbankdatei nicht gefunden")
    if schema_state(engine) != SchemaState.CURRENT:
        raise BackupError("Die Datenbank ist nicht auf dem aktuellen Stand (erst db-upgrade)")
    if target.exists() and any(target.iterdir()):
        raise BackupError("Das Zielverzeichnis des Schnappschusses ist nicht leer")
    (target / DB_DIR).mkdir(parents=True, exist_ok=True)
    db_copy = target / DB_DIR / source_db.name
    source = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
    copy = sqlite3.connect(db_copy)
    try:
        source.backup(copy)  # online backup: consistent while the app keeps writing
    finally:
        copy.close()
        source.close()
    if not _integrity_ok(db_copy):
        raise BackupError("Integritätsprüfung der gesicherten Datenbank fehlgeschlagen")
    files = target / FILES_DIR
    if storage_dir.is_dir():
        shutil.copytree(storage_dir, files)
    else:
        files.mkdir()
    hashes = _hashes(target)
    info = SnapshotInfo(
        created_at=(now or utcnow()).isoformat(timespec="seconds"),
        revision=current_revision(engine),
        database=db_copy.relative_to(target).as_posix(),
        file_count=sum(1 for name in hashes if name.startswith(f"{FILES_DIR}/")),
    )
    manifest = {"format": FORMAT_VERSION, **info.__dict__, "sha256": hashes}
    (target / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return info


def verify_snapshot(snapshot: Path) -> SnapshotInfo:
    """Check completeness and hashes of a snapshot (e.g. after restic restore)."""
    manifest_file = snapshot / MANIFEST
    if not manifest_file.is_file():
        raise BackupError("manifest.json fehlt: kein vollständiger Schnappschuss")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT_VERSION:
        raise BackupError("Unbekanntes Format des Schnappschusses")
    expected: dict[str, str] = manifest["sha256"]
    actual = _hashes(snapshot)
    missing = sorted(set(expected) - set(actual))
    changed = sorted(name for name in expected if name in actual and actual[name] != expected[name])
    extra = sorted(set(actual) - set(expected))
    if missing or changed or extra:
        details = [
            f"{label}: {', '.join(names[:5])}"
            for label, names in (("fehlt", missing), ("verändert", changed), ("zusätzlich", extra))
            if names
        ]
        raise BackupError("Schnappschuss beschädigt – " + "; ".join(details))
    db_file = snapshot / manifest["database"]
    if not _integrity_ok(db_file):
        raise BackupError("Integritätsprüfung der gesicherten Datenbank fehlgeschlagen")
    return SnapshotInfo(
        created_at=manifest["created_at"],
        revision=manifest["revision"],
        database=manifest["database"],
        file_count=manifest["file_count"],
    )


def restore_snapshot(
    snapshot: Path,
    database_url: str,
    storage_dir: Path,
    *,
    replace: bool = False,
    now: datetime | None = None,
) -> SnapshotInfo:
    """Put database and files of a verified snapshot in place. The application must be stopped.

    Existing data is never deleted: without `replace` the restore is refused; with `replace`
    the current database file and storage directory are kept next to it with the suffix
    `.vor-wiederherstellung-<time>` until the operator removes them.
    """
    info = verify_snapshot(snapshot)
    target_db = sqlite_path(database_url)
    existing = [path for path in (target_db, storage_dir) if path.exists()]
    if existing and not replace:
        raise BackupError(
            "Ziel enthält bereits Daten. Mit --ersetzen werden sie beiseitegelegt (nicht gelöscht)."
        )
    stamp = (now or utcnow()).strftime("%Y%m%dT%H%M%S")
    for path in existing:
        path.rename(path.with_name(f"{path.name}.vor-wiederherstellung-{stamp}"))
    for suffix in ("-wal", "-shm", "-journal"):
        leftover = target_db.with_name(target_db.name + suffix)
        if leftover.exists():
            leftover.rename(leftover.with_name(f"{leftover.name}.vor-wiederherstellung-{stamp}"))
    target_db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(snapshot / info.database, target_db)
    shutil.copytree(snapshot / FILES_DIR, storage_dir)
    return info
