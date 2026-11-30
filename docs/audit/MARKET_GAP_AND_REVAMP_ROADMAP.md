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
