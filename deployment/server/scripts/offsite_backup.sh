#!/usr/bin/env sh
# Encrypted off-site PeaOps database backup: dump -> AES-256-CBC encryption
# (PBKDF2 key derivation) + SHA-256 manifest -> S3-compatible storage, with
# decryption verification, local/remote object checks and retention.
#
# Usage (from any directory):
#   S3_ENDPOINT=https://s3.ap-south-1.amazonaws.com \
#   S3_BUCKET=peaops-backups-client \
#   AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
#   BACKUP_ENCRYPTION_PASSPHRASE='long-random-passphrase' \
#   ./scripts/offsite_backup.sh
#
# Optional: DB_CONTAINER (defaults to the db container of the production compose
# project), PEAOPS_ENV_FILE, BACKUP_DIR, RETENTION_DAYS, PRUNE_REMOTE=true.
# Decrypt with:
#   openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in FILE.enc -out FILE.dump \
#     -pass env:BACKUP_ENCRYPTION_PASSPHRASE

set -eu
umask 077

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SERVER_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
ENV_FILE="${PEAOPS_ENV_FILE:-$SERVER_DIR/.env.production}"
if [ ! -f "$ENV_FILE" ] && [ -f "$SERVER_DIR/.env" ]; then
  ENV_FILE="$SERVER_DIR/.env"
fi
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

for name in S3_ENDPOINT S3_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY BACKUP_ENCRYPTION_PASSPHRASE POSTGRES_USER POSTGRES_DB; do
  eval "value=\${$name:-}"
  [ -n "$value" ] || die "$name is required (set it in the environment or in $ENV_FILE)"
done
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY

BACKUP_DIR="${BACKUP_DIR:-$SERVER_DIR/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-30}"
mkdir -p "$BACKUP_DIR"

# Never rely on a guessed container name: resolve it from the compose project.
if [ -n "${DB_CONTAINER:-}" ]; then
  container="$DB_CONTAINER"
else
  command -v docker >/dev/null 2>&1 || die "docker CLI not found; install it or set DB_CONTAINER explicitly"
  container=$(docker compose --env-file "$ENV_FILE" -f "$SERVER_DIR/docker-compose.production.yml" ps -q db 2>/dev/null | head -n 1 || true)
  [ -n "$container" ] || die "could not resolve the db container; start the stack or set DB_CONTAINER=<name-or-id>"
fi
docker inspect "$container" >/dev/null 2>&1 || die "database container '$container' does not exist"
command -v openssl >/dev/null 2>&1 || die "openssl is required to encrypt backups at rest"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BASENAME="peaops-$STAMP.dump"
DUMP="$BACKUP_DIR/$BASENAME"
ENC="$DUMP.enc"
SHA="$ENC.sha256"
MANIFEST="$ENC.manifest"
TMP_IN_CONTAINER="/tmp/$BASENAME"

echo "==> Dumping $POSTGRES_DB (user $POSTGRES_USER) from container $container"
docker exec "$container" pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f "$TMP_IN_CONTAINER" \
  || die "pg_dump failed inside $container (check POSTGRES_USER/POSTGRES_DB and database availability)"
docker cp "$container:$TMP_IN_CONTAINER" "$DUMP" || die "docker cp failed for $TMP_IN_CONTAINER"
docker exec "$container" rm -f "$TMP_IN_CONTAINER" || true

echo "==> Encrypting backup at rest"
openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
  -pass env:BACKUP_ENCRYPTION_PASSPHRASE -in "$DUMP" -out "$ENC" \
  || die "openssl encryption failed (check BACKUP_ENCRYPTION_PASSPHRASE)"
# Prove the ciphertext round-trips before deleting the plaintext.
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -pass env:BACKUP_ENCRYPTION_PASSPHRASE -in "$ENC" -out "$DUMP.verify" \
  || die "encrypted backup failed decryption verification"
cmp -s "$DUMP" "$DUMP.verify" || die "decrypted backup differs from the original dump"
rm -f "$DUMP" "$DUMP.verify"
sha256sum "$ENC" > "$SHA" || die "could not checksum the encrypted backup"
cat > "$MANIFEST" <<EOF
created_utc=$STAMP
database=$POSTGRES_DB
db_user=$POSTGRES_USER
container=$container
cipher=aes-256-cbc
kdf=pbkdf2 sha256 200000 iterations
encrypted_file=$(basename "$ENC")
sha256_file=$(basename "$SHA")
EOF

echo "==> Uploading encrypted backup to s3://$S3_BUCKET/backups/"
upload() {
  file=$1
  if command -v aws >/dev/null 2>&1; then
    aws s3 cp "$file" "s3://${S3_BUCKET}/backups/$(basename "$file")" --endpoint-url "$S3_ENDPOINT"
  elif command -v rclone >/dev/null 2>&1; then
    rclone copyto "$file" ":s3:${S3_BUCKET}/backups/$(basename "$file")" \
      --s3-endpoint="$S3_ENDPOINT" --s3-access-key-id="$AWS_ACCESS_KEY_ID" --s3-secret-access-key="$AWS_SECRET_ACCESS_KEY"
  else
    die "neither 'aws' nor 'rclone' is installed; install one to upload backups"
  fi
}
for file in "$ENC" "$SHA" "$MANIFEST"; do
  upload "$file" || die "upload failed for $file"
done

echo "==> Verifying remote objects"
verify_remote() {
  key="backups/$(basename "$1")"
  if command -v aws >/dev/null 2>&1; then
    aws s3api head-object --bucket "$S3_BUCKET" --key "$key" --endpoint-url "$S3_ENDPOINT" >/dev/null 2>&1
  else
    rclone lsf ":s3:${S3_BUCKET}/backups" --s3-endpoint="$S3_ENDPOINT" \
      --s3-access-key-id="$AWS_ACCESS_KEY_ID" --s3-secret-access-key="$AWS_SECRET_ACCESS_KEY" \
      | grep -Fx "$(basename "$1")" >/dev/null
  fi
}
for file in "$ENC" "$SHA" "$MANIFEST"; do
  verify_remote "$file" || die "remote verification failed for $file"
done

echo "==> Retention (local ${RETENTION_DAYS} days)"
find "$BACKUP_DIR" -type f \( -name 'peaops-*.dump*' -o -name 'peaops-*.enc*' \) -mtime "+$RETENTION_DAYS" -delete
if [ "${PRUNE_REMOTE:-false}" = "true" ]; then
  if command -v aws >/dev/null 2>&1 && command -v jq >/dev/null 2>&1; then
    cutoff=$(date -u -d "-$RETENTION_DAYS days" +%Y-%m-%dT%H:%M:%SZ)
    aws s3api list-objects-v2 --bucket "$S3_BUCKET" --prefix backups/ --endpoint-url "$S3_ENDPOINT" \
      | jq -r --arg cutoff "$cutoff" '.Contents[]? | select(.LastModified < $cutoff) | .Key' \
      | while IFS= read -r key; do
          [ -n "$key" ] && aws s3api delete-object --bucket "$S3_BUCKET" --key "$key" --endpoint-url "$S3_ENDPOINT" >/dev/null
        done
  else
    echo "WARNING: PRUNE_REMOTE=true needs aws and jq; remote retention skipped." >&2
  fi
fi

echo "OFFSITE BACKUP PASSED: $(basename "$ENC")"
echo "Keep BACKUP_ENCRYPTION_PASSPHRASE in a secret manager; without it the backup is unrecoverable."
