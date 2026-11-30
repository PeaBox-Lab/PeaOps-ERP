
# On-Prem Server Deployment Guide

## Prerequisites

Supported Linux host, Docker Engine with Compose, DNS, TLS certificate files, restricted firewall and administrator access. Place certificate files under `deployment/server/certs` and create `.env.production` from `.env.production.example`. The installers (`install.sh`, `install.ps1`) do this automatically and migrate a legacy `.env` if present.

## Deploy

1. Generate strong database and application secrets (hex values avoid `=` padding issues): `openssl rand -hex 32`, `openssl rand -hex 48`.
2. Export the env file and run preflight:
   ```bash
   set -a; . deployment/server/.env.production; set +a
   sh deployment/server/scripts/preflight.sh
   ```
3. Run `make server-up` (uses `docker compose --env-file deployment/server/.env.production`).
4. Confirm database, migration, API, web and proxy services are healthy.
5. Call `/api/v1/health/live` and `/api/v1/health/ready` through HTTPS.
6. Create company data through controlled setup, then run the bootstrap-admin script inside the API container.
7. Configure roles, sequences, posting profiles, policies and reports.
8. For upgrades use `deployment/server/scripts/upgrade.sh`, not ad-hoc compose commands.

## Network

Expose only HTTPS through the reverse proxy (Windows installer defaults to 8080/8443 for local use; Linux to 80/443). Database and API remain on the private Compose network. Restrict administrative shell and backup access. Optional monitoring ports bind to `127.0.0.1` only (`make monitor-up`).

## Production setting

Set `PEAOPS_ENVIRONMENT=production`, PostgreSQL URL, explicit HTTPS origins, a unique secret of at least 32 characters, and `PEAOPS_AUTO_CREATE_SCHEMA=false`. This is a single-instance deployment; HA/failover is not provided.
