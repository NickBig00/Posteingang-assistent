"""Backups and restore (ROADMAP_pilot P5): snapshot, verification, restore, scripts."""

import json
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DatabaseError
from sqlmodel import Session, select

from app import cli as top_cli
from app.core import backup_cli
from app.core.backup import (
    BackupError,
    create_snapshot,
    restore_snapshot,
    sqlite_path,
    verify_snapshot,
)
from app.core.config import PROJECT_ROOT
from app.core.db import make_engine
from app.core.migrations import SchemaState, head_revision, migrate, schema_state
from app.core.models import AuditEntry
from app.core.users import Role, User, create_user

NOW = datetime(2026, 12, 14, 2, 15, tzinfo=UTC)
DEPLOY = PROJECT_ROOT / "deploy"


@pytest.fixture
def installation(tmp_path: Path) -> tuple[Engine, str, Path]:
    """A migrated database with data and a storage directory with an image."""
    db_file = tmp_path / "live" / "posteingang.db"
    url = f"sqlite:///{db_file}"
    engine = make_engine(url)
    migrate(engine)
    with Session(engine) as session:
        create_user(session, "erika.muster", "ein-langes-passwort", Role.EDITOR)
    storage = tmp_path / "live" / "raw"
    (storage / "social").mkdir(parents=True)
    (storage / "social" / "bild-1.png").write_bytes(b"\x89PNG fiktiv")
    return engine, url, storage


def _snapshot(installation: tuple[Engine, str, Path], target: Path) -> Path:
    engine, url, storage = installation
    create_snapshot(engine, url, storage, target, now=NOW)
    return target


def test_snapshot_contains_database_files_and_manifest(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    snapshot = _snapshot(installation, tmp_path / "snap")

    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["revision"] == head_revision(installation[0])
    assert manifest["created_at"] == "2026-12-14T02:15:00+00:00"
    assert manifest["file_count"] == 1
    assert set(manifest["sha256"]) == {"db/posteingang.db", "files/social/bild-1.png"}
    copy = sqlite3.connect(snapshot / "db" / "posteingang.db")
    assert copy.execute("SELECT username FROM user").fetchall() == [("erika.muster",)]
    copy.close()
    assert verify_snapshot(snapshot).file_count == 1


def test_snapshot_is_consistent_while_the_application_writes(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    engine, url, storage = installation
    stop = threading.Event()

    def write() -> None:
        with Session(engine) as session:
            counter = 0
            while not stop.is_set():
                counter += 1
                session.add(
                    User(username=f"schreiber{counter}", password_hash="x", role=Role.EDITOR)
                )
                session.commit()

    writer = threading.Thread(target=write)
    writer.start()
    try:
        info = create_snapshot(engine, url, storage, tmp_path / "snap", now=NOW)
    finally:
        stop.set()
        writer.join()
    assert info.revision == head_revision(engine)
    verify_snapshot(tmp_path / "snap")  # includes PRAGMA integrity_check


def test_snapshot_refuses_unsupported_or_outdated_databases(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match="nur für eine SQLite-Datei"):
        sqlite_path("postgresql://host/db")
    with pytest.raises(BackupError, match="Arbeitsspeicher"):
        sqlite_path("sqlite:///:memory:")
    url = f"sqlite:///{tmp_path / 'leer.db'}"
    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alt (id INTEGER)"))
    with pytest.raises(BackupError, match="nicht auf dem aktuellen Stand"):
        create_snapshot(engine, url, tmp_path, tmp_path / "snap")
    with pytest.raises(BackupError, match="nicht gefunden"):
        create_snapshot(engine, f"sqlite:///{tmp_path / 'fehlt.db'}", tmp_path, tmp_path / "x")


def test_snapshot_does_not_overwrite_an_existing_one(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    snapshot = _snapshot(installation, tmp_path / "snap")
    with pytest.raises(BackupError, match="nicht leer"):
        _snapshot(installation, snapshot)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda s: (s / "files" / "social" / "bild-1.png").write_bytes(b"anders"), "verändert"),
        (lambda s: (s / "files" / "social" / "bild-1.png").unlink(), "fehlt"),
        (lambda s: (s / "files" / "neu.txt").write_text("x"), "zusätzlich"),
        (lambda s: (s / "manifest.json").unlink(), "manifest.json fehlt"),
    ],
)
def test_damaged_snapshots_are_detected(
    installation: tuple[Engine, str, Path],
    tmp_path: Path,
    damage: object,
    message: str,
) -> None:
    snapshot = _snapshot(installation, tmp_path / "snap")
    damage(snapshot)  # type: ignore[operator]
    with pytest.raises(BackupError, match=message):
        verify_snapshot(snapshot)


def test_restore_into_an_empty_installation(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    snapshot = _snapshot(installation, tmp_path / "snap")
    target_db = tmp_path / "neu" / "posteingang.db"
    target_storage = tmp_path / "neu" / "raw"

    restore_snapshot(snapshot, f"sqlite:///{target_db}", target_storage)

    restored = make_engine(f"sqlite:///{target_db}")
    assert schema_state(restored) == SchemaState.CURRENT
    with Session(restored) as session:
        assert session.exec(select(User)).one().username == "erika.muster"
        assert session.exec(select(AuditEntry)).one().step == "account.user_create"
    assert (target_storage / "social" / "bild-1.png").read_bytes() == b"\x89PNG fiktiv"
    # The audit protection (triggers) comes back with the database.
    with pytest.raises(DatabaseError), restored.begin() as connection:
        connection.execute(text("DELETE FROM auditentry"))


def test_restore_never_deletes_existing_data(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    engine, url, storage = installation
    snapshot = _snapshot(installation, tmp_path / "snap")
    (storage / "spaeter.png").write_bytes(b"nach dem Backup")

    with pytest.raises(BackupError, match="bereits Daten"):
        restore_snapshot(snapshot, url, storage)

    engine.dispose()
    restore_snapshot(snapshot, url, storage, replace=True, now=NOW)

    live = sqlite_path(url).parent
    kept = sorted(p.name for p in live.iterdir() if "vor-wiederherstellung" in p.name)
    assert kept == [
        "posteingang.db.vor-wiederherstellung-20261214T021500",
        "raw.vor-wiederherstellung-20261214T021500",
    ]
    assert (live / "raw.vor-wiederherstellung-20261214T021500" / "spaeter.png").exists()
    assert not (storage / "spaeter.png").exists()


def test_restore_refuses_a_damaged_snapshot(
    installation: tuple[Engine, str, Path], tmp_path: Path
) -> None:
    snapshot = _snapshot(installation, tmp_path / "snap")
    (snapshot / "db" / "posteingang.db").write_bytes(b"kaputt")
    target = tmp_path / "neu"
    with pytest.raises(BackupError):
        restore_snapshot(snapshot, f"sqlite:///{target / 'db.sqlite'}", target / "raw")
    assert not target.exists()


def test_backup_commands(
    installation: tuple[Engine, str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine, url, storage = installation
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("STORAGE_DIR", str(storage))
    monkeypatch.setattr(backup_cli, "default_engine", engine)

    assert top_cli.main(["backup-snapshot", str(tmp_path / "snap")]) == 0
    assert "Schnappschuss geschrieben" in capsys.readouterr().out
    assert top_cli.main(["backup-verify", str(tmp_path / "snap")]) == 0
    assert "vollständig und unverändert" in capsys.readouterr().out
    assert top_cli.main(["backup-restore", str(tmp_path / "snap")]) == 1
    assert "--ersetzen" in capsys.readouterr().err
    engine.dispose()
    assert top_cli.main(["backup-restore", str(tmp_path / "snap"), "--ersetzen"]) == 0
    assert "Wiederhergestellt" in capsys.readouterr().out


# --- scripts and configuration (the full run with restic was tested manually) ---

BACKUP_SH = (DEPLOY / "backup.sh").read_text(encoding="utf-8")
RESTORE_SH = (DEPLOY / "restore.sh").read_text(encoding="utf-8")
EXAMPLE = (DEPLOY / "backup.env.example").read_text(encoding="utf-8")


def test_scripts_are_strict_and_executable() -> None:
    for name, script in (("backup.sh", BACKUP_SH), ("restore.sh", RESTORE_SH)):
        assert script.startswith("#!/usr/bin/env bash")
        assert "set -euo pipefail" in script
        assert (DEPLOY / name).stat().st_mode & 0o111, name


def test_backup_script_covers_database_files_profile_encryption_and_retention() -> None:
    assert "backup-snapshot" in BACKUP_SH
    assert '"$PROFILES_DIR/."' in BACKUP_SH
    assert "restic backup" in BACKUP_SH
    assert '--keep-daily "$KEEP_DAYS" --prune' in BACKUP_SH
    assert "restic check" in BACKUP_SH
    assert "umask 077" in BACKUP_SH
    assert "trap cleanup EXIT" in BACKUP_SH


def test_restore_script_verifies_stops_restores_and_starts() -> None:
    steps = ["restic restore", "backup-verify", "docker compose stop app", "backup-restore"]
    steps += ["db-upgrade", "docker compose up -d --wait"]
    positions = [RESTORE_SH.index(step) for step in steps]
    assert positions == sorted(positions)
    assert "--ersetzen" in RESTORE_SH
    assert "vor-wiederherstellung" in RESTORE_SH


def test_scripts_use_the_same_staging_path() -> None:
    assert 'CURRENT="$STAGING_DIR/aktuell"' in BACKUP_SH
    assert 'SOURCE="$TARGET$STAGING_DIR/aktuell"' in RESTORE_SH


def test_example_configuration_has_only_placeholders() -> None:
    values = dict(
        line.split("=", 1) for line in EXAMPLE.splitlines() if line and not line.startswith("#")
    )
    assert values["BACKUP_KEEP_DAYS"] == "14"
    assert ".invalid" in values["RESTIC_REPOSITORY"]
    for variable in re.findall(r"\$\{(\w+):\?", BACKUP_SH + RESTORE_SH):
        assert variable in values, variable
    assert "RESTIC_PASSWORD=" not in EXAMPLE  # the key itself never goes into a config file


def test_timer_runs_daily_and_catches_up() -> None:
    timer = (DEPLOY / "systemd" / "posteingang-backup.timer").read_text(encoding="utf-8")
    service = (DEPLOY / "systemd" / "posteingang-backup.service").read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 02:15:00" in timer
    assert "Persistent=true" in timer
    assert "ExecStart=/srv/posteingang/app/deploy/backup.sh" in service
    assert "User=deploy" in service
