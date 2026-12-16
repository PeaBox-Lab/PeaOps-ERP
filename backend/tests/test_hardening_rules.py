
import pytest

from app.security.policy import permission_for
from app.security.rules import create_refresh_token, hash_refresh_token
from app.security.sod import require_distinct_actor, require_version, validate_role_permissions


def test_health_is_public():assert permission_for('GET','/api/v1/health/ready') is None
def test_login_is_public():assert permission_for('POST','/api/v1/auth/login') is None
def test_reports_read_requires_view():assert permission_for('GET','/api/v1/reports/kpis')=='reports:view'
def test_general_read_requires_data_view():assert permission_for('GET','/api/v1/companies')=='data:view'
def test_journal_write_permission():assert permission_for('POST','/api/v1/journal-entries')=='finance:journal_create'
def test_inventory_write_permission():assert permission_for('POST','/api/v1/inventory/movements')=='inventory:write'
def test_unknown_write_is_protected():assert permission_for('POST','/api/v1/unknown')=='data:write'
def test_compatible_role_permissions():assert validate_role_permissions(['finance:journal_create','reports:view']) is True
def test_incompatible_finance_permissions_rejected():
 with pytest.raises(ValueError,match='Incompatible'):validate_role_permissions(['finance:journal_create','finance:journal_approve'])
def test_incompatible_admin_audit_rejected():
 with pytest.raises(ValueError,match='Incompatible'):validate_role_permissions(['admin:users','audit:security_review'])
def test_maker_cannot_approve_own_high_risk_action():
 with pytest.raises(PermissionError,match='Maker-checker'):require_distinct_actor('7','7','journal_post')
def test_distinct_checker_can_approve():assert require_distinct_actor('7','8','journal_post') is True
def test_low_risk_same_actor_allowed():assert require_distinct_actor('7','7','report_export') is True
def test_version_increments():assert require_version(3,3)==4
def test_stale_version_rejected():
 with pytest.raises(ValueError,match='Stale version'):require_version(2,3)
def test_refresh_tokens_are_random_and_hashable():
 a=create_refresh_token();b=create_refresh_token();assert a!=b;assert len(a)>=32;assert hash_refresh_token(a)!=hash_refresh_token(b)

class _Approval:
 def __init__(self,company_id=1,entity_type='journal_entry',entity_id='7',action='journal_post',status='approved',approved_by='9'):
  self.company_id=company_id;self.entity_type=entity_type;self.entity_id=entity_id;self.action=action;self.status=status;self.approved_by=approved_by

def test_approved_record_binds_exact_action_and_entity():
 from app.security.sod import require_approved_record
 assert require_approved_record(_Approval(),1,'journal_entry','7','journal_post') is True

def test_approved_record_rejects_wrong_entity():
 from app.security.sod import require_approved_record
 with pytest.raises(ValueError,match='target entity'):require_approved_record(_Approval(),1,'journal_entry','8','journal_post')

def test_approved_record_rejects_wrong_action():
 from app.security.sod import require_approved_record
 with pytest.raises(ValueError,match='authorize'):require_approved_record(_Approval(),1,'journal_entry','7','credit_override')

def test_pending_record_cannot_authorize():
 from app.security.sod import require_approved_record
 with pytest.raises(ValueError,match='not approved'):require_approved_record(_Approval(status='pending',approved_by=None),1,'journal_entry','7','journal_post')

def test_cross_company_approval_rejected():
 from app.security.sod import require_approved_record
 with pytest.raises(PermissionError,match='different company'):require_approved_record(_Approval(company_id=2),1,'journal_entry','7','journal_post')

def test_role_permission_catalog_rejects_unknown():
 with pytest.raises(ValueError,match='Unknown permission'):validate_role_permissions(['bogus:perm'])
 with pytest.raises(ValueError,match='Unknown permission'):validate_role_permissions(['finance:fly'])

def test_role_grant_cannot_exceed_actor_permissions():
 # Platform permissions are only grantable by platform super admins.
 with pytest.raises(PermissionError):validate_role_permissions(['super_admin:*'],actor_permissions={'admin:*'})
 with pytest.raises(PermissionError):validate_role_permissions(['admin:*'],actor_permissions={'admin:*'})
 # A limited admin cannot grant permissions it does not itself hold.
 with pytest.raises(PermissionError):validate_role_permissions(['finance:post'],actor_permissions={'admin:roles','data:view'})
 with pytest.raises(PermissionError):validate_role_permissions(['data:write'],actor_permissions={'data:view'})
 # Domain wildcards cannot be minted from exact permissions.
 with pytest.raises(PermissionError):validate_role_permissions(['finance:*'],actor_permissions={'finance:post'})

def test_role_grant_within_actor_permissions_allowed():
 assert validate_role_permissions(['data:view'],actor_permissions={'admin:roles','data:view'}) is True
 assert validate_role_permissions(['finance:post'],actor_permissions={'admin:*'}) is True
 assert validate_role_permissions(['super_admin:*'],actor_permissions={'super_admin:*'}) is True
 assert validate_role_permissions(['finance:*'],actor_permissions={'finance:*'}) is True

def test_every_nonpublic_route_has_principal_dependency():
 """Phase 2B uniformity gate: every routed endpoint in every api/*_routes.py
 module must take an authenticated principal (endpoint-level permission +
 tenant check), except the deliberately public/self-authenticating auth
 surface in routes.py."""
 import ast
 from pathlib import Path
 api_dir = Path(__file__).resolve().parent.parent / "app" / "api"
 exempt = {
     "/health/live", "/health/ready",          # public probes
     "/auth/login", "/auth/refresh",           # credential endpoints
     "/auth/sso/login", "/auth/sso/callback",  # public SSO entry points
     "/auth/logout",                            # authenticates via body refresh token
     "/auth/switch-company", "/me/companies",  # parse Bearer header themselves
 }
 missing = []
 for route_file in sorted(api_dir.glob("*_routes.py")):
     tree = ast.parse(route_file.read_text())
     for node in ast.walk(tree):
         if not isinstance(node, ast.FunctionDef):
             continue
         for d in node.decorator_list:
             if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and isinstance(d.func.value, ast.Name) and d.func.value.id == "router":
                 path = ast.literal_eval(d.args[0])
                 if path in exempt:
                     continue
                 if "principal" not in [a.arg for a in node.args.args]:
                     missing.append(f"{route_file.name}: {d.func.attr.upper()} {path} ({node.name})")
 assert not missing, "Endpoints without principal dependency: " + "; ".join(sorted(missing))

def test_secretbox_roundtrip_and_legacy_passthrough():
 from app.security.secretbox import decrypt_secret, encrypt_secret
 assert encrypt_secret("") == ""
 assert encrypt_secret(None) is None
 # Legacy plaintext (pre-encryption rows) passes through untouched.
 assert decrypt_secret("legacy-password") == "legacy-password"
 assert decrypt_secret("") == ""
 assert decrypt_secret(None) is None
 token = encrypt_secret("s3cr3t-value")
 assert token != "s3cr3t-value"
 assert token.startswith("enc:v1:")
 assert decrypt_secret(token) == "s3cr3t-value"
 # Re-encrypting an already-encrypted value is a no-op (update flows).
 assert encrypt_secret(token) == token

def test_rate_limiter_returns_429_for_login_spam():
 import uuid

 from fastapi.testclient import TestClient

 from app.core.db import SessionLocal
 from app.domain.models import Company
 from app.main import app
 with SessionLocal() as db:
     company = Company(code=f"RL-{uuid.uuid4().hex[:8]}".upper(), name="RL", base_currency="INR")
     db.add(company); db.commit(); company_id = company.id
 c = TestClient(app)
 codes = []
 for _ in range(12):
     r = c.post("/api/v1/auth/login", json={"company_id": company_id, "username": "ghost", "password": "whatever123"})
     codes.append(r.status_code)
 assert codes[:10] == [401] * 10, codes
 assert codes[10] == 429, codes;assert codes[11] == 429, codes
