"""Report scheduler: cron matching, due-run execution, persisted results."""
import json
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.cron_rules import cron_matches, next_cron_run, parse_cron
from app.domain.models import AuditEvent, Company, Role, RolePermission, SavedReport, User, UserRole
from app.main import app
from app.security.rules import hash_password
from app.services.report_scheduler import run_due_reports

client = TestClient(app)
PASSWORD = "Admin@123456"


def _seed(prefix: str):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="admin:*"))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return company.id, user.id


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _saved_report(company_id, headers, name="Daily TB"):
    r = client.post("/api/v1/reports/saved", json={
        "company_id": company_id, "name": name, "report_type": "trial_balance", "parameters": {},
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---- cron rules ----
def test_cron_next_run():
    # Daily 09:00 from mid-morning -> tomorrow 09:00.
    assert next_cron_run("0 9 * * *", datetime(2026, 12, 12, 10, 0)) == datetime(2026, 12, 13, 9, 0)
    # Every 15 minutes.
    assert next_cron_run("*/15 * * * *", datetime(2026, 12, 12, 10, 7, 30)) == datetime(2026, 12, 12, 10, 15)
    # Monthly on the 1st.
    assert next_cron_run("0 9 1 * *", datetime(2026, 12, 12, 10, 0)) == datetime(2027, 1, 1, 9, 0)
    # Mondays (2026-12-12 is a Saturday).
    assert next_cron_run("0 9 * * 1", datetime(2026, 12, 12, 10, 0)) == datetime(2026, 12, 14, 9, 0)
    # Range + list.
    assert next_cron_run("0 9-17 * * *", datetime(2026, 12, 12, 18, 0)) == datetime(2026, 12, 13, 9, 0)
    assert next_cron_run("0 9,17 * * *", datetime(2026, 12, 12, 10, 0)) == datetime(2026, 12, 12, 17, 0)
    # dom/dow OR semantics: 1st of month OR Monday -> Monday 2026-12-14 wins.
    assert next_cron_run("0 9 1 * 1", datetime(2026, 12, 12, 10, 0)) == datetime(2026, 12, 14, 9, 0)
    assert cron_matches("0 9 * * *", datetime(2026, 12, 13, 9, 0)) is True
    assert cron_matches("0 9 * * *", datetime(2026, 12, 13, 9, 1)) is False
    with pytest.raises(ValueError, match="5 fields"):
        parse_cron("not a cron")
    with pytest.raises(ValueError, match="out of range"):
        parse_cron("61 * * * *")


# ---- scheduler runs ----
def test_schedule_endpoint_sets_next_run():
    company_id, _ = _seed("SCHED")
    headers = _auth(company_id)
    report_id = _saved_report(company_id, headers)

    scheduled = client.post(f"/api/v1/saved-reports/{report_id}/schedule?schedule_cron=0+9+*+*+*", json={}, headers=headers)
    assert scheduled.status_code == 200, scheduled.text
    nxt = scheduled.json()["next_run_at"]
    assert nxt is not None
    due = datetime.fromisoformat(nxt)
    assert (due - datetime.now()).total_seconds() <= 25 * 3600

    invalid = client.post(f"/api/v1/saved-reports/{report_id}/schedule?schedule_cron=bogus", json={}, headers=headers)
    assert invalid.status_code == 400, invalid.text


def test_run_due_reportsexecutes_and_advances():
    company_id, _ = _seed("SCHED2")
    headers = _auth(company_id)
    report_id = _saved_report(company_id, headers)
    client.post(f"/api/v1/saved-reports/{report_id}/schedule?schedule_cron=0+9+*+*+*", json={}, headers=headers)

    now = datetime.now() - timedelta(minutes=5)
    with SessionLocal() as db:
        saved = db.get(SavedReport, report_id)
        saved.next_run_at = now - timedelta(hours=1)  # overdue
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    # Other tests' reports may also be due in the shared-DB sweep; scope to ours.
    mine = [c for c in created if c.saved_report_id == report_id]
    assert len(mine) == 1
    run = mine[0]
    assert run.status == "completed"
    assert run.saved_report_id == report_id
    payload = json.loads(run.result_json)
    assert isinstance(payload, list)

    with SessionLocal() as db:
        saved = db.get(SavedReport, report_id)
        assert saved.next_run_at > now
        assert saved.next_run_at.hour == 9
        assert saved.next_run_at.minute == 0
        event = db.query(AuditEvent).filter_by(
            company_id=company_id, action="scheduled_run", entity_type="saved_report",
            entity_id=str(report_id)).one()
        assert event.actor == "scheduler"

    # A second sweep at the same instant creates nothing for this report.
    with SessionLocal() as db:
        assert all(c.saved_report_id != report_id for c in run_due_reports(db, now))


def test_run_due_reports_skips_not_due_and_inactive():
    company_id, _ = _seed("SCHED3")
    headers = _auth(company_id)
    due_id = _saved_report(company_id, headers, name="Due report")
    idle_id = _saved_report(company_id, headers, name="Idle report")
    off_id = _saved_report(company_id, headers, name="Off report")
    now = datetime.now()
    with SessionLocal() as db:
        future = db.get(SavedReport, idle_id)
        future.schedule_cron = "0 9 * * *"; future.next_run_at = now + timedelta(days=1)
        off = db.get(SavedReport, off_id)
        off.schedule_cron = "0 9 * * *"; off.next_run_at = now - timedelta(hours=1); off.active = False
        due = db.get(SavedReport, due_id)
        due.schedule_cron = "0 9 * * *"; due.next_run_at = now - timedelta(hours=1)
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    created_ids = [c.saved_report_id for c in created]
    assert due_id in created_ids
    assert idle_id not in created_ids
    assert off_id not in created_ids


def test_run_due_reports_records_failure_and_advances():
    company_id, _ = _seed("SCHED4")
    headers = _auth(company_id)
    report_id = _saved_report(company_id, headers)
    now = datetime.now()
    with SessionLocal() as db:
        saved = db.get(SavedReport, report_id)
        # ar_ageing with an unparseable as_of makes execute_report raise.
        saved.report_type = "ar_ageing"
        saved.parameters_json = '{"as_of": "not-a-date"}'
        saved.schedule_cron = "0 9 * * *"
        saved.next_run_at = now - timedelta(hours=1)
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    assert len(created) == 1
    assert created[0].status == "failed"
    assert "error" in json.loads(created[0].result_json)
    with SessionLocal() as db:
        # The (valid) schedule still advances after a failed execution.
        assert db.get(SavedReport, report_id).next_run_at > now


def test_run_due_reports_parks_invalid_cron():
    company_id, _ = _seed("SCHED5")
    headers = _auth(company_id)
    report_id = _saved_report(company_id, headers)
    now = datetime.now()
    with SessionLocal() as db:
        saved = db.get(SavedReport, report_id)
        saved.schedule_cron = "bogus cron"
        saved.next_run_at = now - timedelta(hours=1)
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    # Execution itself succeeded; only the schedule cannot advance.
    assert len(created) == 1
    assert created[0].status == "completed"
    with SessionLocal() as db:
        assert db.get(SavedReport, report_id).next_run_at is None


def _schedule_with_email(company_id, headers, name="Emailed report", email="ops@example.com"):
    report_id = _saved_report(company_id, headers, name=name)
    r = client.post(
        f"/api/v1/saved-reports/{report_id}/schedule?schedule_cron=0+9+*+*+*&delivery_email={email}",
        json={}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["delivery_email"] == email
    return report_id


def test_scheduled_run_delivers_by_email(monkeypatch):
    import app.services.report_scheduler as scheduler

    sent = {}

    def fake_send(_db, to_email, subject, _body_text, attachment_bytes=None, filename=""):
        sent.update({"to": to_email, "subject": subject, "filename": filename,
                     "attachment": attachment_bytes})
        return {"sent": True, "to": to_email, "subject": subject}

    monkeypatch.setattr(scheduler, "send_text_email", fake_send)
    company_id, _ = _seed("SCHEDMAIL")
    headers = _auth(company_id)
    report_id = _schedule_with_email(company_id, headers)
    now = datetime.now()
    with SessionLocal() as db:
        db.get(SavedReport, report_id).next_run_at = now - timedelta(hours=1)
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    assert len(created) == 1
    run = created[0]
    assert run.status == "completed"
    assert run.delivery_status == "sent"
    assert run.delivered_at is not None
    assert sent["to"] == "ops@example.com"
    assert "Daily TB" in sent["subject"] or "trial_balance" in sent["subject"]
    assert sent["attachment"] is not None


def test_scheduled_run_email_skipped_when_smtp_unconfigured(monkeypatch):
    import app.services.email_sender as email_sender

    # Shared DB may hold SMTP settings from other tests; force unconfigured.
    from app.core.config import settings as app_settings
    monkeypatch.setattr(email_sender, "resolve_smtp", lambda _db: (None,))
    monkeypatch.setattr(app_settings, "smtp_host", "")
    company_id, _ = _seed("SCHEDMAIL2")
    headers = _auth(company_id)
    report_id = _schedule_with_email(company_id, headers, name="Skipped mail report")
    now = datetime.now()
    with SessionLocal() as db:
        db.get(SavedReport, report_id).next_run_at = now - timedelta(hours=1)
        db.commit()

    with SessionLocal() as db:
        created = run_due_reports(db, now)
    assert len(created) == 1
    # No SMTP configured anywhere: run still completes, delivery is skipped.
    assert created[0].status == "completed"
    assert created[0].delivery_status == "skipped"
    assert created[0].delivered_at is None
