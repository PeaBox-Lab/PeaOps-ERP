"""Scheduled report runner.

Executes due saved reports (see ``SavedReport.schedule_cron`` /
``next_run_at``) through the same ``execute_report`` engine as on-demand
runs, persisting each result on ``ReportRun.result_json``. Failures are
recorded as failed runs (with the error in ``result_json``) and the
schedule advances, so a broken report cannot spin every minute.

The worker thread is opt-in (``PEAOPS_REPORT_SCHEDULER_ENABLED``); tests
call :func:`run_due_reports` directly with a controlled ``now``. With
``PEAOPS_REDIS_URL`` set, the worker elects a single leader per tick via a
Redis lease (see ``_scheduler_tick``) so the scheduler can be enabled on
every replica safely.
"""
import contextlib
import json
import threading
import time
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.finance_routes import _audit
from app.core.timeutil import utcnow
from app.domain.cron_rules import next_cron_run
from app.domain.models import Company, ReportRun, SavedReport
from app.services.email_sender import send_text_email

ACTOR = "scheduler"

# Distributed leader lease (Redis, when PEAOPS_REDIS_URL is configured):
# exactly one replica sweeps per tick via SET NX EX; the lease is released
# with a compare-and-delete Lua script and otherwise expires after
# scheduler_lock_ttl_seconds, so a dead leader blocks the schedule for at
# most one TTL. A sweep running longer than the TTL could overlap the next
# leader — scheduled runs are recorded per sweep, so worst case is a
# duplicate run record/email, never corrupted data.
LOCK_KEY = "peaops:scheduler:lease"
_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end
"""


def acquire_scheduler_lease(client, token: str, ttl_seconds: int) -> bool:
    return bool(client.set(LOCK_KEY, token, nx=True, ex=ttl_seconds))


def release_scheduler_lease(client, token: str) -> None:
    # Best-effort: lease expiry is the backstop if the release call fails.
    with contextlib.suppress(Exception):
        client.eval(_RELEASE_SCRIPT, 1, LOCK_KEY, token)


def run_due_reports(db: Session, now: datetime) -> list[ReportRun]:
    due = db.scalars(select(SavedReport).where(
        SavedReport.active.is_(True),
        SavedReport.schedule_cron.isnot(None),
        SavedReport.next_run_at.isnot(None),
        SavedReport.next_run_at <= now,
    ).order_by(SavedReport.id)).all()
    created: list[ReportRun] = []
    for saved in due:
        principal = {"sub": ACTOR, "company_id": saved.company_id, "permissions": []}
        try:
            parameters = json.loads(saved.parameters_json or "{}")
            # Imported lazily: routes imports this module's cron rules, and
            # execute_report lives in routes.
            from app.api.routes import execute_report

            result, row_count = execute_report(db, saved.company_id, saved.report_type, parameters, principal)
            run = ReportRun(company_id=saved.company_id, saved_report_id=saved.id,
                            report_type=saved.report_type,
                            parameters_json=json.dumps(parameters, sort_keys=True),
                            status="completed", row_count=row_count, generated_by=ACTOR,
                            result_json=json.dumps(result, default=str, sort_keys=True))
        except Exception as exc:  # noqa: BLE001 - a failed run must not kill the sweep
            db.rollback()
            run = ReportRun(company_id=saved.company_id, saved_report_id=saved.id,
                            report_type=saved.report_type,
                            parameters_json=saved.parameters_json or "{}",
                            status="failed", row_count=0, generated_by=ACTOR,
                            result_json=json.dumps({"error": str(exc)}, sort_keys=True))
        db.add(run)
        if run.status == "completed" and saved.delivery_email:
            company = db.get(Company, saved.company_id)
            subject = f"[{saved.name}] {saved.report_type} report"
            body = (f"Scheduled report '{saved.name}' ({saved.report_type}) for "
                    f"{company.name if company else 'your company'} was generated at {now.isoformat()}. "
                    f"Rows: {run.row_count}. The full result is attached as JSON.")
            try:
                outcome = send_text_email(
                    db, saved.delivery_email, subject, body,
                    attachment_bytes=(run.result_json or "").encode(),
                    filename=f"report-{saved.id}.json")
                run.delivery_status = "sent" if outcome.get("sent") else "skipped"
                if outcome.get("sent"):
                    run.delivered_at = utcnow()
            except RuntimeError:
                run.delivery_status = "failed"
        try:
            saved.next_run_at = next_cron_run(saved.schedule_cron or "", now)
        except ValueError:
            saved.next_run_at = None  # unparseable schedule: park it
        _audit(db, "scheduled_run", "saved_report", saved.id, run.status,
               actor=ACTOR, company_id=saved.company_id)
        db.commit()
        db.refresh(run)
        db.expunge(run)  # later commits in this sweep must not expire returned runs
        created.append(run)
    return created


def _scheduler_tick() -> bool:
    """Run one sweep if this replica wins the lease. Returns True if it ran.

    Without Redis configured every replica runs (legacy single-replica
    behaviour). With Redis configured, a replica that cannot acquire the
    lease — or cannot reach Redis at all — skips the tick rather than risk
    duplicate runs/emails.
    """
    from app.core import redis_client
    from app.core.config import settings
    from app.core.db import SessionLocal

    client = redis_client.get_client()
    token = uuid.uuid4().hex
    if client is not None:
        try:
            acquired = acquire_scheduler_lease(client, token, settings.scheduler_lock_ttl_seconds)
        except Exception as exc:  # noqa: BLE001
            print(f"report scheduler: lease unavailable ({exc}); skipping tick")
            return False
        if not acquired:
            return False
    try:
        with SessionLocal() as db:
            run_due_reports(db, utcnow())
    finally:
        if client is not None:
            release_scheduler_lease(client, token)
    return True


def _worker_loop(interval_seconds: int = 60) -> None:
    while True:
        try:
            _scheduler_tick()
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            print(f"report scheduler tick failed: {exc}")
        time.sleep(interval_seconds)


def start_report_scheduler(interval_seconds: int = 60) -> threading.Thread:
    thread = threading.Thread(target=_worker_loop, args=(interval_seconds,),
                              name="peaops-report-scheduler", daemon=True)
    thread.start()
    return thread
