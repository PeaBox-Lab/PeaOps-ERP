
"""Repository integrity checks.

Local, untracked .env files are allowed (installers create them). Committed
secret files are rejected by checking the git index rather than the working
tree, so a developer's local .env never breaks `make check`.
"""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = [
    'LICENSE', 'NOTICE', 'CONTRIBUTING.md', 'CODE_OF_CONDUCT.md', 'SECURITY.md',
    'GOVERNANCE.md', 'SUPPORT.md', '.gitignore', '.dockerignore', 'Makefile',
    '.github/workflows/ci.yml', '.github/workflows/build-test.yml',
    '.github/workflows/security.yml', '.github/workflows/security-scan.yml',
    '.github/workflows/release.yml', '.github/dependabot.yml',
    'AGENTS.md', 'docs/operations/AGENT_SDLC.md', 'backend/ruff.toml',
    'backend/alembic.ini', 'backend/alembic/env.py',
    'backend/requirements.lock', 'backend/requirements.runtime.lock',
    'backend/alembic/versions/20261116_0001_baseline.py', 'backend/alembic/baseline_models_0001.py',
    'deployment/server/docker-compose.pitr.yml', 'deployment/server/scripts/pitr_drill.sh',
    'docs/operations/HA_PITR_RUNBOOK.md', 'docs/operations/RELEASING.md',
    'deployment/server/docker-compose.production.yml',
    'deployment/server/docker-compose.monitoring.yml',
    'deployment/server/install.sh', 'deployment/server/install.ps1',
    'deployment/server/scripts/backup.sh', 'deployment/server/scripts/restore.sh',
    'deployment/server/scripts/preflight.sh',
    'deployment/server/scripts/offsite_backup.sh',
    'deployment/server/scripts/restore_drill.sh',
    'deployment/server/scripts/upgrade.sh',
    'deployment/monitoring/alerts.yml', 'deployment/monitoring/prometheus.yml',
    'deployment/load/k6-smoke.js',
    'deployment/desktop/README.md',
    'docs/operations/PRODUCTION_READINESS_CHECKLIST.md',
    'docs/operations/LOAD_TESTING.md',
    'docs/security/THREAT_MODEL.md',
    'docs/open-source/GITHUB_PUBLISHING_GUIDE.md',
]


def tracked_files() -> set[str]:
    try:
        result = subprocess.run(
            ['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        # No git metadata available (source ZIP): only path-based checks apply.
        return set()
    return {
        item.decode('utf-8', 'replace')
        for item in result.stdout.split(b'\0')
        if item
    }


def main() -> None:
    missing = [
        item for item in REQUIRED
        if not (ROOT / item).is_file() or (ROOT / item).stat().st_size == 0
    ]
    if missing:
        raise SystemExit(f'Missing repository files: {missing}')

    allowed_env_examples = {'.env.example', '.env.production.example'}
    forbidden_suffixes = {'.pyc', '.pem', '.key', '.log', '.enc', '.dump'}
    for rel in sorted(tracked_files()):
        path = Path(rel)
        name = path.name
        if path.suffix in forbidden_suffixes or '__pycache__' in path.parts:
            raise SystemExit(f'Forbidden generated/secret file committed: {rel}')
        if path.name.startswith('_') and path.suffix == '.py' and path.name != '__init__.py':
            raise SystemExit(f'Forbidden debug script committed: {rel}')
        if name == '.env' or (name.startswith('.env.') and name not in allowed_env_examples):
            raise SystemExit(f'Forbidden .env file committed: {rel}')
        if rel.startswith('backups/') or '/certs/' in f'/{rel}':
            raise SystemExit(f'Forbidden backup/certificate committed: {rel}')

    readme = (ROOT / 'README.md').read_text()
    for phrase in ['v0.8.2', 'Apache License 2.0', 'controlled-pilot']:
        if phrase not in readme:
            raise SystemExit(f'README missing {phrase}')

    compose = (ROOT / 'deployment/server/docker-compose.production.yml').read_text()
    for service in ['db:', 'migrate:', 'api:', 'web:', 'proxy:']:
        if service not in compose:
            raise SystemExit(f'Production compose missing {service}')

    alerts = (ROOT / 'deployment/monitoring/alerts.yml').read_text()
    for metric in ['peaops_requests_total', 'peaops_errors_total', 'pg_up', 'up{']:
        if metric not in alerts:
            raise SystemExit(f'Monitoring alerts missing metric {metric}')

    print('Repository production/open-source checks passed.')


if __name__ == '__main__':
    sys.exit(main())
