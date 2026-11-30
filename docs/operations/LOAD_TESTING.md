# Load Testing (k6 smoke)

This is a **single-instance smoke baseline**, not a high-availability or
production-capacity claim. It verifies that a typical pilot stack does not
regress under modest concurrent load.

## Script

`deployment/load/k6-smoke.js` logs in, then repeatedly calls health, items,
accounts, KPIs, sales performance, invoices and search for one company.

```bash
# Start the local demo stack (plain HTTP on 127.0.0.1:8090) and seed demo data.
docker compose --env-file deployment/server/.env.production \
  -f deployment/server/docker-compose.production.yml \
  -f deployment/server/docker-compose.local.yml up -d
docker compose --env-file deployment/server/.env.production \
  -f deployment/server/docker-compose.production.yml \
  cp deployment/server/scripts/seed_pilot_demo.py api:/tmp/seed_pilot_demo.py
docker compose --env-file deployment/server/.env.production \
  -f deployment/server/docker-compose.production.yml \
  exec -T -e PYTHONPATH=/app api python /tmp/seed_pilot_demo.py

BASE_URL=http://localhost:8090 k6 run deployment/load/k6-smoke.js
```

Use `ADMIN_PASSWORD`, `ADMIN_USERNAME` and `COMPANY_ID` for non-demo data.
Never point the default `admin` / `Admin@123456` credentials at production.

## Recorded baseline

| Metric | Observed |
|---|---|
| Virtual users | 25 |
| Duration | 30s |
| Requests | 2143 (~67 req/s) |
| Failed requests | 0 |
| p95 latency | ~406 ms |

## Release gates

The script fails (`k6` exit code 99+) when either threshold is breached:

| Gate | Threshold | Rationale |
|---|---|---|
| `http_req_failed` | `rate < 0.01` | no more than 1% failed requests |
| `http_req_duration` | `p(95) < 800 ms` | ~2x the observed baseline, leaves CI jitter room |

Before promoting a release: run the smoke on a restored copy of production-like
data, record the result in the release notes, and investigate any regression
above 20% versus the baseline. Longer soak/concurrency scenarios remain a
pre-GA task; a passing smoke does **not** imply HA, failover or capacity sizing.
