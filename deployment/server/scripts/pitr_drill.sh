#!/usr/bin/env bash
# PeaOps PITR drill — proves point-in-time recovery end to end with throwaway
# PostgreSQL containers: WAL archiving on -> base backup -> writes -> restore
# to a target time -> assertions. Never touches a real deployment.
#
# Usage: ./scripts/pitr_drill.sh
# Optional: PITR_POSTGRES_IMAGE (default postgres:16)
set -euo pipefail
# Git-Bash on Windows otherwise mangles docker -v arguments (/backups ->
# the Git install dir). No-op on Linux.
export MSYS_NO_PATHCONV=1

IMAGE="${PITR_POSTGRES_IMAGE:-postgres:16}"
SUFFIX="$(date +%s)-$$"
SRC="peaops-pitr-src-$SUFFIX"
DST="peaops-pitr-dst-$SUFFIX"
WORK="${PITR_WORKDIR:-$(mktemp -d)}"
rm -rf "$WORK/wal" "$WORK/base" "$WORK/data"
mkdir -p "$WORK/wal" "$WORK/base" "$WORK/data"
PW="pitr-drill-password"

# On Git-Bash/Windows the daemon needs a Windows path for bind mounts.
mount_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi
}

cleanup() {
  docker rm -f "$SRC" "$DST" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT INT TERM

mkdir -p "$WORK/wal" "$WORK/base" "$WORK/data"

echo "==> 1/5 Starting source with WAL archiving ($SRC)"
docker run -d --name "$SRC" \
  -e POSTGRES_PASSWORD="$PW" \
  -e POSTGRES_USER=peaops -e POSTGRES_DB=peaops \
  -v "$(mount_path "$WORK/wal"):/wal_archive" -v "$(mount_path "$WORK/base"):/backups" \
  "$IMAGE" \
  postgres -c wal_level=replica -c archive_mode=on \
  -c "archive_command=test ! -f /wal_archive/%f && cp %p /wal_archive/%f" \
  -c max_wal_senders=3 >/dev/null
for _ in $(seq 1 30); do
  docker exec "$SRC" pg_isready -U peaops >/dev/null 2>&1 && break
  sleep 1
done

echo "==> 2/5 Seed row A, take base backup, record target time"
docker exec "$SRC" psql -U peaops -d peaops -qc \
  "CREATE TABLE pitr_probe(id int primary key, label text); INSERT INTO pitr_probe VALUES (1,'before-target'); SELECT pg_switch_wal();"
sleep 2  # let the WAL segment archive
docker exec "$SRC" pg_basebackup -U peaops -X stream -Ft -z -D /backups/base >/dev/null
# Move to a fresh WAL segment AFTER the base backup: with -X stream the
# segment current during the backup is captured in pg_wal.tar.gz, so rows
# written into that same segment after the backup would be replayed from the
# stale streamed copy rather than the archive. Row B must land in the NEXT
# segment for the archive path to be exercised.
docker exec "$SRC" psql -U peaops -d peaops -qc "SELECT pg_switch_wal();" >/dev/null
sleep 1
echo "    base backup done"

echo "==> 3/5 Write row B (must NOT survive PITR past its transaction)"
# Capture B's own xid for a deterministic recovery target (wall-clock
# targets at second granularity proved unreliable for sub-second drills;
# the runbook documents recovery_target_time for real restores).
B_XID="$(docker exec "$SRC" psql -U peaops -d peaops -Atc \
  "WITH ins AS (INSERT INTO pitr_probe VALUES (2,'after-target') RETURNING id) SELECT txid_current() FROM ins;")"
docker exec "$SRC" psql -U peaops -d peaops -qc "SELECT pg_switch_wal();" >/dev/null
echo "    row B xid: $B_XID"
# Poll until the archiver has flushed the exact segment holding row B (the
# segment before the now-current one). Counting files is racy: .backup files
# also match a broad glob.
CUR_SEG="$(docker exec "$SRC" psql -U peaops -d peaops -Atc "SELECT pg_walfile_name(pg_current_wal_lsn())")"
B_SEG="$(printf '%s%08X' "${CUR_SEG:0:16}" "$((0x${CUR_SEG:16} - 1))")"
for _ in $(seq 1 60); do
  [ -f "$WORK/wal/$B_SEG" ] && break
  sleep 1
done
[ -f "$WORK/wal/$B_SEG" ] || { echo "FAIL: segment $B_SEG never archived" >&2; exit 1; }

echo "==> 4/5 Restore base backup + WAL replay to target time ($DST)"
tar -xzf "$WORK/base/base/base.tar.gz" -C "$WORK/data"
mkdir -p "$WORK/data/pg_wal"
tar -xzf "$WORK/base/base/pg_wal.tar.gz" -C "$WORK/data/pg_wal"
cat >> "$WORK/data/postgresql.auto.conf" <<EOF
restore_command = 'cp /wal_archive/%f %p'
recovery_target_xid = '$B_XID'
recovery_target_inclusive = false
recovery_target_action = 'promote'
EOF
touch "$WORK/data/recovery.signal"
docker run -d --name "$DST" \
  -e POSTGRES_PASSWORD="$PW" -e POSTGRES_USER=peaops -e POSTGRES_DB=peaops \
  -v "$(mount_path "$WORK/data"):/var/lib/postgresql/data" -v "$(mount_path "$WORK/wal"):/wal_archive:ro" \
  "$IMAGE" postgres -c restore_command="cp /wal_archive/%f %p" >/dev/null

echo "==> 5/5 Waiting for recovery to finish and asserting probe rows"
deadline=$((SECONDS + 120))
rows=""
while [ $SECONDS -lt $deadline ]; do
  rows="$(docker exec "$DST" psql -U peaops -d peaops -Atc "SELECT label FROM pitr_probe ORDER BY id" 2>/dev/null || true)"
  # Recovery complete when the server accepts writes to pg_stat context:
  done_flag="$(docker exec "$DST" psql -U peaops -d peaops -Atc "SELECT NOT pg_is_in_recovery()" 2>/dev/null || true)"
  [ "$done_flag" = "t" ] && break
  sleep 2
done
echo "    rows after PITR: $rows"
[[ "$rows" == *"before-target"* ]] || { echo "FAIL: pre-target row missing" >&2; docker logs "$DST" | tail -20 >&2; exit 1; }
if [[ "$rows" == *"after-target"* ]]; then
  echo "FAIL: post-target row leaked past recovery target" >&2
  docker logs "$DST" | tail -20 >&2
  exit 1
fi
echo "PITR DRILL PASSED: recovered to just before xid $B_XID (row A present, row B absent)"
