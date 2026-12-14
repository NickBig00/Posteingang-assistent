#!/usr/bin/env bash
# Update: backup -> fetch new version -> build -> check -> migrations -> restart -> check.
# Usage: deploy/update.sh [git-ref]   (default origin/main; e.g. a release tag)
# On a failure the script stops and prints the way back (deploy/rollback.sh).
set -Eeuo pipefail

# Wrapped in a function: bash reads it completely before running it, so the `git checkout`
# below cannot change the script while it runs.
main() {
  CONFIG="${BACKUP_CONFIG:-/srv/posteingang/backup.env}"
  # shellcheck source=/dev/null
  source "$CONFIG"
  : "${PROJECT_DIR:?PROJECT_DIR fehlt}" "${STAGING_DIR:?STAGING_DIR fehlt}"
  : "${RESTIC_REPOSITORY:?RESTIC_REPOSITORY fehlt}" "${RESTIC_PASSWORD_FILE:?RESTIC_PASSWORD_FILE fehlt}"
  export RESTIC_REPOSITORY RESTIC_PASSWORD_FILE
  # Always the scripts of the checked-out version (backup.sh/restore.sh exist since P5).
  SCRIPTS="$PROJECT_DIR/deploy"
  TARGET_REF="${1:-origin/main}"
  STATE="$STAGING_DIR/../update-vorher"

  cd "$PROJECT_DIR"
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Lokale Änderungen im Programmverzeichnis – Update abgebrochen." >&2
    exit 1
  fi
  PREVIOUS="$(git rev-parse HEAD)"

  failed() {
    echo >&2
    echo "Update fehlgeschlagen. Rückweg auf den vorherigen Stand ${PREVIOUS:0:12}:" >&2
    echo "  $SCRIPTS/rollback.sh" >&2
  }
  trap failed ERR

  echo "1/6 Backup des aktuellen Stands"
  "$SCRIPTS/backup.sh"
  mkdir -p "$STATE"
  echo "$PREVIOUS" > "$STATE/commit"
  restic snapshots --tag posteingang --host posteingang --latest 1 --json \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["short_id"])' > "$STATE/backup"
  echo "    Backup $(cat "$STATE/backup"), Programmstand ${PREVIOUS:0:12}"

  echo "2/6 Neuen Stand holen ($TARGET_REF)"
  git fetch --tags origin
  git checkout --detach "$TARGET_REF"
  echo "    $(git log -1 --format='%h %s')"

  echo "3/6 Bauen und Konfiguration prüfen"
  docker compose build app
  docker compose run --rm --no-deps app python -m app.cli config-check

  echo "4/6 Migrationen"
  docker compose stop app
  docker compose run --rm --no-deps app python -m app.cli db-upgrade

  echo "5/6 Neustart"
  docker compose up -d --wait

  echo "6/6 Prüfung"
  docker compose exec -T app python -m app.cli db-status
  docker compose exec -T app python -c \
    "import urllib.request; assert urllib.request.urlopen('http://localhost:8000/health').status == 200"

  trap - ERR
  echo "Update abgeschlossen: ${PREVIOUS:0:12} -> $(git rev-parse --short=12 HEAD)."
  echo "Bitte anmelden und eine Stichprobe prüfen. Rückweg bei Problemen: $SCRIPTS/rollback.sh"
}

main "$@"
exit $?
