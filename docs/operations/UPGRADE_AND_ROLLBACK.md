
# Upgrade and Rollback Runbook

## Upgrade

Review release notes and migrations; test on a restored copy; announce maintenance; stop writes. From `deployment/server`, run `./scripts/upgrade.sh` (or `./scripts/upgrade.sh <tag>` from a clean tree): it runs preflight, takes and verifies a pre-upgrade backup, builds, updates the stack (Alembic migration runs via the `migrate` service) and waits up to 90s for readiness. Then validate critical business controls, reopen traffic and monitor. To pin a release tag the script requires a clean working tree so no local changes are silently overwritten.

## Rollback

Prefer forward correction. If rollback is authorized, stop writes, preserve failed-state evidence, restore the pre-upgrade database and prior application release together, validate, and communicate impact. Do not downgrade schema independently of data/application compatibility review.
