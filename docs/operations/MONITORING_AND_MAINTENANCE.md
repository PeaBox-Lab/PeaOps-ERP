
# Monitoring and Maintenance

Monitor liveness, readiness, HTTP errors/latency, database availability/storage/connections, migration status, failed logins, locked users, integration exceptions, incomplete posting profiles, backup age, restore-drill status and host capacity.

## Opt-in monitoring stack (single instance)

The repository ships a localhost-only overlay; it is **not** high-availability or failover:

```bash
# Add a strong GRAFANA_ADMIN_PASSWORD to deployment/server/.env.production first.
make monitor-up     # Prometheus :9090, Alertmanager :9093, Grafana :3000, postgres_exporter :9187
make monitor-down
```

Equivalent raw command:

```bash
docker compose --env-file deployment/server/.env.production \
  -f deployment/server/docker-compose.production.yml \
  -f deployment/server/docker-compose.monitoring.yml --profile monitoring up -d
```

`deployment/monitoring/prometheus.yml` scrapes `api:8000/metrics/prometheus`,
`postgres-exporter:9187` and Prometheus itself.
`deployment/monitoring/alerts.yml` uses only metrics actually produced:
`up`/`absent(peaops_requests_total)` (API down), `pg_up` (Postgres exporter),
and `rate(peaops_errors_total[5m]) / clamp_min(rate(peaops_requests_total[5m]), 1)`
(error ratio). Alertmanager ships with a visible-only `ops-log` receiver; add a
real email/Slack/webhook receiver before relying on pages. Grafana provisions a
Prometheus datasource and the PeaOps Operations dashboard.

For external uptime checks probe `/api/v1/health/live` and `/api/v1/health/ready`
through the proxy. For load smoke gates see `docs/operations/LOAD_TESTING.md`.

## Maintenance

Schedule OS/container/database patching with `deployment/server/scripts/upgrade.sh`, dependency review, certificate renewal (restart the proxy by service name), backup verification, archived restore drills, role review, data-quality review and capacity review. Use maintenance windows for migrations and communicate expected impact.
