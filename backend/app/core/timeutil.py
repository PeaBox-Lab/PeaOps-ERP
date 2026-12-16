"""Present UTC as a naive datetime without the deprecated ``datetime.utcnow()``.

Existing ``DateTime`` columns across the schema store naive UTC values, and
session-expiry comparisons assume naive datetimes on both sides. Returning a
naive UTC value from an aware ``now(timezone.utc)`` preserves those semantics
exactly while avoiding the Python 3.12+ deprecation (removal in a future
version). New code should prefer timezone-aware datetimes; this helper exists
so the current schema keeps working unchanged.
"""
from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
