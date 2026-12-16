"""Present UTC as a naive datetime without the deprecated ``datetime.utcnow()``.

Existing ``DateTime`` columns across the schema store naive UTC values, and
session-expiry comparisons assume naive datetimes on both sides. Returning a
naive UTC value from an aware ``now(timezone.utc)`` preserves those semantics
exactly while avoiding the Python 3.12+ deprecation (removal in a future
version). New code should prefer timezone-aware datetimes; this helper exists
so the current schema keeps working unchanged.
"""
from datetime import UTC, date, datetime


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def business_date() -> date:
    """Local business date (server timezone), made explicit.

    ``date.today()`` reads the process-local clock implicitly (ruff DTZ011);
    document, expiry and inventory dates are business dates in the operator's
    timezone, so this helper keeps that choice deliberate and in one place.
    """
    return datetime.now(UTC).astimezone().date()
