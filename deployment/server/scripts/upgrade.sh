#!/usr/bin/env sh
# Safe PeaOps upgrade: preflight -> verified backup -> build -> rolling compose
# update (Alembic migration runs via the migrate service) -> health check.
#
# Usage:
#   ./scripts/upgrade.sh                 # upgrade the current checkout
#   ./scripts/upgrade.sh v0.8.2          # require a clean tree, checkout the tag first
# Optional: PEAOPS_ENV_FILE, SKIP_BACKUP=true (not recommended), HEALTH_TIMEOUT.
set -eu
umask 077

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SERVER_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
REPO_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
ENV_FILE="${PEAOPS_ENV_FILE:-$SERVER_DIR/.env.production}"
if [ ! -f "$ENV_FILE" ] && [ -f "$SERVER_DIR/.env" ]; then ENV_FILE="$SERVER_DIR/.env"; fi
[ -f "$ENV_FILE" ] || { echo "ERROR: missing $ENV_FILE (copy .env.production.example and fill it in)" >&2; exit 1; }

compose() { docker compose --env-file "$ENV_FILE" -f "$SERVER_DIR/docker-compose.production.yml" "$@"; }

cd "$SERVER_DIR"
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

echo "==> [1/5] Preflight"
sh "$SERVER_DIR/scripts/preflight.sh"

TARGET_REF="${1:-}"
if [ -n "$TARGET_REF" ]; then
  echo "==> [2/5] Checking out $TARGET_REF"
  cd "$REPO_DIR"
  [ -z "$(git status --porcelain)" ] || { echo "ERROR: working tree is dirty; commit/stash changes before upgrading to $TARGET_REF" >&2; exit 1; }
  git fetch --tags --quiet
  git checkout "$TARGET_REF"
  cd "$SERVER_DIR"
else
  echo "==> [2/5] Using current checkout ($(git -C "$REPO_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown))"
fi

echo "==> [3/5] Verified backup before upgrade"
if [ "${SKIP_BACKUP:-false}" = "true" ]; then
  echo "WARNING: SKIP_BACKUP=true; no pre-upgrade backup was taken." >&2
else
  backup_path=$(compose exec -T db /opt/peaops/scripts/backup.sh | tail -n 1)
  [ -n "$backup_path" ] || { echo "ERROR: backup script returned no path" >&2; exit 1; }
  compose exec -T db sh -c "test -f '$backup_path.sha256' && sha256sum -c '$backup_path.sha256'"
  echo "Pre-upgrade backup: $backup_path"
fi

echo "==> [4/5] Build and update services"
compose build
compose up -d --remove-orphans

echo "==> [5/5] Wait for readiness"
HTTPS_PORT="${HTTPS_PORT:-443}"
timeout_n="${HEALTH_TIMEOUT:-90}"
ready=false
i=0
while [ "$i" -lt "$timeout_n" ]; do
  code=$(curl -sk -o /dev/null -w '%{http_code}' "https://localhost:${HTTPS_PORT}/api/v1/health/ready" || true)
  [ "$code" = "200" ] && { ready=true; break; }
  i=$((i + 1))
  sleep 1
done
if [ "$ready" != "true" ]; then
  echo "ERROR: readiness check failed after ${timeout_n}s. Inspect 'docker compose logs api migrate'. See docs/operations/UPGRADE_AND_ROLLBACK.md before rolling back." >&2
  exit 1
fi
echo "UPGRADE PASSED. Review docs/operations/UPGRADE_AND_ROLLBACK.md for validation steps."
