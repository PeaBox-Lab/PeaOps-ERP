import os
import tempfile

import pytest

# Test database selection:
# - Default (local/CI sqlite job): a hermetic temp SQLite file.
# - PEAOPS_TEST_DATABASE_URL set (CI PostgreSQL job): use that URL verbatim
#   so the full suite exercises real PostgreSQL semantics (FKs, types,
#   boolean handling, migration-created schema via alembic in the job).
_TMP = tempfile.mkdtemp(prefix="peaops-test-")
os.environ["PEAOPS_DATABASE_URL"] = os.environ.get("PEAOPS_TEST_DATABASE_URL") or f"sqlite:///{_TMP}/test.db"
os.environ["PEAOPS_SECRET_KEY"] = "test-secret-key-that-is-long-enough-1234567890"
os.environ["PEAOPS_ENVIRONMENT"] = "development"
os.environ["PEAOPS_ALLOWED_ORIGINS"] = "http://localhost:5173"
os.environ["PEAOPS_AUTO_CREATE_SCHEMA"] = "true"


@pytest.fixture(autouse=True)
def _reset_auth_rate_limits():
    """Each test gets a fresh limiter so added coverage cannot trip shared login buckets."""
    from app.core import rate_limit
    rate_limit._buckets.clear()
    yield
    rate_limit._buckets.clear()
