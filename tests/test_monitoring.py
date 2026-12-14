"""Monitoring, logs and updates (ROADMAP_pilot P6)."""

import logging
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine

from app.core.config import PROJECT_ROOT
from app.core.db import get_session
from app.core.logging_config import RedactingFilter, redact
from app.main import app

DEPLOY = PROJECT_ROOT / "deploy"
UPDATE_SH = (DEPLOY / "update.sh").read_text(encoding="utf-8")
ROLLBACK_SH = (DEPLOY / "rollback.sh").read_text(encoding="utf-8")
BACKUP_SH = (DEPLOY / "backup.sh").read_text(encoding="utf-8")
GUIDE = (PROJECT_ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")


# --- /health for the external check ---


def test_health_reports_ok_without_login(anonymous_client: TestClient) -> None:
    response = anonymous_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_fails_when_the_database_is_unreadable(
    anonymous_client: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    broken = create_engine(f"sqlite:///{tmp_path}")  # a directory, not a database file

    def _broken_session() -> Iterator[Session]:
        with Session(broken) as session:
            yield session

    app.dependency_overrides[get_session] = _broken_session
    with caplog.at_level(logging.ERROR):
        response = anonymous_client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error"}  # no details for the outside
    assert "database not reachable" in caplog.text


# --- logs without personal data ---


@pytest.mark.parametrize(
    ("message", "hidden"),
    [
        ('203.0.113.7:51234 - "GET /social HTTP/1.1" 200', "203.0.113.7"),
        ("Anfrage von 2001:db8:85a3::8a2e:370:7334", "2001:db8:85a3"),
        ("Rückfrage an erika.muster@example.invalid", "erika.muster@example.invalid"),
    ],
)
def test_logs_mask_addresses(message: str, hidden: str) -> None:
    assert hidden not in redact(message)


def test_log_filter_masks_ip_addresses_in_records() -> None:
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s", ("198.51.100.4",), None)
    RedactingFilter().filter(record)
    assert record.getMessage() == "[IP]"


def test_server_writes_no_access_log() -> None:
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "--no-access-log" in dockerfile
    caddyfile = (DEPLOY / "Caddyfile").read_text(encoding="utf-8")
    assert not re.search(r"^\s*log\b", caddyfile, flags=re.M)


def test_container_logs_are_rotated() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for service in ("app", "caddy"):
        logging_config = compose["services"][service]["logging"]
        assert logging_config["driver"] == "json-file"
        assert logging_config["options"] == {"max-size": "10m", "max-file": "5"}


# --- backup heartbeat ---


def test_backup_pings_the_monitoring_only_after_success() -> None:
    assert BACKUP_SH.index("restic check") < BACKUP_SH.index('"$BACKUP_PING_URL"')
    assert 'if [ -n "${BACKUP_PING_URL:-}" ]' in BACKUP_SH
    example = (DEPLOY / "backup.env.example").read_text(encoding="utf-8")
    assert "\nBACKUP_PING_URL=\n" in example


# --- update and way back ---


def test_update_runs_the_steps_in_order() -> None:
    steps = [
        "backup.sh",
        "git fetch",
        "git checkout --detach",
        "docker compose build app",
        "config-check",
        "docker compose stop app",
        "db-upgrade",
        "docker compose up -d --wait",
        "db-status",
        "/health",
    ]
    positions = [UPDATE_SH.index(step) for step in steps]
    assert positions == sorted(positions)


def test_update_remembers_the_way_back_and_refuses_local_changes() -> None:
    assert 'echo "$PREVIOUS" > "$STATE/commit"' in UPDATE_SH
    assert '"$STATE/backup"' in UPDATE_SH
    assert "git status --porcelain" in UPDATE_SH
    assert "rollback.sh" in UPDATE_SH
    assert "trap failed ERR" in UPDATE_SH


@pytest.mark.parametrize("script", [UPDATE_SH, ROLLBACK_SH])
def test_scripts_cannot_change_while_running(script: str) -> None:
    """`git checkout` replaces the script file; bash must have read it completely."""
    assert "set -Eeuo pipefail" in script
    assert re.search(r"^main\(\) \{$", script, flags=re.M)
    assert script.rstrip().endswith('main "$@"\nexit $?')


def test_rollback_restores_the_backup_only_when_the_schema_changed() -> None:
    check = ROLLBACK_SH.index('"$STATUS" == "Datenbank: aktuell"')
    restore = ROLLBACK_SH.index('"$SCRIPTS/restore.sh" "$BACKUP"')
    assert ROLLBACK_SH.index('git checkout --detach "$PREVIOUS"') < check < restore


def test_scripts_are_executable() -> None:
    for name in ("update.sh", "rollback.sh"):
        assert (DEPLOY / name).stat().st_mode & 0o111, name


def test_guide_documents_monitoring_and_updates() -> None:
    for text in (
        "## Überwachung",
        "/health",
        "BACKUP_PING_URL",
        "## Updates und Rückweg",
        "deploy/update.sh",
        "deploy/rollback.sh",
        "### Protokoll der Updates",
    ):
        assert text in GUIDE, text


def test_update_script_exports_the_restic_settings_for_its_own_restic_call() -> None:
    export = UPDATE_SH.index("export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE")
    assert export < UPDATE_SH.index("restic snapshots")


def test_rollback_does_not_pipe_into_grep_q_under_pipefail() -> None:
    # `cmd | grep -q` fails under pipefail when grep exits early (SIGPIPE), which made the
    # rollback restore the backup although the schema had not changed.
    assert "grep -q" not in ROLLBACK_SH
    assert 'STATUS="$(docker compose run --rm --no-deps app python -m app.cli db-status' in (
        ROLLBACK_SH
    )
