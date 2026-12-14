#!/usr/bin/env bash
# Way back after an update: previous program version and, if the update changed the
# database schema, the backup made right before the update.
# Usage: deploy/rollback.sh
set -Eeuo pipefail

# Wrapped in a function: bash reads it completely before running it, so the `git checkout`
# below cannot change the script while it runs.
main() {
  CONFIG="${BACKUP_CONFIG:-/srv/posteingang/backup.env}"
  # shellcheck source=/dev/null
  source "$CONFIG"
  : "${PROJECT_DIR:?PROJECT_DIR fehlt}" "${STAGING_DIR:?STAGING_DIR fehlt}"
  # Always the scripts of the checked-out version (backup.sh/restore.sh exist since P5).
  SCRIPTS="$PROJECT_DIR/deploy"
  STATE="$STAGING_DIR/../update-vorher"
  [ -f "$STATE/commit" ] && [ -f "$STATE/backup" ] || {
    echo "Kein gespeicherter Stand vor einem Update gefunden ($STATE)." >&2
    exit 1
  }
  PREVIOUS="$(cat "$STATE/commit")"
  BACKUP="$(cat "$STATE/backup")"

  cd "$PROJECT_DIR"
  echo "1/3 Vorherigen Programmstand ${PREVIOUS:0:12} herstellen"
  git checkout --detach "$PREVIOUS"
  docker compose build app

  echo "2/3 Passt die Datenbank zum vorherigen Stand?"
  docker compose stop app
  # Captured first: a grep that exits early in a pipe would end early and fail the pipe under pipefail.
  STATUS="$(docker compose run --rm --no-deps app python -m app.cli db-status || true)"
  if [[ "$STATUS" == "Datenbank: aktuell"* ]]; then
    echo "    Ja: keine Wiederherstellung nötig (das Update hat das Schema nicht verändert)."
    docker compose up -d --wait
  else
    echo "    Nein: Backup $BACKUP von vor dem Update wird wiederhergestellt."
    echo "    Änderungen seit dem Update gehen dabei verloren (bisherige Daten werden beiseitegelegt)."
    "$SCRIPTS/restore.sh" "$BACKUP"
  fi

  echo "3/3 Prüfung"
  docker compose exec -T app python -m app.cli db-status
  echo "Rückweg abgeschlossen: Programmstand ${PREVIOUS:0:12}."
}

main "$@"
exit $?
