
# Backup and Restore Runbook

All commands assume `deployment/server` as the working directory and use
`.env.production` (legacy `.env` is migrated by the installers).

## Backup

The database container mounts backup storage and read-only scripts. `scripts/backup.sh` creates a PostgreSQL custom-format dump, a SHA-256 file and deletes local backup files older than 30 days. Schedule it with an env-sourcing crontab entry (never parse passwords with `cut -d=` — `=` padding gets truncated):

```cron
0 2 * * * cd /home/you/peaops/deployment/server && /bin/sh -c 'set -a; . ./.env.production; set +a; ./scripts/backup.sh' >> /var/log/peaops-backup.log 2>&1
```

## Encrypted off-site copy

`scripts/offsite_backup.sh` resolves the DB container from the Compose project,
reads DB credentials from the env file, encrypts with AES-256-CBC/PBKDF2 before
upload, verifies decryption and SHA-256 locally, verifies remote objects and
prunes local (and optionally remote) copies older than `RETENTION_DAYS`:

```bash
S3_ENDPOINT=https://s3.example.com S3_BUCKET=peaops-backups \
  AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
  BACKUP_ENCRYPTION_PASSPHRASE='<stored in a secret manager>' \
  ./scripts/offsite_backup.sh
```

Keep the passphrase outside the repository: without it the off-site backup is
unrecoverable. Decryption command is printed at the end of each run.

## Restore drill (archived backup)

1. Select an archived `.dump` (or encrypted `.dump.enc`) and its `.sha256`.
2. Run `./scripts/restore_drill.sh /path/to/peaops-TIMESTAMP.dump[.enc]` with
   `BACKUP_ENCRYPTION_PASSPHRASE` set for encrypted archives. It verifies the
   checksum, restores into an isolated `peaops_restore_test` database and checks
   company/item/user/invoice counts without touching production.
3. Run migrations if the application version requires them; validate journal
   totals, AR/AP, inventory balances, integration events and reports.
4. Record duration, issues and achieved recovery point/time. Use `restore.sh`
   only for an authorized production recovery, never for a drill.

## Production recovery

Declare incident ownership, stop writes, preserve evidence, select the authorized recovery point, restore, validate, obtain business approval, reopen access and document data loss if any. See `docs/operations/INCIDENT_RESPONSE.md` and `UPGRADE_AND_ROLLBACK.md`.

For point-in-time recovery (WAL archiving, RPO/RTO tiers, active-passive
failover) see `docs/operations/HA_PITR_RUNBOOK.md`; the executable proof is
`deployment/server/scripts/pitr_drill.sh` (also in CI's restore-drill job).
