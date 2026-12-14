# HA & PITR Runbook

How PeaOps survives host loss, disk loss and operator error — and how far
each tier gets you. Companion: `BACKUP_AND_RESTORE.md` (dump backups,
encrypted off-site copies, restore drill), `INCIDENT_RESPONSE.md`.

## What exists today (verified, not aspirational)

| Capability | Artifact | Evidence |
|---|---|---|
| Nightly logical dumps | `scripts/backup.sh` (custom-format dump + SHA-256, 30-day local retention) | CI `restore-drill` job |
| Encrypted off-site dumps | `scripts/offsite_backup.sh` (AES-256-CBC/PBKDF2 → S3-compatible, decrypt-verified, retention) | script-verified round-trip |
| Dump restore drill | `scripts/restore_drill.sh` (isolated DB, checksum, row counts) | CI job; locally **PASSED in ~29s** on the demo dataset (2026-12-14) — re-measure at production data volume |
| Point-in-time recovery | `docker-compose.pitr.yml` overlay + `scripts/pitr_drill.sh` | Drill **PASSED** locally 2026-12-14 (row before target present, row after absent); also runs in CI |
| Multi-replica app tier | Stateless API behind the proxy; shared Redis rate limiting; scheduler leader lease | `PEAOPS_REDIS_URL` (see Redis iteration) |

## Recovery tiers (pick per deployment; measure, don't guess)

| Tier | Mechanism | RPO (max data loss) | RTO (max restore time) | Cost/effort |
|---|---|---|---|---|
| 0 — Dumps only (default) | Nightly `pg_dump` + encrypted off-site copy | ≤ backup interval (24h as documented; tighten cron to 6h if needed) | ≤ 4h (restore + validate; mostly data-size dependent) | None — shipped default |
| 1 — PITR | Tier 0 + WAL archiving base backups (overlay below) | ≤ ~15 min (archiver lag; monitor it) | ≤ 1h (base restore + replay to target) | One overlay + weekly base backup + WAL shipping |
| 2 — Active-passive | Tier 1 + streaming-replication standby on a second host | Seconds (async replication lag) | ≤ 30 min (manual promotion + app repoint) | Second host, replication setup, runbook drills |
| 3 — Managed HA | Managed PostgreSQL (RDS/Cloud SQL/Patroni) with automated failover | ~0 | Minutes, automatic | Out of scope for the compose deployment; point `PEAOPS_DATABASE_URL` at the managed instance and keep Tier 0/1 backups |

**The application tier is not the bottleneck**: API containers are stateless
(scale replicas freely behind the proxy), Redis holds only rate-limit
counters and the scheduler lease (losing it degrades limits to per-process
and pauses scheduled reports — no data loss), and the scheduler elects one
leader per tick, so HA at the app layer needs no extra work.

## Tier 1 — enable PITR

```bash
cd deployment/server
# 1. Recreate db with WAL archiving (brief restart; writes pause seconds):
docker compose --env-file .env.production \
  -f docker-compose.production.yml -f docker-compose.pitr.yml up -d db
# 2. Verify archiving:
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT archived_count, failed_count, last_archived_time FROM pg_stat_archiver;"
# 3. Weekly base backup (keep at least two generations, ship off-host with WAL):
docker compose exec db pg_basebackup -U "$POSTGRES_USER" -X stream -Ft -z \
  -D /backups/base-$(date -u +%Y%m%d)
```

Ship the `wal_archive` volume contents and base backups off-host on the same
cadence as `offsite_backup.sh` (the segments are useless stranded on the
host you are recovering from). Alert on `failed_count` growth and on
`last_archived_time` staleness (see Monitoring).

## PITR restore procedure

1. **Declare the incident**, stop writes (stop `api`/`web` or block at the proxy).
2. Extract the chosen base backup into a fresh data directory (or a scratch
   container's PGDATA), extract its `pg_wal.tar.gz` into `pg_wal/`.
3. Append to `postgresql.auto.conf`:
   `restore_command = 'cp /backups/wal/%f %p'`,
   `recovery_target_time = 'YYYY-MM-DD HH24:MI:SS+00'` (use fractional
   seconds if rows land within the same second as the target — or target a
   transaction id: `recovery_target_xid` + `recovery_target_inclusive = false`),
   `recovery_target_action = 'promote'`. Touch `recovery.signal`.
4. Start PostgreSQL on the restored data; wait until
   `pg_is_in_recovery()` returns false (promotion complete) — watch
   `docker logs` for "recovery stopping before commit of transaction".
   A fatal "recovery ended before configured recovery target was reached"
   means the archive is missing segments — pick an earlier base/target or
   fix the archive gap; do not improvise past it.
5. Validate: row counts vs the dump drill checklist (`companies`, `items`,
   `users`, `invoices`), journal totals, AR/AP ageing, inventory balances.
6. Run `alembic upgrade head` if the app version moved, then reopen access
   and document the actual recovered-to timestamp (your real RPO).

Dump-based restore (`restore.sh`) remains the simpler path when RPO of the
last nightly dump is acceptable — see `BACKUP_AND_RESTORE.md`.

## Tier 2 — active-passive across two hosts (manual failover)

Topology: primary host runs the production compose; standby host runs only
`db` (same image) as a streaming replica (`pg_basebackup -R` from the
primary creates `primary_conninfo` + standby mode), plus the `wal_archive`
volume if PITR is also enabled. Replication needs a dedicated user
(`REPLICATION` privilege) and `pg_hba.conf` access from the standby host —
in the compose network this is same-host only, so cross-host replication
requires TLS-terminated port publishing or a private network; **never expose
replication unauthenticated**.

Failover (declare incident ownership first):

1. **Fence the old primary** (stop its `db`, block its writes). Skipping
   this risks split-brain: two primaries accepting writes diverge silently.
2. Promote the standby: `SELECT pg_promote();` (or `pg_ctl promote`).
3. Repoint the application: set `PEAOPS_DATABASE_URL` host to the new
   primary (compose env file) and restart `api`/`migrate`, or flip the
   DNS/LB record if the database sits behind one. Verify `/health/ready`.
4. Validate as in the PITR procedure; announce the recovered-to point.
5. Rebuild the old primary as the new standby (`pg_rewind` only if it was
   cleanly shut down; otherwise fresh `pg_basebackup`). Do not simply
   restart it as a primary.

Automated failover (Patroni, cloud HA) is intentionally out of scope — it
needs a consensus store and fencing agents this compose stack does not
manage. If you need it, adopt Tier 3.

## Monitoring

Existing Prometheus rules (`deployment/monitoring/alerts.yml`) cover API and
PostgreSQL availability. Add/confirm for your tier:

- **Archiver failures**: `pg_stat_archiver_failed_count` increasing → PITR
  chain is broken; treat as critical if PITR is your RPO story.
- **Archive staleness**: `time() - pg_stat_archiver_last_archived_time_seconds`
  (exporter-dependent) above 2× your RPO target → warning. If your exporter
  lacks it, check the `wal_archive` file mtimes with a textfile/nod-exporter
  probe on the host.
- **Replication lag (Tier 2)**: `pg_stat_replication` replay lag on the
  primary; on the standby, `pg_is_in_recovery` + receive/replay LSN distance.
- **Backup age**: alert when the newest local/off-site dump exceeds
  `2 × backup_interval + 1h` (cron the check or a textfile metric).

## Drill cadence & evidence log

| Drill | Frequency | Command | Pass criteria |
|---|---|---|---|
| Dump restore | Monthly (CI on every push) | `scripts/restore_drill.sh <dump>` | Checksum OK, counts sane, duration recorded |
| PITR | Quarterly (CI on every push) | `scripts/pitr_drill.sh` | Pre-target row present, post-target absent |
| Failover (Tier 2) | Quarterly, game-day | Section above | Promotion + app repoint within RTO, no divergence |

Record per drill: date, operator, tier, data volume, measured duration,
achieved recovery point, issues found. An untested backup is a hope, not a
backup — the two scripted drills above exist so this stays cheap.

## Non-goals / honest limits

- Single-host compose is **not** HA: host loss = restore from off-host
  backups (Tier 0/1 RTO applies).
- PITR protects against logical damage and point-in-time mistakes; it does
  not replace off-host copies (archive on the same disk dies with the disk).
- WAL archiving adds write amplification on the db container; very
  write-heavy deployments should size `wal_archive` volume accordingly and
  prune segments older than your oldest retained base backup.
