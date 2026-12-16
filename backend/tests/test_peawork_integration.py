"""PeaWork HRMS → PeaOps finance bridge acceptance coverage."""
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

import app.api.peawork_routes as peawork_routes
from app.core.db import SessionLocal
from app.domain.models import (
    Account,
    Company,
    FiscalPeriod,
    IntegrationEvent,
    JournalEntry,
    PeaworkConnection,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.domain.peawork_rules import normalize_claim, normalize_export, normalize_run_metadata
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"
ORG_ID = "11111111-2222-3333-4444-555555555555"
TOKEN_ENV = "PEAWORK_TEST_SESSION_TOKEN"


def _seed(prefix: str, permissions: tuple[str, ...] = ("admin:*",), base_currency: str = "INR"):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency=base_currency)
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="bridge_user", name="Bridge user", system_role=True)
        db.add(role); db.flush()
        for permission in permissions:
            db.add(RolePermission(role_id=role.id, permission=permission))
        user = User(company_id=company.id, username="bridge", display_name="Bridge",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        accounts = {}
        for code, name, kind in [
            ("1000", "Cash & Bank", "bank"), ("2000", "Statutory Payable", "liability"),
            ("7000", "Salary Expense", "expense"), ("7100", "Employer Statutory Expense", "expense"),
            ("7200", "Employer Statutory Payable", "liability"), ("9000", "Salary Clearing", "asset"),
            ("7300", "Travel Expense", "expense"), ("2100", "Reimbursement Payable", "liability"),
        ]:
            account = Account(company_id=company.id, code=code, name=name, account_type=kind)
            db.add(account); db.flush(); accounts[code] = account.id
        db.commit()
        return company.id, accounts, suffix


def _auth(company_id: int):
    response = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "bridge",
                                                        "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _save_connection(company_id: int, accounts: dict, headers: dict, *, org_id: str = ORG_ID):
    payload = {
        "company_id": company_id,
        "base_url": "https://hr.example.test",
        "organization_id": org_id,
        "credential_env": TOKEN_ENV,
        "salary_expense_account_id": accounts["7000"],
        "statutory_payable_account_id": accounts["2000"],
        "employer_statutory_expense_account_id": accounts["7100"],
        "employer_statutory_payable_account_id": accounts["7200"],
        "salary_clearing_account_id": accounts["9000"],
        "expense_expense_account_id": accounts["7300"],
        "expense_payable_account_id": accounts["2100"],
        "account_mappings": {"custom allowance": accounts["7000"]},
        "expense_category_mappings": {"travel": accounts["7300"]},
    }
    response = client.post("/api/v1/integrations/peawork/connections", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _bundle(run_id: str = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", *, currency: str = "INR",
            status: str = "finalized", finalized_at: str = "2026-11-30T10:00:00",
            include_employer: bool = True):
    entries = [
        {"account": "Salaries & Wages Expense", "debit": 100000.0, "credit": 0.0},
        {"account": "PF Payable", "debit": 0.0, "credit": 20000.0},
        {"account": "Bank / Salary Clearing (INR)", "debit": 0.0, "credit": 80000.0},
    ]
    debits, credit_total = 100000.0, 100000.0
    if include_employer:
        entries.extend([
            {"account": "Employer Statutory Contribution Expense", "debit": 5000.0, "credit": 0.0},
            {"account": "Employer Statutory Contribution Payable", "debit": 0.0, "credit": 5000.0},
        ])
        debits += 5000.0
        credit_total += 5000.0
    run = {"id": run_id, "name": "November payroll", "status": status, "currency": currency,
           "finalized_at": finalized_at, "frozen": True, "pay_date": "2026-11-30",
           "period_start": "2026-11-01", "period_end": "2026-11-30"}
    export = {"run_id": run_id, "name": "November payroll", "currency": currency,
              "entries": entries, "total_debit": debits, "total_credit": credit_total, "balanced": True}
    return run, export


def _import(company_id: int, headers: dict, run: dict, export: dict, **kwargs):
    return client.post("/api/v1/integrations/peawork/payroll-runs/import",
                       json={"company_id": company_id, "run": run, "export": export, **kwargs},
                       headers=headers)


def test_payroll_import_posts_mapped_journal_and_replays(monkeypatch):
    company_id, accounts, _ = _seed("PWI")
    headers = _auth(company_id)
    monkeypatch.setenv(TOKEN_ENV, "service-session-token")
    _save_connection(company_id, accounts, headers)
    run, export = _bundle()

    first = _import(company_id, headers, run, export)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["replay"] is False
    journal_id = result["journal_entry_id"]
    assert journal_id

    with SessionLocal() as db:
        entry = db.get(JournalEntry, journal_id)
        assert entry.source_type == "peawork_payroll_run"
        assert entry.source_id == run["id"]
        assert {line.account_id: line.debit for line in entry.lines if line.debit} == {
            accounts["7000"]: 100000, accounts["7100"]: 5000,
        }
        assert sum(line.credit for line in entry.lines if line.account_id == accounts["2000"]) == 20000

    second = _import(company_id, headers, run, export)
    assert second.status_code == 200, second.text
    assert second.json()["replay"] is True
    assert second.json()["journal_entry_id"] == journal_id
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="peawork_payroll_run", source_id=run["id"]).count() == 1

    revised = {**run, "finalized_at": "2026-11-30T12:00:00"}
    revised_export = {**export, "run_id": run["id"]}
    revised_response = _import(company_id, headers, revised, revised_export)
    assert revised_response.status_code == 409, revised_response.text
    assert "reverse" in revised_response.json()["detail"].lower()

    dump = client.get(f"/api/v1/integrations/peawork/payroll-runs/{run['id']}/export"
                      f"?company_id={company_id}", headers=headers)
    assert dump.status_code == 200, dump.text
    assert dump.json()["export"]["total_debit"] == "105000.00"
    assert dump.json()["journal_entry_id"] == journal_id


def test_pull_uses_hrms_api_and_rejects_unfinalized_runs(monkeypatch):
    company_id, accounts, _ = _seed("PWP")
    headers = _auth(company_id)
    monkeypatch.setenv(TOKEN_ENV, "service-session-token")
    _save_connection(company_id, accounts, headers)
    run, export = _bundle(run_id="bbbbbbbb-cccc-dddd-eeee-ffffffffffff")

    def fake_fetch(_connection, path):
        if path == "/api/v1/payroll-runs":
            return [run]
        if path.endswith("/accounting-export"):
            return export
        raise AssertionError(f"Unexpected PeaWork path: {path}")

    monkeypatch.setattr(peawork_routes, "_fetch_json", fake_fetch)
    pulled = client.post("/api/v1/integrations/peawork/payroll-runs/pull",
                         json={"company_id": company_id, "run_id": run["id"]}, headers=headers)
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["replay"] is False

    draft, draft_export = _bundle(run_id="cccccccc-dddd-eeee-ffff-111111111111", status="approved",
                                  finalized_at="2026-11-30T11:00:00")
    monkeypatch.setattr(peawork_routes, "_fetch_json", lambda _connection, path: [draft] if path.endswith("payroll-runs") else draft_export)
    blocked = client.post("/api/v1/integrations/peawork/payroll-runs/pull",
                          json={"company_id": company_id, "run_id": draft["id"]}, headers=headers)
    assert blocked.status_code == 400, blocked.text
    assert "finalized" in blocked.json()["detail"].lower()


def test_payroll_posting_requires_finance_permission_and_tenant_scope():
    operator_id, operator_accounts, _ = _seed("PWC", ("data:view", "integration:operate"))
    other_id, _, _ = _seed("PWX", ("admin:*",))
    operator_headers = _auth(operator_id)
    other_headers = _auth(other_id)
    _save_connection(operator_id, operator_accounts, operator_headers)
    run, export = _bundle(run_id="dddddddd-eeee-ffff-1111-222222222222")

    denied = _import(operator_id, operator_headers, run, export)
    assert denied.status_code == 403, denied.text
    with SessionLocal() as db:
        assert db.query(IntegrationEvent).filter_by(company_id=operator_id).count() == 0

    crossed = _import(operator_id, other_headers, run, export)
    assert crossed.status_code == 403, crossed.text


def test_payroll_import_rejects_currency_and_unmapped_accounts():
    company_id, accounts, _ = _seed("PWR")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)
    usd_run, usd_export = _bundle(run_id="eeeeeeee-ffff-1111-2222-333333333333", currency="USD")
    assert _import(company_id, headers, usd_run, usd_export).status_code == 400

    run, export = _bundle(run_id="ffffffff-1111-2222-3333-444444444444")
    export["entries"].append({"account": "Unmapped Allowance", "debit": 100, "credit": 0})
    export["total_debit"] = 105100.0
    export["entries"].append({"account": "Unmapped Clearing", "debit": 0, "credit": 100})
    export["total_credit"] = 105100.0
    response = _import(company_id, headers, run, export)
    assert response.status_code == 409, response.text
    assert "mapped" in response.json()["detail"].lower()


def test_closed_period_blocks_payroll_import_without_persisting_event():
    company_id, accounts, _ = _seed("PWF")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)
    with SessionLocal() as db:
        db.add(FiscalPeriod(company_id=company_id, code="CLOSED-PW", name="Closed",
                            start_date=date(2026, 11, 1), end_date=date(2026, 11, 30), status="closed"))
        db.commit()
    run, export = _bundle(run_id="11111111-2222-3333-4444-aaaaaaaaaaaa")
    response = _import(company_id, headers, run, export)
    assert response.status_code == 409, response.text
    with SessionLocal() as db:
        assert db.query(IntegrationEvent).filter_by(company_id=company_id).count() == 0


def test_peawork_rules_reject_unbalanced_and_unfinalized_data():
    run, export = _bundle()
    export["entries"][0]["credit"] = 1.0
    with pytest.raises(ValueError, match="debit and credit"):
        normalize_export(export)
    export["entries"][0]["credit"] = 0.0
    export["balanced"] = False
    with pytest.raises(ValueError, match="not balanced"):
        normalize_export(export)
    export["balanced"] = True
    run["finalized_at"] = None
    with pytest.raises(ValueError, match="finalized_at"):
        normalize_run_metadata(run)


def _claim(claim_id: int = 42, *, currency: str = "INR", status: str = "reimbursed",
           category: str = "travel", reimbursed_on: str = "2026-11-30",
           org_id: str = ORG_ID, amount: float = 1250.0):
    return {
        "id": claim_id,
        "org_id": org_id,
        "title": "Client dinner",
        "category": category,
        "amount": amount,
        "currency": currency,
        "spent_on": "2026-11-28",
        "description": "Customer meeting",
        "status": status,
        "employee_id": "22222222-3333-4444-5555-666666666666",
        "approved_at": "2026-11-29T09:00:00+00:00",
        "reimbursed_on": reimbursed_on,
    }


def _import_claim(company_id: int, headers: dict, claim: dict, **kwargs):
    return client.post("/api/v1/integrations/peawork/expense-claims/import",
                       json={"company_id": company_id, "claim": claim, **kwargs}, headers=headers)


def test_expense_claim_import_posts_clearing_journal_and_replays():
    company_id, accounts, _ = _seed("PWE")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)
    claim = _claim()

    first = _import_claim(company_id, headers, claim)
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["replay"] is False
    journal_id = result["journal_entry_id"]

    with SessionLocal() as db:
        entry = db.get(JournalEntry, journal_id)
        assert entry.source_type == "peawork_expense_claim"
        assert entry.source_id == "42"
        assert sum(line.debit for line in entry.lines if line.account_id == accounts["7300"]) == 1250
        assert sum(line.credit for line in entry.lines if line.account_id == accounts["9000"]) == 1250

    replay = _import_claim(company_id, headers, claim)
    assert replay.status_code == 200, replay.text
    assert replay.json()["replay"] is True
    assert replay.json()["journal_entry_id"] == journal_id

    revised = {**claim, "reimbursed_on": "2026-12-01"}
    blocked = _import_claim(company_id, headers, revised)
    assert blocked.status_code == 409, blocked.text
    assert "reverse" in blocked.json()["detail"].lower()

    dump = client.get("/api/v1/integrations/peawork/expense-claims/42/export"
                      f"?company_id={company_id}", headers=headers)
    assert dump.status_code == 200, dump.text
    assert dump.json()["claim"]["amount"] == "1250.00"
    assert dump.json()["journal_entry_id"] == journal_id


def test_expense_claim_pull_uses_hrms_api_and_rejects_non_terminal_claims(monkeypatch):
    company_id, accounts, _ = _seed("PWL")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)

    monkeypatch.setattr(peawork_routes, "_fetch_json", lambda _connection, _path: _claim())
    pulled = client.post("/api/v1/integrations/peawork/expense-claims/pull",
                         json={"company_id": company_id, "claim_id": 43}, headers=headers)
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["journal_entry_id"]

    monkeypatch.setattr(peawork_routes, "_fetch_json",
                        lambda _connection, _path: _claim(claim_id=44, status="approved"))
    blocked = client.post("/api/v1/integrations/peawork/expense-claims/pull",
                          json={"company_id": company_id, "claim_id": 44}, headers=headers)
    assert blocked.status_code == 400, blocked.text
    assert "reimbursed" in blocked.json()["detail"].lower()

    monkeypatch.setattr(peawork_routes, "_fetch_json",
                        lambda _connection, _path: _claim(claim_id=45, org_id="99999999-9999-9999-9999-999999999999"))
    crossed = client.post("/api/v1/integrations/peawork/expense-claims/pull",
                          json={"company_id": company_id, "claim_id": 45}, headers=headers)
    assert crossed.status_code == 400, crossed.text
    assert "organisation" in crossed.json()["detail"].lower()


def test_expense_claim_posting_enforces_finance_permission_and_tenant_scope():
    operator_id, operator_accounts, _ = _seed("PWO", ("data:view", "integration:operate"))
    other_id, _, _ = _seed("PWX", ("admin:*",))
    operator_headers = _auth(operator_id)
    other_headers = _auth(other_id)
    _save_connection(operator_id, operator_accounts, operator_headers)

    denied = _import_claim(operator_id, operator_headers, _claim(claim_id=46))
    assert denied.status_code == 403, denied.text

    crossed = _import_claim(operator_id, other_headers, _claim(claim_id=46))
    assert crossed.status_code == 403, crossed.text

    with SessionLocal() as db:
        assert db.query(IntegrationEvent).filter_by(
            company_id=operator_id, process_type="peawork_expense_claim").count() == 0


def test_expense_claim_import_rejects_currency_and_unmapped_categories():
    company_id, accounts, _ = _seed("PWR")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)

    usd = _import_claim(company_id, headers, _claim(claim_id=47, currency="USD"))
    assert usd.status_code == 400, usd.text

    mapped_id, mapped_accounts, _ = _seed("PWM")
    mapped_headers = _auth(mapped_id)
    payload = {
        "company_id": mapped_id,
        "base_url": "https://hr.example.test",
        "organization_id": ORG_ID,
        "credential_env": TOKEN_ENV,
        "salary_expense_account_id": mapped_accounts["7000"],
        "salary_clearing_account_id": mapped_accounts["9000"],
        "expense_category_mappings": {"travel": mapped_accounts["7300"]},
    }
    saved = client.post("/api/v1/integrations/peawork/connections", json=payload, headers=mapped_headers)
    assert saved.status_code == 200, saved.text
    unmapped = _import_claim(mapped_id, mapped_headers, _claim(claim_id=48, category="meals"))
    assert unmapped.status_code == 409, unmapped.text
    assert "clearing" in unmapped.json()["detail"].lower() or "expense" in unmapped.json()["detail"].lower()


def test_closed_period_blocks_claim_import_without_persisting_event():
    company_id, accounts, _ = _seed("PWF")
    headers = _auth(company_id)
    _save_connection(company_id, accounts, headers)
    with SessionLocal() as db:
        db.add(FiscalPeriod(company_id=company_id, code="CLOSED-EC", name="Closed claims",
                            start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), status="closed"))
        db.commit()
    response = _import_claim(company_id, headers, _claim(claim_id=49, reimbursed_on="2026-12-15"))
    assert response.status_code == 409, response.text
    with SessionLocal() as db:
        assert db.query(IntegrationEvent).filter_by(
            company_id=company_id, process_type="peawork_expense_claim").count() == 0


def test_peawork_rules_reject_non_terminal_and_invalid_claims():
    with pytest.raises(ValueError, match="reimbursed"):
        normalize_claim(_claim(status="approved"))
    with pytest.raises(ValueError, match="three-letter"):
        normalize_claim(_claim(currency="IN"))
    with pytest.raises(ValueError, match="greater than zero"):
        normalize_claim(_claim(amount=0))


def test_peawork_connection_rejects_secret_env_names_and_private_urls():
    """Regression (2026-12-10 audit, backend P0-4): credential_env previously
    accepted any env-var name, so a tenant integration operator could point
    base_url at their server, name PEAOPS_SECRET_KEY as the credential env,
    and receive the platform signing secret as a Bearer token on the
    connection test/pull. Credential env names must now be PEAWORK_-prefixed,
    and base URLs must not target private/loopback/link-local addresses."""
    from app.domain.peawork_rules import normalize_base_url, validate_env_name

    with pytest.raises(ValueError, match="PEAWORK_"):
        validate_env_name("PEAOPS_SECRET_KEY")
    with pytest.raises(ValueError, match="PEAWORK_"):
        validate_env_name("DATABASE_URL")
    assert validate_env_name("PEAWORK_SESSION_TOKEN") == "PEAWORK_SESSION_TOKEN"

    for url in ("http://169.254.169.254/latest/meta-data", "http://10.0.0.5:8000",
                "http://192.168.1.20/api", "http://localhost:8000", "https://user:pass@hr.example.test"):
        with pytest.raises(ValueError, match="PeaWork base URL"):
            normalize_base_url(url)
    assert normalize_base_url("https://hr.example.test") == "https://hr.example.test"


def test_peawork_egress_blocks_private_resolution_and_honours_allowlist(monkeypatch):
    """Phase 2B: a tenant-configured PeaWork hostname resolving to a
    non-public address (internal service / cloud metadata via DNS) must be
    refused before any fetch, unless the operator allowlisted the host."""
    import socket as _socket

    from fastapi import HTTPException as _HTTPException

    from app.core.config import settings
    from app.domain.peawork_rules import host_matches_allowlist

    assert host_matches_allowlist("hr.example.com", ["hr.example.com"])
    assert host_matches_allowlist("a.hr.example.com", ["*.example.com"])
    assert not host_matches_allowlist("example.com", ["*.example.com"])
    assert not host_matches_allowlist("evil.com", ["hr.example.com"])

    connection = PeaworkConnection(company_id=1, organization_id=ORG_ID,
                                   base_url="https://hr.example.test", credential_env=TOKEN_ENV)

    def fake_private(_host, port, _proto=0, *_args, **_kwargs):
        return [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("10.0.0.9", port))]

    def fake_public(_host, port, _proto=0, *_args, **_kwargs):
        return [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(settings, "peawork_allowed_hosts", "")
    monkeypatch.setattr(peawork_routes.socket, "getaddrinfo", fake_private)
    with pytest.raises(_HTTPException) as exc:
        peawork_routes._validate_egress(connection)
    assert exc.value.status_code == 409

    monkeypatch.setattr(peawork_routes.socket, "getaddrinfo", fake_public)
    peawork_routes._validate_egress(connection)  # public resolution passes

    # Operator-allowlisted host is trusted even when it resolves privately.
    monkeypatch.setattr(settings, "peawork_allowed_hosts", "hr.example.test")
    monkeypatch.setattr(peawork_routes.socket, "getaddrinfo", fake_private)
    peawork_routes._validate_egress(connection)

    # With an allowlist configured, other hosts are rejected outright.
    monkeypatch.setattr(settings, "peawork_allowed_hosts", "other.example.com")
    with pytest.raises(_HTTPException) as exc2:
        peawork_routes._validate_egress(connection)
    assert exc2.value.status_code == 409


def test_peawork_fetch_disables_redirects(monkeypatch):
    import socket as _socket

    from app.core.config import settings

    monkeypatch.setenv(TOKEN_ENV, "service-session-token")
    monkeypatch.setattr(settings, "peawork_allowed_hosts", "")
    monkeypatch.setattr(peawork_routes.socket, "getaddrinfo",
                        lambda _host, port, _proto=0, *_a, **_k: [(_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))])
    captured = {}

    class _Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True}

    def fake_get(url, **kwargs):
        captured.update(kwargs)
        captured["url"] = url
        return _Response()

    monkeypatch.setattr(peawork_routes.httpx, "get", fake_get)
    connection = PeaworkConnection(company_id=1, organization_id=ORG_ID,
                                   base_url="https://hr.example.test", credential_env=TOKEN_ENV)
    assert peawork_routes._fetch_json(connection, "/api/v2/ping") == {"ok": True}
    assert captured["follow_redirects"] is False
    assert captured["headers"]["Authorization"] == "Bearer service-session-token"
