from datetime import UTC, date, datetime

import app.core.timeutil as timeutil
from app.core.timeutil import utcnow


def test_utcnow_is_naive_utc():
    value = utcnow()
    assert value.tzinfo is None
    delta = abs((datetime.now(UTC).replace(tzinfo=None) - value).total_seconds())
    assert delta < 5


def test_business_date_is_the_local_calendar_date(monkeypatch):
    fixed = datetime(2026, 12, 16, 20, 0, tzinfo=UTC)  # 01:30 on the 17th in IST

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz)

    monkeypatch.setattr(timeutil, "datetime", FixedDatetime)
    value = timeutil.business_date()
    assert isinstance(value, date)
    assert value == fixed.astimezone().date()
