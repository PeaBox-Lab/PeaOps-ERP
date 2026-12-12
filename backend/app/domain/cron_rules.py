"""Minimal 5-field cron parser and next-run computation (no external deps).

Supported syntax per field: ``*``, ``*/n``, single values, ranges ``a-b``,
stepped ranges ``a-b/n``, and comma lists of those. Day-of-week 0-6 with
0 = Sunday (7 also accepted as Sunday). When both day-of-month and
day-of-week are restricted, standard cron OR semantics apply: a day
matches when either field matches.
"""
from __future__ import annotations

from datetime import datetime, timedelta

# minute, hour, day-of-month, month, day-of-week
_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _parse_field(text: str, low: int, high: int, normalize_sunday: bool = False) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty cron field component in {text!r}")
        step = 1
        if "/" in part:
            base, _, step_text = part.partition("/")
            if not step_text.isdigit() or int(step_text) <= 0:
                raise ValueError(f"Invalid cron step in {part!r}")
            step = int(step_text)
        else:
            base = part
        if base == "*":
            start, end = low, high
        elif "-" in base:
            lo_text, _, hi_text = base.partition("-")
            if not (lo_text.isdigit() and hi_text.isdigit()):
                raise ValueError(f"Invalid cron range in {part!r}")
            start, end = int(lo_text), int(hi_text)
        elif base.isdigit():
            start = end = int(base)
            if step != 1:
                # "5/10" means 5-max/10 in classic cron; be forgiving.
                end = high
        else:
            raise ValueError(f"Invalid cron field component {part!r}")
        if start < low or end > high or start > end:
            raise ValueError(f"Cron value out of range ({low}-{high}) in {part!r}")
        for value in range(start, end + 1, step):
            values.add(0 if normalize_sunday and value == 7 else value)
    return frozenset(values)


def parse_cron(expression: str) -> tuple[frozenset[int], frozenset[int], frozenset[int], frozenset[int], frozenset[int]]:
    parts = str(expression or "").split()
    if len(parts) != 5:
        raise ValueError("Cron expression must have 5 fields: minute hour day-of-month month day-of-week")
    fields = []
    for idx, part in enumerate(parts):
        low, high = _BOUNDS[idx]
        fields.append(_parse_field(part, low, high, normalize_sunday=(idx == 4)))
    return tuple(fields)  # type: ignore[return-value]


def _cron_dow(moment: datetime) -> int:
    # Python: Monday=0..Sunday=6. Cron: Sunday=0.
    return (moment.weekday() + 1) % 7


def cron_matches(expression: str, moment: datetime) -> bool:
    minutes, hours, doms, months, dows = parse_cron(expression)
    if moment.minute not in minutes or moment.hour not in hours or moment.month not in months:
        return False
    dom_match = moment.day in doms
    dow_match = _cron_dow(moment) in dows
    dom_restricted = doms != frozenset(range(_BOUNDS[2][0], _BOUNDS[2][1] + 1))
    dow_restricted = dows != frozenset(range(_BOUNDS[4][0], _BOUNDS[4][1]))
    if dom_restricted and dow_restricted:
        return dom_match or dow_match
    return dom_match and dow_match


def next_cron_run(expression: str, after: datetime, search_days: int = 370) -> datetime:
    """First minute strictly after ``after`` matching the cron expression."""
    fields = parse_cron(expression)
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    deadline = candidate + timedelta(days=search_days)
    minutes, hours, doms, months, dows = fields
    dom_restricted = doms != frozenset(range(_BOUNDS[2][0], _BOUNDS[2][1] + 1))
    dow_restricted = dows != frozenset(range(_BOUNDS[4][0], _BOUNDS[4][1]))
    while candidate < deadline:
        if candidate.minute not in minutes:
            candidate += timedelta(minutes=1)
            continue
        if candidate.hour not in hours:
            candidate = candidate.replace(minute=0) + timedelta(hours=1)
            continue
        if candidate.month not in months:
            year = candidate.year + (1 if candidate.month == 12 else 0)
            month = 1 if candidate.month == 12 else candidate.month + 1
            candidate = candidate.replace(year=year, month=month, day=1, hour=0, minute=0)
            continue
        dom_match = candidate.day in doms
        dow_match = _cron_dow(candidate) in dows
        day_ok = (dom_match or dow_match) if (dom_restricted and dow_restricted) else (dom_match and dow_match)
        if not day_ok:
            candidate = candidate.replace(hour=0, minute=0) + timedelta(days=1)
            continue
        return candidate
    raise ValueError(f"No occurrence of {expression!r} within {search_days} days")
