# PeaOps ERP — Market Gap Analysis and Revamp Roadmap

**Date:** 2026-11-30
**Scope:** Full codebase, feature, deployment, documentation and market-fit audit of the PeaOps ERP repository at `f991df6`.
**Purpose:** Define the gap between the current controlled-pilot build and a credible small/medium-business ERP release, then sequence the revamp work with measurable exit criteria.

This document supersedes the aspirational timelines in `docs/ROADMAP.md` and `docs/ADVANCED_ROADMAP.md`. Those files remain useful as historical feature catalogues; this document is the working plan.

---

## 1. What the product is today

PeaOps has a broad ERP skeleton with real domain logic, not merely a UI shell:

- **Finance:** chart of accounts, balanced journals, period guard, invoices, payments/allocations, ageing, trial balance, P&L, balance sheet, KPIs, approval binding and SoD checks.
- **Sales/procurement/inventory:** quotes, orders, deliveries, purchase requests, RFQs, supplier quotes, POs, GRNs, weighted-average valuation, reservations, reorder policies, stock transfers, landed costs and three-way matching.
- **Multi-company:** company switching, holding-group models, superadmin provisioning with one-time generated passwords, tenant-isolation middleware and tests.
- **Documents/workflow:** PDFs, CSV/XLSX export, SMTP or `mailto:` fallback, GST e-invoice JSON, generic OIDC settings and callback.
- **Operations:** Dockerized Postgres/FastAPI/React/nginx stack, backup/restore drill scripts, Prometheus alert samples, k6 smoke results, extensive role-based docs and hidden-console desktop launcher scripts.

Current release classification: **controlled pilot candidate**, not public GA. The existing `README.md`, production-readiness checklist and v0.8.2 release notes already identify MFA/SSO, authorization coverage, concurrency evidence, browser E2E and recovery drills as blockers. The three audits below confirm those blockers and add concrete defects.

---

## 2. Market requirements for SME ERP

### 2.1 Cross-market essentials

Research across small and mid-market buyers consistently puts the following in the must-have set:

| Requirement | Why SMEs buy it |
|---|---|
| Finance/GL, AP, AR, bank reconciliation, budgets, multi-currency | Single source of truth for cash, statutory reporting and decisions |
| Inventory with valuation, reorder points, reservations and traceability | Avoid stockouts, dead stock and margin leakage |
| Sales/CRM: leads → quotes → orders → invoices | One customer record and a visible pipeline |
| Procurement: requests → RFQ → PO → receipt → three-way match | Spend control and auditability |
| Reporting/dashboards, export and print | Owners and accountants need usable outputs, not just data entry |
| RBAC, approvals, immutable audit trail | Small teams still need segregation of duties |
| Cloud or local deployment, backup/restore, data isolation | Trust, business continuity and client hosting |

### 2.2 India-specific essentials

| Requirement | Current PeaOps status |
|---|---|
| GST invoice fields, HSN/SAC, place of supply, CGST/SGST vs IGST | Foundation added; payload was incomplete/inconsistent — P1 fix in this revamp |
| GST e-invoice IRN/QR and GSTR-1/GSTR-3B exports | JSON payload only; IRN registration and returns not implemented |
| E-way bill generation | Missing |
| TDS/TCS withholding and reports | Missing |
| Payroll PF/ESI/professional tax and TDS | No HR/payroll module before this revamp |
| Local currency formatting and INR defaults | Present in frontend money helper and defaults |

### 2.3 Buyer-facing expectations not yet met

- Full CRUD and document lifecycle (edit, cancel, void, reverse), not only create/list.
- Guided forms that still work after company switches and token refresh.
- Global search results that open the related record.
- Real report execution/scheduling rather than metadata rows.
- Production-safe SSO with state/PKCE and correct tenant mapping.
- Installers that work on a clean VM without manual fixes.
- Automated restore drills, monitoring stack, load-test gates and release provenance.

---

## 3. Consolidated audit findings

Evidence is in `docs/audit/CODE_AUDIT.md`, `docs/audit/USABILITY_AUDIT.md`, `docs/audit/PHASE_A_COMPLETED.md`, and the backend/frontend/deployment audit reports produced on 2026-11-30.

### 3.1 P0 — release blockers

| # | Finding | Impact | Revamp action |
|---|---|---|---|
| P0-1 | Frontend `DataTable` returned before hooks when `rows` was null; data arrival changed hook count | React crash on list pages | Fixed: unconditional hooks, memoized columns/paging, row-click support |
| P0-2 | PDF/XML downloads used unauthenticated `window.open('/api/v1/...')` | 401 for protected documents | Fixed: `apiBlob`, `apiDownload`, `apiPreview` with Bearer token and silent refresh |
| P0-3 | API contract mismatches: ageing `invoice_type`, SMTP `PUT`, MFA verify query, depreciation/schedule query, lead/opportunity query, approval `journal_entry`, dynamic project task path | Forms fail despite valid input | Fixed in `main.tsx`, `typedForms.tsx`, `specForm.tsx` |
| P0-4 | MFA setup selected arbitrary first company user and never enabled MFA; reset was a no-op | MFA unusable | Fixed: principal-bound setup/verify/reset and session revocation |
| P0-5 | Tenant checks covered query/body `company_id` only; path IDs were unscoped | Cross-tenant read/mutation risk | Fixed: shared path-ID company guard and tests |
| P0-6 | SSO had no state validation or PKCE; user lookup ignored configured company | Account takeover / cross-tenant login risk | Fixed: signed state, expiry, PKCE and company mapping |
| P0-7 | Refresh tokens reusable; JWT accepted weak/missing claims; access tokens not bound to active session | Session theft window | Fixed: refresh rotation, full claim checks and active-session binding |
| P0-8 | Tenant provisioning created admin with no role/permissions | New companies unusable | Fixed: role/permissions, password policy and duplicate handling |
| P0-9 | Work order could commit NULL `bom_id` into non-nullable column | 500 on create | Fixed: schema/route validation and test |
| P0-10 | Linux installer preflight never received `.env`; Let's Encrypt copy quoted braces; Makefile used different env filename; scripts not executable | Clean VM install fails | Deployment workstream |

### 3.2 P1 — must fix before general availability

- Invoice/payment postings do not create GL entries; subledgers and trial balance diverge.
- GRN updates PO quantities but not inventory balances/movements.
- Bank reconciliation, depreciation, consolidation and treasury endpoints are record-only.
- `/reports/run` records metadata only; scheduled reports have no scheduler; saved-report owner is client-controlled.
- GST e-invoice is a payload builder without IRN/QR; XML built with raw f-strings; PDF text not escaped.
- Audit events lack company scope and default to actor `system`; no tamper evidence or retention.
- HR/payroll, CRM depth, project timesheets, manufacturing MRP and service/support are absent or shallow.
- No update/delete/cancel/void lifecycle for most documents; 12+ pages had no view/list mode.
- Production nginx publishes `/docs` and `/openapi.json`; proxy trusts all forwarded IPs; no proxy rate limits.
- Secrets such as SMTP password and SSO client secret stored in plaintext at rest.
- Monitoring config exists without exporters/dashboards/alert routing; restore drill is manual; offsite backup hardcodes container and credentials.
- CI E2E uses wrong port/secrets/seed; Bandit scans wrong path; release ZIP ungated and can include keys.

### 3.3 P2 — quality and scale

- `package.json` pins core React/TypeScript/Vite packages to `latest`; Docker build uses `npm install` instead of `npm ci`.
- Number sequences lack row locking; concurrent posting can collide.
- Migrations call `create_all()` from current models instead of reproducible snapshots and contain duplicate table creation.
- Test fixtures share SQLite state and hardcode company 1; one period-guard test can pass for the wrong reason.
- Stale docs, broken references, stale `MANIFEST.txt`, placeholder CODEOWNERS, no active branch protection or SBOM/provenance.
- No HA/K8s, rolling upgrades, SIEM integration, external SOC2/ISO audit, signed desktop artifacts, DPA/SLA or legally complete GDPR erasure.

---

## 4. Revamp roadmap

Status legend: **Done** (this revamp), **In progress** (this revamp), **Next**, **Later**.

### Phase 0 — Stabilize and make the pilot safe (this revamp)

| Item | Area | Status | Exit criteria |
|---|---|---|---|
| Conditional hooks, API contracts, auth-aware downloads, session refresh, dynamic company IDs | Frontend | Done | `tsc --noEmit` passes; Playwright smoke signs in and opens PDF |
| Shared `api()` in search/company switcher/provisioning; logout revocation; SSO login button | Frontend | Done | No direct `fetch('/api/...')` remains in UI components except auth helpers |
| Search results open target records; row actions use selected ID; SMS? (no) via row click | Frontend | Done | Search result click sets action target |
| PWA shell, manifest, icon, service worker registration | Frontend | Done | Manifest and SW served; install prompt available in production build |
| MFA, path-ID tenancy, SSO, token lifecycle, provisioning, work order | Backend | Done | 159 tests pass, including tenant/SSO/MFA/provisioning and PeaWork bridge probes |
| GST payload consistency, XML/PDF escaping | Backend | Done | Escaping tests pass; payload uses seller/HSN/POS |
| Installer env/preflight/cert/executable-bit, CI ports/secrets/Bandit/release gates | Deployment | Done (this pass) | `sh -n`, PowerShell parse, `docker compose config -q`, repository check and CI config updated; clean-VM dry run still advised |
| Hidden desktop launcher with health wait, uninstall, Linux stop, docs | Deployment | Done (this pass) | Windows VBS still hides console; launcher docs in README and `deployment/desktop/README.md` |

### Phase 1 — Complete the SME finance core (Done)

1. **Done — Subledger → GL automation:** invoices, payments and posted GRNs create balanced, source-linked journals using posting profiles. Generated entries are idempotent, period-guarded and reversible.
2. **Done — Bank reconciliation workbench:** import statement lines, match by amount/date/reference, optionally post unmatched lines to a clearing account, and review variance/unmatched ageing.
3. **Done — Budgets and cash flow:** account/period budgets with cost-centre labels and reversal-safe variance alerts; direct and indirect cash-flow views.
4. **Done — Multi-currency:** currency/rate masters, captured `exchange_rate` on invoices and payments, and once-per-invoice/date FX gain/loss revaluation.
5. **Done — Fixed assets:** GL linkage, capitalisation, straight-line depreciation and disposal with gain/loss posting; impairment field retained for manual adjustment.
6. **Done — Credit/debit notes and reversals:** draft → posted → reversed lifecycle with audit events, plus journal and invoice GL reversals.
7. **Done — Acceptance:** 147 backend tests passed at finance-core completion (13 finance-core tests); Alembic `20261201_0009` upgrade/downgrade/upgrade smoke passed; `tsc --noEmit` and production build passed. Trial-balance equality, closed-period rejection, base-currency GL posting, reversal cancellation in reports and tenant isolation are covered automatically.

### Phase 2 — Fill the SME module gaps (next 4–8 weeks)

1. **Done — HR/payroll foundation:** departments, designations, employees, attendance, leave, salary structures, payroll runs, payslips, expense claims, PF/ESI/PT-ready fields, approvals and project timesheets, with guided UI. PeaWork-HRMS is now the system of record for ongoing HR/payroll depth.
2. **Done — PeaWork finance bridge:** API pull and JSON dump import of finalized payroll accounting exports and terminal reimbursed expense claims, with explicit org/currency/account mapping, replay control, tenant checks, audit links and JSON dump export. No HR logic is duplicated in PeaOps.
3. **Payroll depth in PeaWork:** statutory registers, PF/ESI/PT/TDS reports, salary revision history and reimbursement workflow remain owned by the HRMS repository.
4. **CRM depth:** lead activities/tasks, lead → party/quote conversion, pipeline stages, probability forecast, owner assignment and email integration.
5. **Projects/timesheets:** time entries, resource allocation, milestones, budget consumption and project profitability; billable time → invoice.
6. **Manufacturing/MRP:** BOM validation, MRP explosion, routings, work-order issue/receipt, scrap/yield, WIP and costing journals.
7. **Service/support:** tickets, SLA timers, knowledge base, customer satisfaction and service billing.
8. **Inventory depth:** lot/serial masters, expiry, cycle counts, barcode scanning and FIFO/LIFO/standard costing options.
9. **Document lifecycle:** edit/cancel/void/reverse endpoints and consistent row actions in the UI for all document types.
10. **Acceptance:** each module has create → approve → post → report → reverse path with tenant isolation tests.

### Phase 3 — India compliance and reporting (next 6–10 weeks, parallel with Phase 2)

1. GST IRN registration/QR, cancellation, GSTR-1/GSTR-3B export and reconciliation.
2. E-way bill generation/cancellation and transport details on deliveries.
3. TDS/TCS withholding, challan references and Form 26AS-style reconciliation exports.
4. Payroll statutory exports and challan preparation.
5. Real report execution engine with date-range/as-of filters, AR/AP ageing reports, scheduled delivery and persisted run results.
6. Acceptance: accountant can export a month's statutory pack and reconcile it to GL without manual spreadsheet stitching.

### Phase 4 — World-release readiness (8–16 weeks)

1. **Security:** encrypted secrets at rest, enforced rate limiting with Redis, immutable audit log with retention, consent/erasure workflow, CSP/security headers, disable public API docs.
2. **Identity:** production OIDC tested against Azure AD/Google/Okta, SCIM or automated user provisioning, MFA enforcement policies.
3. **Reliability:** HA Postgres or managed DB option, read replicas if needed, PITR, automated backup/restore drill in CI, RTO/RPO statement, runbooks.
4. **Observability:** deployed Prometheus/Grafana/Alertmanager, exporters, dashboards, log aggregation, SLOs and alert routing.
5. **Performance:** k6 gates on write paths, concurrency tests for posting and number sequences, published baseline and capacity guide.
6. **Release engineering:** pinned dependencies and lockfiles, signed images/artifacts, SBOM, provenance, gated releases, upgrade/rollback automation.
7. **Commercial/legal:** support SLA, DPA, privacy/retention policy, trademark policy, active CODEOWNERS and branch protection.
8. **Acceptance:** every item in `docs/operations/PRODUCTION_READINESS_CHECKLIST.md` has evidence linked, not just a checkbox.

---

## 5. What changed in this revamp pass

### 5.1 Frontend (implemented)

- `src/api.ts` now centralizes auth headers, silent refresh, safe session events, blob downloads/previews and refresh-token logout.
- `src/ui.tsx` fixes the conditional-hook crash and adds paging, row count, sort reset and clickable rows.
- `src/main.tsx` fixes API contracts, adds protected PDF/CSV/XLSX actions, GST e-invoice action, SSO settings page, SSO sign-in button, dynamic dropdown sources, safe decode, SSO login, service-worker registration, dynamic greeting and admin list views.
- `src/specForm.tsx` supports query-string endpoints, PUT, dynamic option sources and dynamic resolve paths.
- `src/typedForms.tsx` fixes lead/opportunity query contracts and adds GSTIN/address to party creation.
- `src/Search.tsx` uses the shared API client and links results to the relevant page/action.
- `src/components/CompanySwitcher.tsx` and `AddCompanyForm.tsx` use the shared client; session changes propagate globally.
- PWA assets and hidden desktop launcher scripts were added under `frontend/public/` and `deployment/desktop/`.

### 5.2 Backend (implemented)

P0-4 through P0-9 are fixed. Token lifecycle, MFA, SSO, path-ID tenancy and provisioning now have regression tests; GST payloads, XML/PDF escaping, GRN inventory postings, report execution, journal ownership and bulk-import errors are corrected. A reversible HR/payroll migration adds departments, designations, employees, attendance, leave, salary structures, payroll runs, payslips, expense claims, project time entries and company GST fields. The frontend now exposes all of these through guided, permission-aware pages.

### 5.3 Deployment/docs (implemented)

Installers now source a single canonical `.env.production`, generate superadmin credentials, request/copy Let's Encrypt certificates correctly, set restrictive key permissions and run preflight with the same values as Compose. Shell scripts carry executable bits; Windows/Linux installers, hidden launcher, stop entries and uninstall scripts are documented. CI uses the demo port, supplies secrets, seeds data before E2E, scans the correct backend path and gates releases behind tests/security. Offsite backup no longer hardcodes container credentials, restore drills use archived backups, and an opt-in monitoring overlay plus load-test baseline/gates were added. Stale docs, references and `MANIFEST.txt` were refreshed.

---

## 6. Release decision gate

Do not label this build “GA” until all of the following are true:

1. `python -m pytest -q` passes: 159 tests in the current tree, including the revamp, finance-core and PeaWork bridge regression tests.
2. `npx tsc --noEmit` and `npm run build` pass with pinned dependencies.
3. Playwright smoke passes against the seeded demo stack, including protected PDF download.
4. k6 smoke and write-path load tests meet published thresholds.
5. Restore drill restores an archived backup to a clean database and reconciles row counts.
6. Cross-company path-ID and SSO state/PKCE negative tests pass.
7. Production image does not expose `/docs` or `/openapi.json`; no demo credentials are enabled.
8. A versioned release note states exactly which of the Phase 1–4 items are included.

Until then the accurate classification remains: **controlled pilot candidate with a revamped foundation**.

---

## 7. References

- Market themes: finance/GL/AP/AR/bank/budget/multi-currency, inventory valuation/reorder, sales/CRM, procurement, reporting, RBAC/audit; India GST IRN/e-way bill/GSTR/TDS/TCS/PF/ESI/PT.
- Existing internal evidence: `docs/audit/CODE_AUDIT.md`, `docs/audit/USABILITY_AUDIT.md`, `docs/audit/PHASE_A_COMPLETED.md`, `docs/ROADMAP.md`, `docs/ADVANCED_ROADMAP.md`, `docs/operations/PRODUCTION_READINESS_CHECKLIST.md`.
- Prior load baseline: 25 VUs / 30 s / 2,143 requests / 0 failures / p95 ≈ 406 ms / ~67 req/s (read-only smoke; not a write-path certificate).

---

## 8. Addendum 2026-12-10 — audit and re-sequenced future roadmap

Full evidence: `docs/audit/AUDIT_2026-12-10.md`. Headline corrections to §3–§4:
Phase 2 CRM/manufacturing/service/inventory-depth are **scaffolding-shallow**
(create/list only; opportunity stage/probability were discarded; no
issue/receipt, tickets, lot dimensions), Phase 3 is **absent** (no
IRN/GSTR/e-way/TDS code), and Phase 4 infra exists **without CI gates**
(PG migration job, k6, restore drill). Test count is now **170**.

### Phase 2A — Hardening sprint (Done, 2026-12-10)
Cross-tenant `admin:*` bypass closed (middleware + inline checks + task
creation), `allocate_payment` path-ID tenant check, platform-only SMTP/SSO
settings and tenant/company provisioning, PeaWork `credential_env` prefix +
private-URL SSRF block, 11 missing GET list endpoints (incl. approvals queue),
frontend refresh-token persistence / download-branch / record-ID seeding /
CRM query contracts, clean-install bootstrap (`bootstrap_first_admin.py`) +
Linux seed env passthrough, CI e2e transaction seed, production docs
disabled, demo credentials removed from the production quick-start,
`datetime.utcnow` eliminated (840 → 3 warnings). Exit evidence: 170 tests,
tsc/build, migration up/down/up, live API smoke (metrics 200 unauthenticated,
protected 401; production `/docs` 404).

### Phase 2B — Authorization uniformity + CRM completion (in progress)

**Done 2026-12-10 (later pass):** permission catalog + anti-escalation on role
create/assign; session revocation (password change keeps only the current
session, DSR delete + company switch revoke, `user.active` enforced in
session validation); MFA reset re-authentication and MFA-failure lockout;
`hr:view`/`payroll:view` on sensitive HR reads; approver attribution from the
principal; CRM core (stage/probability/pipeline_stage_id persisted via
`20261205_0023` with default-stage backfill and provisioning seeds,
`PATCH /opportunities/{id}`, lead→party conversion). Suite at 185 tests.
Remaining below: legacy-route endpoint-dependency sweep + FK validation,
secrets encryption, Redis rate limiting, audit-actor threading, PeaWork
egress allowlist, atomic GL postings, projects milestones/budget, frontend
DELETE plumbing/settings prefill/exact permissions.

**Done later 2026-12-10 (uniformity sweep):** all 69 remaining principal-less
`routes.py` endpoints gained endpoint-level `require_permission` +
`require_company_access` (AST inventory verified zero remaining, gated by
`test_every_nonpublic_route_has_principal_dependency`); 15 ad-hoc
exact-company checks normalized to `require_company_access` (platform
super admins consistent); FK company validation added for BOM
item/component, maintenance asset, treasury/payment/reconciliation bank
accounts, bank-account GL and notification recipients; PDF helper fails
closed. `execute_report` threads the validated principal to report
endpoints it calls internally. Suite at 187 tests.

**Done later 2026-12-10 (secrets & rate limiting):** SMTP/SSO/MFA secrets
encrypted at rest via `app/security/secretbox.py` (Fernet, key derived from
`PEAOPS_SECRET_KEY`, `enc:v1:` prefix, legacy plaintext readable) with
column widening in `20261205_0024` (verified up/down/up). Rate limiting
expanded to MFA, change-password, switch-company, SSO callback,
bulk-import, DSR delete, send-email, PeaWork operate and export rules,
keyed per (rule, IP, account), proxy-header-aware only when
`PEAOPS_TRUST_PROXY_HEADERS` is set, bounded/pruned buckets, and correct
429 responses. Redis-backed limiting stays Phase 4 (needs a compose
service; rule set in `core/rate_limit.py` is the preserved contract).
Suite at 191 tests.

**Done later 2026-12-10 (audit-actor threading):** `audit_events.company_id`
added (`20261205_0025`, verified up/down/up twice — includes the SQLite
batch-FK re-add fix following the `_0022` precedent); actor + company
threaded through all 31 routes `audit()` sites, finance `_audit()` and
`_post_journal`/`_post_source_journal` auto-postings (10 sites), PeaWork
bundle postings, and HR `_delete`/payroll-generation/leave+claim approvals
via `_audit_hr`. AST scan confirms zero audit/posting calls without an
actor. HR creates/patches are still unaudited. Suite at 193 tests.

**Done later 2026-12-10 (atomic GL posting):** `post_invoice_gl`/
`post_payment_gl` helpers extracted in `finance_routes.py` (identical
mappings to subledger sync, which now delegates to them); invoice post and
payment create post GL in the same transaction (409 + rollback when the
profile/accounts are missing); integrated sales/supplier invoicing fails
409 on incomplete profiles instead of completing with `journal_id=None`
(same idempotency key retryable); latent integrated-journal flush-order
bug fixed; legacy record-only depreciate route removed. Suite at 197 tests.

**Done later 2026-12-10 (egress + HR auditing):** PeaWork fetches resolve
and classify the target host (non-public refused unless allowlisted via
`PEAOPS_PEAWORK_ALLOWED_HOSTS`), redirects disabled; HR create/update
mutations and payroll-run deletion now audited. Suite at 199 tests.

**Done later 2026-12-10 (projects depth):** project milestones
(`20261205_0026` + CRUD endpoints, audited), budget consumption fields in
profitability (`budget`, `cost_pct_of_budget`, `revenue_pct_of_budget`,
`budget_exceeded`), and billable-time → invoice-draft endpoint with
entry→invoice linkage (`invoice_id`, recorded → invoiced). Suite at 202 tests.

**Done later 2026-12-10 (frontend completion):** DELETE actions with
confirmation, HR edit/delete actions for all flat HR resources plus
payroll-run/payslip deletes (backend PATCH/DELETE surface from the
uniformity pass), settings-form prefill from GET records, backend-mirroring
permission checks, 422 detail formatting, dashboard company-switch reload.
Nested time-entry delete remains API-only (path needs project id; edit works
via a project-id spec field). Verified by tsc, production build, and
Playwright test listing (8 tests parse; live run still needs the seeded stack).

**Done later 2026-12-10 (Phase 2C lifecycle, first slice):** cancel
transitions with state guards + audit events for sales quotes/orders,
purchase requests, RFQs, purchase orders, stock transfers and work orders
(pre-commitment states only; delivered/received/posted/completed reject
with 409), frontend Cancel actions. GRN/delivery voiding with inventory +
GL reversal is the next 2C slice, followed by manufacturing
issue/receipt costing. Suite at 206 tests.

**Done later 2026-12-10 (Phase 2C reversal + manufacturing):** goods-receipt
voiding (PO quantity restore, inventory value reversal, blocked on
consumed stock or posted GL journal) and sales-delivery voiding (stock
return at original cost, order reopen, blocked when invoiced); work-order
component issue into WIP (`work_orders.wip_cost`, `20261205_0027`) and
finished-goods receipt at average WIP cost with variance tracking and
completion. Manufacturing GL profiles (WIP/COGS journals) remain
follow-up work. Suite at 210 tests.

**Done later 2026-12-10 (manufacturing GL):** issue posts Dr clearing /
Cr inventory and receipt posts Dr finished inventory / Cr clearing via
`_post_source_journal` (sources `work_order_issue` per-call keyed on first
movement, `work_order_receipt` per order), variance to procurement
expense; both atomic with inventory movements (409 rollback verified).
Suite at 212 tests.

**Done later 2026-12-12 (service desk):** service/support tickets with
priority-driven SLA deadlines and live SLA state, comments (first public
comment records response time), state-machine transitions, tenant/FK
validation and filters (`20261212_0028`); frontend Service desk module;
the authorization meta-test now covers every route module. Knowledge base
and CSAT remain open. Suite at 218 tests.

**Done later 2026-12-12 (inventory depth):** lot register with expiry and
FIFO layer consumption (`20261212_0029`), policy costing method
(`fifo` vs `weighted_average`, serial always FIFO), cycle counts posting
audited variance adjustments. Suite at 223 tests.

**Done later 2026-12-12 (report scheduler):** dependency-free cron engine,
opt-in in-process worker (`PEAOPS_REPORT_SCHEDULER_ENABLED`, on in prod
compose), persisted run results (`20261212_0030`), schedule validation +
`next_run_at`, failed runs recorded without retry storms. Email delivery
of scheduled results and GST IRN/GSTR/e-way/TDS remain Phase 3 follow-ups.
Suite at 229 tests.

**Done later 2026-12-12 (GST IRN + GSTR):** persisted e-invoice records
(`20261212_0031`) behind a NIC-compatible gateway client seam
(`PEAOPS_GST_API_BASE_URL`, fail-closed when unconfigured, failures
persisted), idempotent registration, IRN cancellation, and GSTR-1
(B2B/B2CL/HSN) + GSTR-3B outward exports. Live NIC verification still
needs sandbox credentials. Suite at 233 tests.

**Done later 2026-12-12 (e-way + TDS/TCS):** e-way bill records behind the
same NIC seam (idempotent generation, cancel with reason codes,
fail-closed when unconfigured); company-configurable TDS/TCS rate table,
threshold-aware withholding computed atomically at payment creation and
split in the GL via a profile tax-withheld account, challan references,
and a 26AS-style summary (`20261212_0032`). Suite at 238 tests.

**Done later 2026-12-12 (report email + statutory exports):** scheduled
runs email persisted results (`delivery_status` sent/skipped/failed,
`20261212_0033`); payroll statutory summary + per-employee register
(PF/ESI/PT/TDS, UAN/PAN) for challan preparation. Suite at 242 tests.

**Done later 2026-12-12 (container hardening + cleanup):** all images
digest-pinned (Dependabot docker), `no-new-privileges` everywhere,
API `cap_drop: [ALL]` + read-only rootfs, web/proxy read-only with tmpfs,
per-service resource limits; orphan insecure compose and tracked debug
scripts deleted (repository check now rejects `_*.py` debug files),
MANIFEST regenerated. Runtime proof is the next CI e2e run.

**Done later 2026-12-12 (Phase 4 release evidence):** PostgreSQL migration
CI job (upgrade/downgrade/upgrade + `alembic check`, no `create_all`),
k6 write-path gate and backup/restore-drill CI jobs, hashed lockfiles
(verified fresh-venv installs), SHA-pinned actions maintained by
Dependabot, release build-provenance attestation. First green Actions run
of the new jobs is the remaining evidence step.
1. Sweep legacy `routes.py`: per-endpoint `require_permission` +
   `require_company_access`/`entity_for_company` on every route; validate
   every foreign ID against the company (BOM, maintenance, treasury,
   opportunity, bank GL, payment bank account, notifications).
2. Permission catalog: reject unknown permissions; nobody grants
   `super_admin:*`/`admin:*`/platform permissions unless platform; no
   granting permissions the creator doesn’t hold; align SoD pairs and the
   three manual tenant-check styles into `tenant.py` helpers; add `hr:view`/
   `payroll:view` (mask PAN/UAN) and take `decided_by`/`approved_by` from the
   principal, never the client.
3. Session/MFA hardening: revoke sessions on password change + deactivation;
   check `user.active` in session validation; revoke prior session on
   switch-company; refresh-reuse detection; MFA setup as authenticated POST
   with password re-auth, reset requires password (+TOTP/refresh), failures
   count to lockout, constant-time compare + replay cache.
4. Secrets & audit: encrypt SMTP/SSO/MFA secrets (envelope/env-held key,
   following the PeaWork env-reference pattern); Redis-backed rate limiting
   on auth/MFA/email/export/integration triggers honouring trusted proxies;
   thread the actor into every `AuditEvent` and audit HR mutations/deletes;
   PeaWork egress allowlist (configurable host/IP policy) for DNS-rebinding.
5. Record-only postings: journal atomically on invoice/payment post (or
   rename + force sync); integrated endpoints fail 409 when profile/match is
   incomplete instead of completing with `journal_id=None`; delete the
   legacy non-GL depreciate route; landed-cost allocation to inventory/GL.
6. CRM completion: persist `Opportunity.stage`/`probability` (migration),
   seed default pipeline stages on provisioning, lead→party/quote
   conversion, activities timeline, forecast view; projects: milestones,
   budget consumption vs profitability, billable time → invoice draft.
7. Frontend P1s: DELETE plumbing + HR edit pages; settings forms prefilled
   from GET (never demo defaults); exact per-action permissions; format 422
   arrays legibly; dashboard/search keyed by company; remove `?? 1` fallbacks
   and stale fixed form dates.
**Acceptance:** every route has endpoint-level permission + tenant check
(with a routing-inventory test); cross-tenant probes (query/body/path-ID/
foreign-ID) all 403; CRM create→stage→convert→quote→invoice path tested.

### Phase 2C — Lifecycle and depth modules
Document cancel/void/edit for operational documents; manufacturing
issue/receipt/scrap/yield/WIP + costing journals; service tickets with SLA
timers (or explicitly descope); inventory lot/serial dimensions on balances,
expiry, cycle counts; each module ships create→approve→post→report→reverse
tenant tests before it is called done.

### Phase 3 — India compliance and reporting engine (parallel, before GA claims)
GST IRN registration/QR + cancellation with persisted AckNo; GSTR-1/GSTR-3B
exports reconciled to GL; e-way bill generation/cancellation; TDS/TCS on
AP/payments with challan + 26AS-style reconciliation; payroll statutory
exports/challans (PeaWork-owned where the bridge is used); real report
scheduler worker (persisted `ReportRun` results, `as_of` honoured by every
report type, scheduled delivery). **Acceptance:** accountant exports a
month’s statutory pack and reconciles it to GL without spreadsheet stitching.

### Phase 4 — Release evidence (unchanged items, now with owners/gates)
Real PostgreSQL migration CI job (upgrade→downgrade→upgrade) and a frozen
baseline snapshot (kill `create_all` subversion; renumber/document the
0011→0022 jump); k6 **write-path** gate and restore-drill job in CI;
pinned actions by SHA + hashed Python lockfile + signed artifacts/provenance
(Sigstore) + SBOM; delete orphan `docker-compose.yml` and tracked debug
scripts; container hardening (digests, `cap_drop`, read-only, limits);
Alertmanager real receiver + labeled metrics; HA/PITR option with published
RTO/RPO; OIDC evidence against a real IdP + SCIM decision; true GDPR
erasure workflow; `CODEOWNERS` + branch protection; refresh
`FEATURE_CATALOG`, production checklist and test counts from code (single
source: route/test inventory generated in CI).

**Sequencing rule:** no new module is “Done” without its
create→approve→post→report→reverse tenant-scoped acceptance path; no GA
label until Phase 3 acceptance and the §6 evidence gates (Playwright, k6
write-path, restore drill, PG migrations) are linked, not asserted.
