#!/usr/bin/env bash
# Daily backup: consistent snapshot of database and files, brand profile, encrypted upload
# with restic outside the server, retention of BACKUP_KEEP_DAYS daily backups.
# Usage: deploy/backup.sh   (configuration: BACKUP_CONFIG, default /srv/posteingang/backup.env)
set -euo pipefail

CONFIG="${BACKUP_CONFIG:-/srv/posteingang/backup.env}"
# shellcheck source=/dev/null
source "$CONFIG"
: "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY fehlt}" "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE fehlt}"
: "${PROJECT_DIR:?PROJECT_DIR fehlt}" "${PROFILES_DIR:?PROFILES_DIR fehlt}" "${STAGING_DIR:?STAGING_DIR fehlt}"
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"

# Fixed local path: restic stores absolute paths, the restore script expects this one.
CURRENT="$STAGING_DIR/aktuell"
IN_CONTAINER="/tmp/backup-$(date -u +%Y%m%dT%H%M%SZ)"

cd "$PROJECT_DIR"
cleanup() {
  rm -rf "$CURRENT"
  docker compose exec -T app rm -rf "$IN_CONTAINER" 2>/dev/null || true
}
trap cleanup EXIT

umask 077
mkdir -p "$STAGING_DIR"
rm -rf "$CURRENT"
mkdir -p "$CURRENT"

if ! restic cat config > /dev/null 2>&1; then
  echo "restic-Repository nicht erreichbar oder nicht angelegt (einmalig: restic init)" >&2
  exit 1
fi

echo "1/4 Schnappschuss von Datenbank und Dateien"
docker compose exec -T app python -m app.cli backup-snapshot "$IN_CONTAINER"
docker compose cp "app:$IN_CONTAINER/." "$CURRENT/snapshot"

echo "2/4 Markenprofil"
cp -a "$PROFILES_DIR/." "$CURRENT/profiles"

echo "3/4 Verschlüsselt hochladen"
restic backup --tag posteingang --host posteingang "$CURRENT"

echo "4/4 Aufbewahrung: $KEEP_DAYS tägliche Backups"
restic forget --tag posteingang --host posteingang --keep-daily "$KEEP_DAYS" --prune
restic check

# Optional "dead man's switch" of the external monitoring: it alerts when this ping is missing.
if [ -n "${BACKUP_PING_URL:-}" ]; then
  curl -fsS -m 10 --retry 3 "$BACKUP_PING_URL" > /dev/null || echo "Ping an die Überwachung fehlgeschlagen" >&2
fi

echo "Backup abgeschlossen."
