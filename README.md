
# PeaOps — market-aligned SME ERP (unreleased revamp)

PeaOps is an Apache-2.0, GitHub-ready, on-prem/server-first ERP foundation for small and medium businesses. This branch adds the market-gap revamp on top of v0.8.2.

## Latest revamp highlights

- Market-gap audit and phased roadmap: `docs/audit/MARKET_GAP_AND_REVAMP_ROADMAP.md`.
- HR/payroll foundation: employees, attendance, leave, PF/ESI/PT payroll, payslips, expense claims and project timesheets.
- Path-ID tenant isolation, MFA/token/SSO hardening, safe GST XML/PDF, real report execution and GRN inventory postings.
- Responsive UI fixes, protected downloads, PWA shell, role-aware navigation and guided HR forms.
- Clean-VM installers, opt-in monitoring, load-test gates, backup/restore drills and a hidden-console desktop launcher.
- Phase 1 finance core: subledger-to-GL sync, bank reconciliation workbench, budgets/variance, cash flow, multi-currency and FX revaluation, fixed-asset GL lifecycle, credit/debit notes and reversible journals.
- PeaWork-HRMS bridge: API pull and offline JSON dump import of finalized payroll accounting exports into replay-safe, source-linked GL journals; HR remains the system of record.
- PeaWork expense-claim bridge: terminal reimbursed claims post category-mapped expense and clearing journals with the same replay, tenant and period controls.
- 2026-12-10 hardening sprint (Phase 2A): cross-tenant `admin:*` bypass closed, platform-only SMTP/SSO/provisioning, PeaWork SSRF/env hardening, missing list endpoints (incl. approvals queue), clean-install first-company bootstrap, production API docs disabled. See `docs/audit/AUDIT_2026-12-10.md`.
- Phase 2B (in progress): permission catalog with anti-escalation (no minting `super_admin:*`/`admin:*` or unheld permissions), session revocation on password change/DSR/switch, MFA reset re-authentication + lockout counting, `hr:view`/`payroll:view` for sensitive HR reads, principal-derived approver attribution, CRM stage persistence/conversion, the legacy-route authorization sweep (every non-public endpoint now has an endpoint-level permission + tenant check, guarded by an AST coverage test), encrypted secrets at rest, expanded per-account/IP rate limiting, audit-actor threading (every audit event now records the acting user and company), atomic GL posting on invoice post/payment create (integrated invoicing fails 409 instead of completing without a journal), PeaWork egress allowlisting, full HR mutation auditing, projects depth (milestones, budget consumption in profitability, billable-time → invoice drafts), frontend completion (HR edit/delete actions, settings prefill, exact permission gating, legible 422 errors), and Phase 2C document lifecycle cancels for quotes/orders/requests/RFQs/POs/transfers/work-orders, plus GRN/delivery voiding and manufacturing component issue / finished-goods receipt with GL postings, and a service/support desk (tickets, SLA tracking, comments), plus inventory depth (lot register with expiry, FIFO costing, cycle counts), and a report scheduler worker (cron-scheduled runs with persisted results), plus GST e-invoice IRN registration and GSTR-1/GSTR-3B exports, e-way bills, TDS/TCS withholding with challan tracking, scheduled-report email delivery, payroll statutory exports, and container hardening (digest-pinned images, read-only filesystems, resource limits) with repository cleanup of orphan/debug files.
- 260 automated backend tests (261 with a Redis URL) plus frontend type-check, production build and live Playwright coverage.

## v0.8.2 highlights

- Central deny-by-default API permission policy.
- Exact maker-checker approval binding for journal post, credit override, manual inventory adjustment and role assignment.
- Refresh sessions with hashed tokens, expiry and logout revocation.
- Selected role conflict/segregation validation and optimistic approval version checks.

## Cumulative package

Finance, Sales, Procurement, Inventory, Integration, Insight, production server deployment, migrations, backup/restore, authentication/RBAC, GitHub governance, 15+ role guides, user stories and traceability remain included.

> **Classification:** controlled-pilot candidate, not Core GA. Live container/Playwright/k6/restore-drill evidence, legacy-route authorization uniformity, and India-compliance depth (GST IRN/GSTR/e-way/TDS) remain the blockers — see `docs/audit/AUDIT_2026-12-10.md` §3–§4.

Start with `docs/USER_GUIDE.md`, `docs/operations/PRODUCTION_READINESS_CHECKLIST.md`, `docs/operations/PILOT_OPERATIONS_GUIDE.md`, and `docs/RELEASE_NOTES_v0.8.2.md`.

Licensed under Apache License 2.0.

## Quick start — install on a VM

```bash
# Linux (Ubuntu 22.04/24.04)
sudo SITE_DOMAIN=erp.example.com deployment/server/install.sh

# Windows Server / Windows 10-11 (elevated PowerShell)
powershell -ExecutionPolicy Bypass -File deployment\server\install.ps1 -SiteDomain erp.example.com
```

Both installers write `deployment/server/.env.production` (legacy `.env` files are migrated) and generate a strong superadmin password, printed once and stored there. A clean install bootstraps the first company plus that superadmin (password change forced on first login) — no demo data is created. Only for local evaluation, add `SEED_DEMO=true` / `-SeedDemo` to also seed the demo holding company; demo credentials (`admin` / `Admin@123456`, company `1`) must never be enabled on a public server and must be changed immediately if used.
Verify with `curl -k https://localhost/api/v1/health/ready`. Upgrade safely with `deployment/server/scripts/upgrade.sh`.

## Hidden desktop launcher (Windows & Linux)

```powershell
powershell -ExecutionPolicy Bypass -File deployment\desktop\install-desktop-launcher.ps1
```

```bash
bash deployment/desktop/install-desktop-launcher.sh
```

Creates desktop/Start Menu shortcuts that start and stop Docker with no visible
console and open the browser only after the health check passes. Windows
production defaults to `http://127.0.0.1:8080/` (install.ps1), the Linux demo
proxy to `http://127.0.0.1:8090/`, and Linux production HTTPS to
`https://127.0.0.1/`. Uninstall with `uninstall-desktop-launcher.ps1` / `.sh`.
Details: `deployment/desktop/README.md`.

## Local UI development

Run the backend on `:8000` (`./start-local.sh` starts it with Vite), then start the dev server:

```bash
cd frontend && npm run dev
```

UI: http://localhost:5173 · `/api` and `/metrics` are proxied to `http://127.0.0.1:8000` by default. If you use the Docker demo proxy instead, start it and point Vite at it:

```bash
docker compose -f deployment/server/docker-compose.production.yml -f deployment/server/docker-compose.local.yml up -d demo
cd frontend && VITE_API_PROXY=http://127.0.0.1:8090 npm run dev
```

For the production proxy on `:8080`, use `VITE_API_PROXY=http://127.0.0.1:8080`. A `502 Bad Gateway` on sign-in means the proxy target is not running; restart the dev server after changing this value.

**Invoices:** download a PDF or send by email from the Invoices page → Action tab. If SMTP isn't configured, the app returns a `mailto:` link instead of failing silently.

## Documentation

- Getting started in the web UI: `docs/USER_GUIDE.md` ("Getting started (v0.8.2 web UI)")
- Task-oriented help: `docs/help/HELP_TOPICS.md`
- Hosting for clients (Linux & Windows VMs, tenancy, TLS, backups, client onboarding): `docs/operations/HOSTING_AND_CLIENT_ONBOARDING.md`
- Production stack: `docs/operations/SERVER_DEPLOYMENT_GUIDE.md`
- Backups/restore: `docs/operations/BACKUP_AND_RESTORE.md` · Monitoring: `docs/operations/MONITORING_AND_MAINTENANCE.md` · Load smoke: `docs/operations/LOAD_TESTING.md`
- Roadmap: `docs/ROADMAP.md` · Feature catalog: `docs/FEATURE_CATALOG.md` · Advanced roadmap: `docs/ADVANCED_ROADMAP.md`
- Finance reference and controller workflows: `docs/FINANCE.md` · `docs/guides/FINANCE_USER_GUIDE.md` · `docs/help/API_WORKFLOW_EXAMPLES.md`
