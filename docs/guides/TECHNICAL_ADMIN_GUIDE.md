
# Technical Administrator and DevOps Guide

## Runtime

Backend: FastAPI/Python 3.12. Frontend: React/TypeScript built to static assets. Canonical multi-user database: PostgreSQL 16. SQLite is for local evaluation/development only. The production stack is `deployment/server/docker-compose.production.yml`: TLS proxy → static web and API → private Postgres network, with a one-shot Alembic `migrate` service before API startup.

## Configuration

Copy `deployment/server/.env.production.example` to `.env.production` and replace every placeholder. Compose, the Makefile, installers and recovery scripts all use that file (a legacy `.env` is migrated automatically). Secrets (DB password, app secret key, optional Grafana admin password) must never be committed. Export it before running scripts directly:

```bash
set -a; . deployment/server/.env.production; set +a
sh deployment/server/scripts/preflight.sh
```

## Operational responsibilities

- Manage secrets, TLS, database availability and storage.
- Verify backups (`scripts/backup.sh`), encrypted off-site copies (`scripts/offsite_backup.sh`) and monthly archived restore drills (`scripts/restore_drill.sh`) before production.
- Use `scripts/upgrade.sh` for controlled upgrades; Alembic owns production schema evolution.
- Monitor API/database metrics with the opt-in profile (`make monitor-up`) and external uptime checks; reserve alert delivery to a real receiver.
- Run syntax checks, tests and the repository check (`make check`) before release promotion; CI additionally runs Bandit, pip-audit, npm audit, gitleaks, Dockerfile/Compose checks, E2E and SBOM generation.
- Preserve logs without exposing credentials or sensitive business data (`*.log` and `*.env*` are git-ignored except examples).

## Current posture

Authentication, RBAC, MFA, Alembic migrations, rate limiting, optimistic concurrency checks, health probes, backup/restore tooling, CI/E2E and release SBOM generation are implemented. Monitoring is opt-in and single-instance; **no high-availability or failover claim is made**.

## Residual gaps

SSO, full token revocation/rotation, complete authorization coverage, mature SoD enforcement, HA/failover, sustained soak testing and alert delivery integrations remain controlled-pilot blockers. See `docs/ARCHITECTURE.md` and `docs/operations/PRODUCTION_READINESS_CHECKLIST.md`.
