#!/usr/bin/env bash
# Headless stop script for the Linux desktop entry.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SERVER="$ROOT/deployment/server"
LOG="$ROOT/deployment/desktop/peaops-launcher.log"
ENV_FILE="$SERVER/.env.production"
[ -f "$ENV_FILE" ] || ENV_FILE="$SERVER/.env"
compose_args=(--project-directory "$SERVER" -f "$SERVER/docker-compose.production.yml")
if [ -f "$ENV_FILE" ]; then
  compose_args=(--env-file "$ENV_FILE" "${compose_args[@]}")
fi

echo "==== PeaOps stop $(date -u +%Y-%m-%dT%H:%M:%SZ) ====" >>"$LOG"
docker compose "${compose_args[@]}" -f "$SERVER/docker-compose.local.yml" down >>"$LOG" 2>&1
