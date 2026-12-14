#!/usr/bin/env bash
# Restore a backup: database, files and brand profile from restic (default: newest backup).
# Usage: deploy/restore.sh [snapshot-id]   (configuration as in deploy/backup.sh)
# The application is stopped during the restore. Existing data is set aside, never deleted.
set -euo pipefail

CONFIG="${BACKUP_CONFIG:-/srv/posteingang/backup.env}"
# shellcheck source=/dev/null
source "$CONFIG"
: "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY fehlt}" "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE fehlt}"
: "${PROJECT_DIR:?PROJECT_DIR fehlt}" "${PROFILES_DIR:?PROFILES_DIR fehlt}" "${STAGING_DIR:?STAGING_DIR fehlt}"
export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
SNAPSHOT="${1:-latest}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

TARGET="$STAGING_DIR/wiederherstellung"
umask 077
rm -rf "$TARGET"
mkdir -p "$TARGET"
trap 'rm -rf "$TARGET"' EXIT

echo "1/5 Backup $SNAPSHOT aus restic holen"
restic restore "$SNAPSHOT" --tag posteingang --host posteingang --target "$TARGET"
SOURCE="$TARGET$STAGING_DIR/aktuell"
[ -f "$SOURCE/snapshot/manifest.json" ] || { echo "Backup unvollständig: manifest.json fehlt" >&2; exit 1; }
# The container user (UID 10001) must read the snapshot; the parent directory stays private.
chmod -R go+rX "$SOURCE/snapshot"

cd "$PROJECT_DIR"
echo "2/5 Schnappschuss prüfen"
docker compose run --rm --no-deps -v "$SOURCE/snapshot:/restore:ro" app \
  python -m app.cli backup-verify /restore

echo "3/5 Anwendung stoppen und Daten wiederherstellen"
docker compose stop app
docker compose run --rm --no-deps -v "$SOURCE/snapshot:/restore:ro" app \
  python -m app.cli backup-restore /restore --ersetzen

echo "4/5 Markenprofil wiederherstellen (bisheriges bleibt als Kopie)"
if [ -d "$PROFILES_DIR" ]; then
  cp -a "$PROFILES_DIR" "$PROFILES_DIR.vor-wiederherstellung-$STAMP"
fi
mkdir -p "$PROFILES_DIR"
cp -a "$SOURCE/profiles/." "$PROFILES_DIR/"
chmod -R go+rX "$PROFILES_DIR"

echo "5/5 Schema angleichen und starten"
docker compose run --rm --no-deps app python -m app.cli db-upgrade
docker compose up -d --wait
docker compose exec -T app python -m app.cli db-status

echo "Wiederherstellung abgeschlossen. Bitte anmelden und Stichproben prüfen."
