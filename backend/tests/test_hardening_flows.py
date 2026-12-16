"""End-to-end proof for the critical hardening fixes."""
import uuid
from datetime import date
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import (
    Account,
    ApprovalRecord,
    Company,
    Party,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.main import app
from app.security.mfa import totp_code
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"


def _seed_company(prefix: str, perms=("admin:*",)):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        for permission in perms:
            db.add(RolePermission(role_id=role.id, permission=permission))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return company.id, suffix


def _auth(company_id: int, mfa_code: str | None = None):
    payload = {"company_id": company_id, "username": "admin", "password": PASSWORD}
    if mfa_code:
        payload["mfa_code"] = mfa_code
    r = client.post("/api/v1/auth/login", json=payload)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_account(headers, company_id: int, code: str):
    r = client.post("/api/v1/accounts", json={"company_id": company_id, "code": code,
                                              "name": code, "account_type": "asset"}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_mfa_setup_verify_and_principal_binding():
    company_id, _ = _seed_company("MFA")
    headers = _auth(company_id)

    setup = client.get("/api/v1/auth/mfa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["enabled"] is False
    # A pending secret is not enforced until the enrollment code is verified.
    assert _auth(company_id)

    verify = client.post("/api/v1/auth/mfa/verify", params={"code": totp_code(secret)}, headers=headers)
    assert verify.status_code == 200, verify.text
    assert client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin",
                                                    "password": PASSWORD}).status_code == 401

    login = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin",
                                                    "password": PASSWORD, "mfa_code": totp_code(secret)})
    assert login.status_code == 200, login.text
    enrolled_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/v1/auth/mfa/setup", headers=enrolled_headers).status_code == 409

    reset = client.post("/api/v1/auth/mfa/reset",
                        params={"refresh_token": login.json()["refresh_token"]}, headers=enrolled_headers)
    assert reset.status_code == 200, reset.text
    # Reset revokes every active session for the user, including the one used to reset.
    assert client.get("/api/v1/me/companies", headers=enrolled_headers).status_code == 401
    assert _auth(company_id)


def test_path_id_tenant_isolation_for_journal_and_project_tasks():
    a_id, _ = _seed_company("ISOA")
    b_id, suffix = _seed_company("ISOB")
    ha, hb = _auth(a_id), _auth(b_id)

    acc1 = _create_account(hb, b_id, f"BA{suffix}")
    acc2 = _create_account(hb, b_id, f"BB{suffix}")
    journal = client.post("/api/v1/journal-entries", json={
        "company_id": b_id, "reference": f"ISO-JV-{suffix}", "description": "Tenant isolation",
        "lines": [{"account_id": acc1, "debit": 100}, {"account_id": acc2, "credit": 100}],
    }, headers=hb)
    assert journal.status_code == 200, journal.text
    entry_id = journal.json()["id"]

    forbidden = client.post(f"/api/v1/journal-entries/{entry_id}/post?approval_id=1", json={}, headers=ha)
    assert forbidden.status_code == 403, forbidden.text

    project = client.post("/api/v1/projects", json={
        "company_id": b_id, "code": f"ISO-P-{suffix}", "name": "Isolated project",
        "start_date": str(date.today()),
    }, headers=hb)
    assert project.status_code == 200, project.text
    assert client.get(f"/api/v1/projects/{project.json()['id']}/tasks", headers=ha).status_code == 403


def test_work_order_requires_same_company_bom():
    a_id, suffix_a = _seed_company("WOA")
    b_id, suffix_b = _seed_company("WOB")
    ha, hb = _auth(a_id), _auth(b_id)

    item_a = client.post("/api/v1/items", json={"company_id": a_id, "sku": f"WA-{suffix_a}",
                                                "name": "A item"}, headers=ha).json()["id"]
    item_b = client.post("/api/v1/items", json={"company_id": b_id, "sku": f"WB-{suffix_b}",
                                                "name": "B item"}, headers=hb).json()["id"]
    bom_a = client.post("/api/v1/bill-of-materials", json={"company_id": a_id, "item_id": item_a,
                                                           "revision": 1}, headers=ha).json()["id"]
    bom_b = client.post("/api/v1/bill-of-materials", json={"company_id": b_id, "item_id": item_b,
                                                           "revision": 1}, headers=hb).json()["id"]

    def payload(bom_id):
        return {"company_id": a_id, "number": f"WO-{suffix_a}", "bom_id": bom_id,
                "planned_date": str(date.today()), "quantity": 1}
    assert client.post("/api/v1/work-orders", json=payload(bom_b), headers=ha).status_code == 404
    assert client.post("/api/v1/work-orders", json=payload(999999), headers=ha).status_code == 404
    no_bom = payload(bom_a); no_bom.pop("bom_id")
    assert client.post("/api/v1/work-orders", json=no_bom, headers=ha).status_code == 422
    assert client.post("/api/v1/work-orders", json=payload(bom_a), headers=ha).status_code == 200


def test_e_invoice_xml_escapes_dynamic_text():
    company_id, suffix = _seed_company("XML")
    headers = _auth(company_id)
    party = client.post("/api/v1/parties", json={"company_id": company_id, "party_type": "customer",
                                                 "code": f"XP-{suffix}", "name": "Party & Co <trusted>"},
                        headers=headers)
    assert party.status_code == 200, party.text
    invoice = client.post("/api/v1/invoices", json={
        "company_id": company_id, "party_id": party.json()["id"], "invoice_type": "ar",
        "number": f"INV & <{suffix}>", "invoice_date": str(date.today()),
        "due_date": str(date.today()), "lines": [{"description": "Consulting <script>",
                                                  "quantity": 1, "unit_price": 100, "tax_rate": 0}],
    }, headers=headers)
    assert invoice.status_code == 200, invoice.text

    xml = client.get(f"/api/v1/invoices/{invoice.json()['id']}/e-invoice.xml", headers=headers)
    assert xml.status_code == 200, xml.text
    assert "&amp;" in xml.text
    assert "&lt;script&gt;" in xml.text
    assert "<script>" not in xml.text
    ElementTree.fromstring(xml.text)


def test_report_run_returns_real_data_and_row_count():
    company_id, suffix = _seed_company("RPT")
    headers = _auth(company_id)
    acc1 = _create_account(headers, company_id, f"RA{suffix}")
    acc2 = _create_account(headers, company_id, f"RB{suffix}")
    journal = client.post("/api/v1/journal-entries", json={
        "company_id": company_id, "reference": f"RPT-JV-{suffix}", "description": "Report data",
        "lines": [{"account_id": acc1, "debit": 500}, {"account_id": acc2, "credit": 500}],
    }, headers=headers)
    assert journal.status_code == 200, journal.text
    entry_id = journal.json()["id"]

    with SessionLocal() as db:
        db.add(ApprovalRecord(company_id=company_id, entity_type="journal_entry", entity_id=str(entry_id),
                              action="journal_post", requested_by="maker", status="approved",
                              approved_by="approver", version=1))
        db.commit()
    posted = client.post(f"/api/v1/journal-entries/{entry_id}/post?approval_id=1", json={}, headers=headers)
    assert posted.status_code == 200, posted.text

    run = client.post("/api/v1/reports/run", json={"company_id": company_id, "report_type": "trial_balance",
                                                    "parameters": {}}, headers=headers)
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["row_count"] >= 2
    assert any(row["code"] == f"RA{suffix}" for row in body["data"])
    assert body["generated_by"].isdigit()


def test_platform_permissions_are_not_inherited_by_company_admins():
    admin_id, _ = _seed_company("ADM")
    super_id, _ = _seed_company("SUP", perms=("super_admin:*",))
    params = {"company_id": admin_id, "entity": "employees"}
    body = "sku,name\nE-1,Example\n"

    assert client.post("/api/v1/admin/bulk-import", params=params, json=body,
                       headers=_auth(admin_id)).status_code == 403
    allowed = client.post("/api/v1/admin/bulk-import", params=params, json=body,
                          headers=_auth(super_id))
    assert allowed.status_code == 400, allowed.text
    assert "Unsupported entity" in allowed.json()["detail"]


def test_role_creation_cannot_escalate_beyond_actor():
    company_id, _ = _seed_company("ROLESC", perms=("admin:roles", "data:view", "data:write"))
    headers = _auth(company_id)

    def create(code, permissions):
        return client.post("/api/v1/admin/roles", json={
            "company_id": company_id, "code": code, "name": code, "permissions": permissions,
        }, headers=headers)

    assert create("esc1", ["super_admin:*"]).status_code == 403
    assert create("esc2", ["admin:*"]).status_code == 403
    assert create("esc3", ["finance:post"]).status_code == 403
    assert create("esc4", ["bogus:perm"]).status_code == 409
    assert create("ok1", ["data:view"]).status_code == 200


def test_password_change_revokes_other_sessions_only():
    company_id, _ = _seed_company("PWREV")
    first = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    second = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    h_first = {"Authorization": f"Bearer {first.json()['access_token']}"}

    changed = client.post("/api/v1/auth/change-password", json={
        "company_id": company_id, "username": "admin",
        "current_password": PASSWORD, "new_password": "Admin@123457",
    }, headers=h_first)
    assert changed.status_code == 200, changed.text

    # The other session is revoked: its refresh token no longer works.
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": second.json()["refresh_token"]}).status_code == 401
    # The session that proved knowledge of the old password stays usable.
    assert client.get("/api/v1/me/companies", headers=h_first).status_code == 200
    # And the new password authenticates.
    assert client.post("/api/v1/auth/login", json={
        "company_id": company_id, "username": "admin", "password": "Admin@123457"}).status_code == 200


def test_dsr_delete_revokes_sessions():
    with SessionLocal() as db:
        victim_company = Company(code=f"DSR-{uuid.uuid4().hex[:6]}", name="DSR victim", base_currency="INR")
        db.add(victim_company); db.flush()
        role = Role(company_id=victim_company.id, code="viewer", name="Viewer", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="data:view"))
        victim = User(company_id=victim_company.id, username="victim", display_name="Victim",
                      password_hash=hash_password(PASSWORD))
        db.add(victim); db.flush()
        db.add(UserRole(user_id=victim.id, role_id=role.id))
        db.commit()
        victim_company_id = victim_company.id

    super_id, _ = _seed_company("DSRSUP", perms=("super_admin:*",))
    login = client.post("/api/v1/auth/login", json={
        "company_id": victim_company_id, "username": "victim", "password": PASSWORD})
    assert login.status_code == 200, login.text
    h_victim = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/v1/me/companies", headers=h_victim).status_code == 200

    deleted = client.post("/api/v1/dsr/delete", params={"company_id": victim_company_id, "username": "victim"},
                          headers=_auth(super_id))
    assert deleted.status_code == 200, deleted.text
    assert client.get("/api/v1/me/companies", headers=h_victim).status_code == 401
    # Middleware-protected data routes must also refuse the disabled user,
    # not just endpoints that check active themselves.
    assert client.get(f"/api/v1/items?company_id={victim_company_id}", headers=h_victim).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}).status_code == 401


def _enroll_mfa(company_id: int):
    headers = _auth(company_id)
    secret = client.get("/api/v1/auth/mfa/setup", headers=headers).json()["secret"]
    assert client.post("/api/v1/auth/mfa/verify", params={"code": totp_code(secret)}, headers=headers).status_code == 200
    login = client.post("/api/v1/auth/login", json={
        "company_id": company_id, "username": "admin", "password": PASSWORD, "mfa_code": totp_code(secret)})
    assert login.status_code == 200, login.text
    return secret, login


def test_mfa_reset_requires_password_or_refresh_token():
    company_id, _ = _seed_company("MFARESET")
    _secret, login = _enroll_mfa(company_id)
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # A bare stolen access token is not enough to disable MFA.
    assert client.post("/api/v1/auth/mfa/reset", headers=headers).status_code == 401
    # MFA is still enforced afterwards.
    assert client.post("/api/v1/auth/login", json={
        "company_id": company_id, "username": "admin", "password": PASSWORD}).status_code == 401

    # Re-authenticating with the account password authorizes the reset.
    reset = client.post("/api/v1/auth/mfa/reset", params={"current_password": PASSWORD}, headers=headers)
    assert reset.status_code == 200, reset.text
    assert client.post("/api/v1/auth/login", json={
        "company_id": company_id, "username": "admin", "password": PASSWORD}).status_code == 200


def test_mfa_failures_count_toward_lockout():
    company_id, _ = _seed_company("MFALOCK")
    secret, _login = _enroll_mfa(company_id)

    for _ in range(5):
        r = client.post("/api/v1/auth/login", json={
            "company_id": company_id, "username": "admin", "password": PASSWORD, "mfa_code": "000000"})
        assert r.status_code == 401, r.text

    # Even the correct code is refused while the account is locked.
    r = client.post("/api/v1/auth/login", json={
        "company_id": company_id, "username": "admin", "password": PASSWORD, "mfa_code": totp_code(secret)})
    assert r.status_code == 401, r.text


def test_platform_secrets_are_encrypted_at_rest():
    """Regression (2026-12-10 audit): SMTP password and SSO client secret
    were stored verbatim; a DB leak yielded live credentials. They must be
    stored encrypted (decryptable by the app, never returned by the API)."""
    from sqlalchemy import select

    from app.domain.models import SmtpSetting, SsoSetting

    super_id, _ = _seed_company("SECSTORE", perms=("super_admin:*",))
    headers = _auth(super_id)

    r = client.put("/api/v1/admin/smtp-settings", json={
        "host": "smtp.example.com", "port": 587, "username": "mailer", "password": "smtp-secret-pw",
        "from_address": "erp@example.com", "use_tls": True, "active": True,
    }, headers=headers)
    assert r.status_code == 200, r.text
    assert "password" not in r.json()

    r = client.put("/api/v1/admin/sso-settings", json={
        "issuer": "https://idp.example.com", "client_id": "peaops", "client_secret": "sso-secret-value",
        "redirect_uri": "https://erp.example.com/callback", "scopes": "openid", "active": True,
    }, headers=headers)
    assert r.status_code == 200, r.text
    assert "client_secret" not in r.json()

    with SessionLocal() as db:
        smtp = db.scalar(select(SmtpSetting))
        assert smtp.password.startswith("enc:v1:")
        assert "smtp-secret-pw" not in smtp.password
        sso = db.scalar(select(SsoSetting))
        assert sso.client_secret.startswith("enc:v1:")
        assert "sso-secret-value" not in sso.client_secret


def test_mfa_verify_is_rate_limited_per_account():
    """Credential-adjacent endpoints beyond login/refresh are limited too:
    repeated MFA verify attempts from one account/IP must eventually 429."""
    company_id, _ = _seed_company("MFARL")
    headers = _auth(company_id)
    client.get("/api/v1/auth/mfa/setup", headers=headers)

    codes = []
    for _ in range(12):
        r = client.post("/api/v1/auth/mfa/verify", params={"code": "000000"}, headers=headers)
        codes.append(r.status_code)
    assert 429 in codes, codes


def test_audit_events_record_actor_and_company():
    """Regression (2026-12-10 audit): AuditEvent.actor always defaulted to
    'system' and audit rows had no company scope, so financial postings and
    master-data writes could not be attributed. Both route-level audit()
    and finance _audit() must record the acting user and company."""
    from app.domain.models import AuditEvent, PostingProfile

    company_id, suffix = _seed_company("AUDIT")
    with SessionLocal() as db:
        admin_user = db.query(User).filter(User.company_id == company_id, User.username == "admin").one()
        admin_id = admin_user.id
        # Payment creation posts GL atomically (Phase 2B), so the company
        # needs receivable/payable/clearing accounts and posting profiles.
        ar_acct = Account(company_id=company_id, code="1100", name="Accounts Receivable", account_type="asset")
        ap_acct = Account(company_id=company_id, code="2000", name="Accounts Payable", account_type="liability")
        clearing_acct = Account(company_id=company_id, code="9000", name="Bank Clearing", account_type="asset")
        db.add_all([ar_acct, ap_acct, clearing_acct]); db.flush()
        db.add(PostingProfile(company_id=company_id, profile_type="sales", receivable_account_id=ar_acct.id))
        db.add(PostingProfile(company_id=company_id, profile_type="procurement",
                              payable_account_id=ap_acct.id, clearing_account_id=clearing_acct.id))
        party = Party(company_id=company_id, party_type="customer", code=f"CUST-{suffix}", name="Audit party")
        db.add(party); db.commit()
        party_id = party.id
    headers = _auth(company_id)

    payment = client.post("/api/v1/payments", json={
        "company_id": company_id, "party_id": party_id, "payment_type": "receipt",
        "reference": f"RCPT-{suffix}", "payment_date": "2026-11-18", "amount": "100",
    }, headers=headers)
    assert payment.status_code == 200, payment.text

    currency = client.post("/api/v1/finance/currencies", json={
        "company_id": company_id, "code": "EUR", "name": "Euro",
    }, headers=headers)
    assert currency.status_code == 200, currency.text

    with SessionLocal() as db:
        payment_event = db.query(AuditEvent).filter_by(
            action="post", entity_type="receipt", entity_id=str(payment.json()["id"])).one()
        assert payment_event.actor == str(admin_id)
        assert payment_event.company_id == company_id

        currency_event = db.query(AuditEvent).filter_by(
            action="create", entity_type="currency", entity_id=str(currency.json()["id"])).one()
        assert currency_event.actor == str(admin_id)
        assert currency_event.company_id == company_id
