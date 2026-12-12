"""Scheduled report runner.

Executes due saved reports (see ``SavedReport.schedule_cron`` /
``next_run_at``) through the same ``execute_report`` engine as on-demand
runs, persisting each result on ``ReportRun.result_json``. Failures are
recorded as failed runs (with the error in ``result_json``) and the
schedule advances, so a broken report cannot spin every minute.

The worker thread is opt-in (``PEAOPS_REPORT_SCHEDULER_ENABLED``); tests
call :func:`run_due_reports` directly with a controlled ``now``.
"""
import json
import threading
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.finance_routes import _audit
from app.core.timeutil import utcnow
from app.domain.cron_rules import next_cron_run
from app.domain.models import Company, ReportRun, SavedReport
from app.services.email_sender import send_text_email

ACTOR = "scheduler"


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


def _worker_loop(interval_seconds: int = 60) -> None:
    from app.core.db import SessionLocal

    while True:
        try:
            with SessionLocal() as db:
                run_due_reports(db, utcnow())
        except Exception as exc:  # noqa: BLE001 - keep the worker alive
            print(f"report scheduler tick failed: {exc}")
        time.sleep(interval_seconds)


def start_report_scheduler(interval_seconds: int = 60) -> threading.Thread:
    thread = threading.Thread(target=_worker_loop, args=(interval_seconds,),
                              name="peaops-report-scheduler", daemon=True)
    thread.start()
    return thread
