#!/usr/bin/env bash
# PeaOps restore drill — restores an archived backup file into an isolated
# database inside the same Postgres container, verifies row counts and cleans up.
# It never touches the production database.
#
# Usage:
#   ./scripts/restore_drill.sh /path/to/deployment/server/backups/peaops-*.dump
#   BACKUP_ENCRYPTION_PASSPHRASE='...' ./scripts/restore_drill.sh /path/to/peaops-*.dump.enc
# Optional: DB_CONTAINER, PEAOPS_ENV_FILE, RESTORE_DB, POSTGRES_USER, POSTGRES_DB.
set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SERVER_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
ENV_FILE="${PEAOPS_ENV_FILE:-$SERVER_DIR/.env.production}"
if [[ ! -f "$ENV_FILE" && -f "$SERVER_DIR/.env" ]]; then ENV_FILE="$SERVER_DIR/.env"; fi
if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

BACKUP_FILE="${1:-${BACKUP_FILE:-}}"
[[ -n "$BACKUP_FILE" ]] || die "usage: $0 /path/to/backup.dump[.enc]"
[[ -f "$BACKUP_FILE" ]] || die "backup file not found: $BACKUP_FILE"
[[ -n "${POSTGRES_USER:-}" ]] || die "POSTGRES_USER is required (set it in $ENV_FILE or the environment)"
[[ -n "${POSTGRES_DB:-}" ]] || die "POSTGRES_DB is required (set it in $ENV_FILE or the environment)"
RESTORE_DB="${RESTORE_DB:-peaops_restore_test}"
[[ "$RESTORE_DB" != "$POSTGRES_DB" ]] || die "RESTORE_DB must differ from POSTGRES_DB ($POSTGRES_DB)"

if [[ -n "${DB_CONTAINER:-}" ]]; then
  container="$DB_CONTAINER"
else
  command -v docker >/dev/null 2>&1 || die "docker CLI not found; set DB_CONTAINER explicitly"
  container=$(docker compose --env-file "$ENV_FILE" -f "$SERVER_DIR/docker-compose.production.yml" ps -q db 2>/dev/null | head -n 1 || true)
  [[ -n "$container" ]] || die "could not resolve the db container; start the stack or set DB_CONTAINER=<name-or-id>"
fi
docker inspect "$container" >/dev/null 2>&1 || die "database container '$container' does not exist"

workdir=$(mktemp -d)
cleanup() {
  docker exec "$container" psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS $RESTORE_DB" >/dev/null 2>&1 || true
  rm -rf "$workdir"
}
trap cleanup EXIT INT TERM

# Select and verify the archive. Encrypted archives are decrypted first.
if [[ "$BACKUP_FILE" == *.enc ]]; then
  [[ -n "${BACKUP_ENCRYPTION_PASSPHRASE:-}" ]] || die "BACKUP_ENCRYPTION_PASSPHRASE is required for an encrypted backup"
  command -v openssl >/dev/null 2>&1 || die "openssl is required to decrypt this backup"
  checksum_target="$BACKUP_FILE"
  dump="$workdir/restore.dump"
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
    -pass env:BACKUP_ENCRYPTION_PASSPHRASE -in "$BACKUP_FILE" -out "$dump" \
    || die "decryption failed (wrong BACKUP_ENCRYPTION_PASSPHRASE or corrupt archive)"
else
  checksum_target="$BACKUP_FILE"
  dump="$BACKUP_FILE"
fi
sha_file="$checksum_target.sha256"
if [[ -f "$sha_file" ]]; then
  expected=$(awk 'NR==1 {print $1}' "$sha_file")
  actual=$(sha256sum "$checksum_target" | awk '{print $1}')
  [[ "$expected" == "$actual" ]] || die "SHA-256 mismatch for $checksum_target"
  echo "==> Checksum verified for $(basename "$checksum_target")"
else
  echo "WARNING: no $sha_file found; continuing without checksum verification." >&2
fi

echo "==> 1/4 Creating isolated database $RESTORE_DB"
docker exec "$container" psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS $RESTORE_DB" >/dev/null
docker exec "$container" psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE $RESTORE_DB" >/dev/null

echo "==> 2/4 Restoring $(basename "$BACKUP_FILE") into $RESTORE_DB"
docker exec -i "$container" pg_restore -U "$POSTGRES_USER" -d "$RESTORE_DB" --no-owner --no-privileges < "$dump" \
  || die "pg_restore failed; the archive may be corrupt or from an incompatible PostgreSQL version"

echo "==> 3/4 Sanity checks"
for table in companies items users invoices; do
  count=$(docker exec "$container" psql -U "$POSTGRES_USER" -d "$RESTORE_DB" -Atc "SELECT count(*) FROM $table") \
    || die "sanity check failed for table $table"
  printf '  %-12s %s rows\n' "$table" "$count"
done

echo "==> 4/4 Cleanup"
echo "RESTORE DRILL PASSED: $(basename "$BACKUP_FILE") restored into $RESTORE_DB"
