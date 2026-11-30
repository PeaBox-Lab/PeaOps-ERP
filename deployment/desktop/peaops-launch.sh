#!/usr/bin/env bash
# Headless launcher: starts the stack in the background with output redirected
# to peaops-launcher.log, waits for health, then opens the browser. No terminal
# window is kept. Set PEAOPS_DEMO=1 to also start the plain-HTTP demo proxy.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SERVER="$ROOT/deployment/server"
LOG="$ROOT/deployment/desktop/peaops-launcher.log"
# Linux install.sh exposes production on 443; the local demo proxy is on 8090.
URL="${PEAOPS_URL:-https://127.0.0.1/}"
ENV_FILE="$SERVER/.env.production"
[ -f "$ENV_FILE" ] || ENV_FILE="$SERVER/.env"
compose_args=(--project-directory "$SERVER" -f "$SERVER/docker-compose.production.yml")
if [ -f "$ENV_FILE" ]; then
  compose_args=(--env-file "$ENV_FILE" "${compose_args[@]}")
fi

mkdir -p "$(dirname "$LOG")"
nohup docker compose "${compose_args[@]}" up -d --remove-orphans >>"$LOG" 2>&1 </dev/null
if [ "${PEAOPS_DEMO:-0}" = "1" ]; then
  nohup docker compose "${compose_args[@]}" -f "$SERVER/docker-compose.local.yml" up -d demo >>"$LOG" 2>&1 </dev/null
fi

HEALTH_URL="${URL%/}/api/v1/health/ready"
ready=false
if command -v curl >/dev/null 2>&1; then
  for _ in $(seq 1 60); do
    if curl -ksf -o /dev/null "$HEALTH_URL"; then ready=true; break; fi
    sleep 1
  done
else
  echo "curl not found; skipping health wait before opening the browser" >>"$LOG"
  ready=true
fi
if [ "$ready" != "true" ]; then
  echo "PeaOps did not become healthy at $HEALTH_URL within 60s; see $LOG" >>"$LOG"
else
  echo "PeaOps healthy at $HEALTH_URL" >>"$LOG"
fi

if command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$URL" >/dev/null 2>&1 || true
fi
