#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh into the running stack.
# WARNING: replaces the current database and DICOM storage.
#
#   BACKUP_PASSPHRASE_FILE=/root/.pacs-backup-pass ./scripts/restore.sh backups/ai-pacs-<stamp>.tar.gz.enc
set -euo pipefail
cd "$(dirname "$0")/.."
FILE="${1:?usage: restore.sh <backup file>}"
PASS_FILE="${BACKUP_PASSPHRASE_FILE:?set BACKUP_PASSPHRASE_FILE}"
PROJECT="${COMPOSE_PROJECT_NAME:-ai-pacs}"
if [ -f "$FILE.sha256" ]; then (cd "$(dirname "$FILE")" && sha256sum -c "$(basename "$FILE").sha256"); fi
read -r -p "This replaces ALL current PACS data with $FILE. Type RESTORE to continue: " ok
[ "$ok" = "RESTORE" ] || { echo "Aborted"; exit 1; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
umask 077
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:$PASS_FILE" -in "$FILE" | tar -C "$WORK" -xzf -

docker compose stop api orthanc web
# "current user cannot be dropped" / "role pacs already exists" errors are expected here
docker compose exec -T db psql -U pacs -d postgres -v ON_ERROR_STOP=0 < "$WORK/postgres.sql"
docker run --rm -v "${PROJECT}_orthanc-storage:/dst" -v "$WORK:/in:ro" alpine:3 \
  sh -c 'find /dst -mindepth 1 -delete && tar -C /dst -xzf /in/orthanc-storage.tar.gz'
docker compose start orthanc api web
echo "Restore complete. Verify the audit chain under Admin > Audit log > Verify integrity."
