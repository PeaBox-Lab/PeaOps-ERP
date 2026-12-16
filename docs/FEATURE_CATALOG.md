# PeaOps ERP — Feature Catalog (Foundation + Essential)

Compiled by comparing the top 10 non-HRIS ERP platforms (SAP S/4HANA, Oracle ERP Cloud, Microsoft Dynamics 365 F&O, NetSuite, Odoo, Epicor Kinetic, Infor CloudSuite, IFS Cloud, Acumatica, Sage X3). Organized as Foundation (must-have to run) and Essential (needed for SMB/mid-market competitiveness).

## Legend
- ✅ Already in PeaOps
- 🟡 Partial
- ❌ Missing

> **Refreshed 2026-12-16** against the running app and test suite. The
> prioritized plan lives in `ROADMAP.md` / `ADVANCED_ROADMAP.md`; this file
> tracks market coverage only.

## 1. Foundation (core platform)
- Multi-company / multi-branch / multi-currency ✅
- Users, roles, permissions (RBAC) ✅
- Authentication (JWT, refresh, lockout) ✅ (MFA/TOTP incl. reset ✅)
- Audit trail / security events ✅
- Number sequences / document numbering ✅
- Fiscal periods ✅
- Posting profiles / GL mapping ✅ (UI + API)
- Health checks / readiness ✅
- Backups & restore scripts ✅ (restore/PITR drills in CI)
- Migrations (Alembic) ✅ (frozen baseline + PG chain in CI)
- Notifications framework 🟡 (records + SMTP email delivery)
- Document attachments / file storage 🟡 (register only, path-based; no upload)
- Search / global lookup ✅ (global search + page search)
- Workflow / approval engine 🟡 (maker-checker only)
- Localization / i18n / multi-language ❌ (English only)
- Tax engine (GST/VAT) ✅ (India GST: GSTR-1/3B, ITC, IRN, e-way, TDS/TCS)
- Reporting engine / saved reports ✅ (saved reports, scheduler, exports)

## 2. Finance & Accounting (essential)
- Chart of accounts, journals, GL ✅
- AR invoices, payments, allocations ✅
- AP invoices, payments ✅
- Bank accounts, reconciliation ✅
- Fixed assets & depreciation ✅
- Budgeting & forecasting ✅ (budgets + variance)
- Cash flow / treasury ✅ (cash-flow view, treasury accounts)
- Multi-currency revaluation ✅ (rates + FX revaluation)
- Tax returns / e-invoicing ✅ (GSTR exports, IRN/e-way via NIC seam)
- Consolidation / intercompany 🟡 (read-only consolidation)
- Cost accounting / cost centers 🟡 (cost-centre dimension on lines, no master)

## 3. Sales & CRM (essential)
- Customers/parties ✅
- Quotes, orders, deliveries ✅
- Invoicing from orders ✅ (simple + integrated GL posting)
- Price lists ✅
- Discounts & promotions 🟡 (line discounts)
- Credit management / limits ✅ (basic)
- Sales returns / RMA 🟡 (credit/debit notes; no RMA workflow)
- CRM: leads, opportunities, pipeline ✅
- Customer portal ❌

## 4. Procurement (essential)
- Purchase requests, RFQ, supplier quotes, PO, GR ✅
- Supplier management ✅ (as parties)
- Three-way match ✅
- Supplier returns / debit notes 🟡 (debit notes)
- Contract management ❌
- Landed costs ✅

## 5. Inventory & Warehouse (essential)
- Items, warehouses, balances, movements ✅
- Stock transfers ✅
- Reorder points / policies ✅
- Lot/serial tracking ✅ (lot register with expiry, serial numbers)
- Cycle counting ✅
- Bin locations / WMS ❌
- Barcode/RFID support ❌
- Inventory valuation methods (FIFO/LIFO/avg) ✅ (FIFO + average cost)

## 6. Manufacturing / MRP (expansion)
- BOM, routings, work orders 🟡 (BOMs + work orders with GL issue/receipt; no routings)
- MRP planning ❌
- Capacity planning ❌
- Quality control ❌

## 7. Projects & Service (expansion)
- Projects, tasks, timesheets ✅ (milestones, profitability, billable time)
- Service orders, contracts 🟡 (service desk with SLA, KB, CSAT; no contracts)
- Field service ❌

## 8. Assets & Maintenance (expansion)
- Asset register, depreciation ✅ (fixed assets + maintenance assets)
- Preventive maintenance 🟡 (maintenance work orders)

## 9. Integration & Platform (essential)
- REST API ✅
- Webhooks / integration events ✅
- Idempotency ✅
- E-invoicing / tax authority integration 🟡 (NIC GST client seam; sandbox credentials pending)
- Payment gateway integration ❌
- Email/SMS gateway 🟡 (SMTP email; no SMS)
- EDI ❌
- SSO/MFA ✅ (OIDC SSO + TOTP MFA)

## 10. Analytics & Reporting (essential)
- Saved reports ✅
- Dashboards / KPIs ✅ (dashboard, alerts strip, charts)
- Export (CSV/PDF/Excel) ✅ (invoice CSV/XLSX, trial-balance CSV, document PDFs)
- Scheduled reports ✅ (cron scheduler with email delivery)
- Data quality findings ✅

## Roadmap
This catalog tracks market coverage only. For the current prioritized plan
see `ROADMAP.md` and `ADVANCED_ROADMAP.md`, and for the delivery log
`audit/MARKET_GAP_AND_REVAMP_ROADMAP.md` §8. The remaining gaps above are
the honest backlog (customer portal, WMS/barcode, MRP/quality, payment
gateways, EDI, i18n, file upload).