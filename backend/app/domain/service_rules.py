"""Pure SLA and status-transition rules for service/support tickets."""
from __future__ import annotations

from datetime import datetime, timedelta

PRIORITIES = ("low", "medium", "high", "critical")
# priority -> (first-response hours, resolution hours)
SLA_HOURS = {
    "critical": (1, 8),
    "high": (4, 24),
    "medium": (8, 72),
    "low": (24, 168),
}
OPEN_STATUSES = frozenset({"open", "in_progress"})
CLOSED_STATUSES = frozenset({"resolved", "closed"})
TRANSITIONS = {
    "open": {"in_progress", "resolved"},
    "in_progress": {"open", "resolved"},
    "resolved": {"closed", "in_progress"},
    "closed": {"in_progress"},
}


def validate_priority(priority: str) -> str:
    value = str(priority or "").strip().lower()
    if value not in SLA_HOURS:
        raise ValueError(f"Priority must be one of {', '.join(PRIORITIES)}")
    return value


def sla_deadlines(priority: str, created_at: datetime) -> tuple[datetime, datetime]:
    """Return (first-response due, resolution due) for a ticket."""
    response_hours, resolution_hours = SLA_HOURS[validate_priority(priority)]
    return created_at + timedelta(hours=response_hours), created_at + timedelta(hours=resolution_hours)


def transition_status(current: str, target: str) -> str:
    target = str(target or "").strip().lower()
    if target not in TRANSITIONS.get(current, set()):
        raise ValueError(f"Cannot move ticket from {current} to {target}")
    return target


def sla_state(response_due, resolution_due, first_response_at, resolved_at,
              status: str, now: datetime) -> dict:
    """Classify SLA compliance as 'met', 'breached', 'at_risk' or 'pending'.

    Response: met if the first response came before the due time (breached if
    late or still missing after it). Resolution: met if resolved before due
    (breached if late or still unresolved after it). 'at_risk' means not yet
    breached but due within the next hour.
    """
    def _state(due, done, still_open: bool):
        if due is None:
            return "pending"
        due = due if isinstance(due, datetime) else datetime.fromisoformat(str(due))
        if done is not None:
            done = done if isinstance(done, datetime) else datetime.fromisoformat(str(done))
            return "met" if done <= due else "breached"
        if not still_open:
            return "met"
        if now >= due:
            return "breached"
        return "at_risk" if (due - now).total_seconds() <= 3600 else "pending"

    response = _state(response_due, first_response_at, status in OPEN_STATUSES)
    resolution = _state(resolution_due, resolved_at, status in OPEN_STATUSES)
    return {
        "response": response,
        "resolution": resolution,
        "breached": response == "breached" or resolution == "breached",
    }
