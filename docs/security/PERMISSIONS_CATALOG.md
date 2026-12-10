
# Permissions Catalog

Permission names use `domain:action`; `domain:*` grants a domain and `admin:*` grants all current permissions.

Recommended domains: `admin`, `finance`, `sales`, `procurement`, `inventory`, `integration`, `reports`, `audit`, `support`.

Role creation and assignment validate permissions against the catalog in `backend/app/security/sod.py` (`KNOWN_PERMISSIONS` + domain wildcards): unknown permissions are rejected, and nobody can grant a permission they do not themselves hold. Platform permissions (`super_admin:*`, `admin:*`) can only be granted by a platform super admin, so a tenant admin can never mint platform privileges. Sensitive HR reads are layered on top of the generic `data:view` middleware check: employees and expense claims require `hr:view`; salary structures, payroll runs and payslips require `payroll:view` (in addition to `data:view`).

Initial administrative APIs enforce `admin:users` and `admin:roles`. PeaWork bridge configuration and connection tests require `integration:operate`; payroll and expense-claim pull/import additionally require `finance:post` so an integration operator alone cannot post to the GL. Bridge reads require `data:view`. The production-readiness checklist treats complete endpoint authorization coverage and segregation-of-duties testing as a GA blocker.

Suggested roles: Company Administrator, Finance Administrator, Accountant, AR Clerk, AP Clerk, Sales User, Credit Manager, Buyer, Requester, Warehouse User, Inventory Controller, Manager/Analyst, Auditor (read-only), Support Analyst, Integration Operator.
