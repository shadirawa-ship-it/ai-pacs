#!/usr/bin/env bash
# Encrypted backup of everything needed to restore the PACS:
#   - PostgreSQL (application data, audit log, Orthanc index)
#   - Orthanc DICOM storage volume
# Output: backups/ai-pacs-<UTC timestamp>.tar.gz.enc (+ .sha256), AES-256 with a
# passphrase from BACKUP_PASSPHRASE_FILE. Keep copies off-site, and test restores
# regularly (HIPAA 164.308(a)(7) contingency plan).
#
#   BACKUP_PASSPHRASE_FILE=/root/.pacs-backup-pass ./scripts/backup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PASS_FILE="${BACKUP_PASSPHRASE_FILE:?set BACKUP_PASSPHRASE_FILE to a file holding a long random passphrase}"
DEST="${BACKUP_DIR:-backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-35}"
PROJECT="${COMPOSE_PROJECT_NAME:-ai-pacs}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
umask 077
mkdir -p "$DEST"

echo "Dumping PostgreSQL..."
docker compose exec -T db pg_dumpall -U pacs --clean --if-exists > "$WORK/postgres.sql"

echo "Archiving DICOM storage..."
docker run --rm -v "${PROJECT}_orthanc-storage:/src:ro" -v "$WORK:/out" alpine:3 \
  tar -C /src -czf /out/orthanc-storage.tar.gz .

tar -C "$WORK" -czf - postgres.sql orthanc-storage.tar.gz \
  | openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt -pass "file:$PASS_FILE" \
      -out "$DEST/ai-pacs-$STAMP.tar.gz.enc"
( cd "$DEST" && sha256sum "ai-pacs-$STAMP.tar.gz.enc" > "ai-pacs-$STAMP.tar.gz.enc.sha256" )
echo "Backup written: $DEST/ai-pacs-$STAMP.tar.gz.enc"

find "$DEST" -name 'ai-pacs-*.tar.gz.enc*' -mtime +"$KEEP_DAYS" -print -delete
