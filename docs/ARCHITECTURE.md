
# Architecture - v0.8.2

PeaOps is a modular monolith with bounded Finance, Sales, Procurement, Inventory, Integration, Insight and Security/Operations areas.

## Production server topology

TLS reverse proxy → React static web and FastAPI API → PostgreSQL. A one-shot migration job upgrades schema before API startup. Services run on a private container network; only proxy ports are exposed. This is a single-instance deployment: **there is no high-availability or automatic failover claim**. Optional localhost-only Prometheus/Alertmanager/Grafana/postgres_exporter services run from an opt-in Compose profile (`make monitor-up`).

## Security architecture

Users belong to a company. Roles contain permission strings; users receive roles. Passwords use PBKDF2-SHA256 with per-password salt. Access tokens are HMAC signed, short lived and contain company/permission claims. Refresh sessions are hashed at rest and individually revocable via logout; full access-token revocation/rotation and SSO are not implemented. Protected administration endpoints enforce permission and company scope. Security events capture authentication and administration outcomes.

## Data and transaction architecture

SQLAlchemy models persist business records. Alembic owns production schema evolution. Pure rule modules hold deterministic invariants. Integrated posting operations use database transactions, idempotency events and document links. Backups are PostgreSQL custom-format dumps with SHA-256, optionally encrypted at rest before off-site upload.

## Operational architecture

Liveness verifies process availability; readiness verifies database access. Reverse proxy applies TLS/HSTS. CI runs unit tests, frontend build, E2E against the Docker stack, secret/dependency/Dockerfile scans, Compose validation and SPDX SBOM generation. Monitoring alerts use metrics actually exposed by `/metrics/prometheus` (`peaops_requests_total`, `peaops_errors_total`, `peaops_build_info`) plus `up` and `pg_up` from Prometheus/postgres_exporter.

## Pre-GA gaps

Complete authorization coverage, SSO and full token revocation/rotation, mature SoD policy enforcement, stronger concurrency controls, sustained soak testing, alert delivery integrations, HA/failover and signed releases remain roadmap work. A 25-VU k6 smoke baseline is documented in `docs/operations/LOAD_TESTING.md` and is not a capacity guarantee.
