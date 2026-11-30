
# Finance Module — Phase 1 SME finance core

## Document lifecycle

AR and AP invoices begin in `draft`. Posting recalculates subtotal, tax and total from lines, validates due dates and moves the invoice to `open`. Allocations move it to `partially_paid` or `paid`. Payments cannot be allocated beyond either the payment's unallocated amount or the invoice's outstanding amount.

Company sequences are document-type specific. Invoice creation can issue a configured number automatically or accept an explicit number.

## Party controls

- AR invoices and receipts require a customer; AP invoices and supplier payments require a supplier.
- Allocations must match company, party and document direction.
- GSTIN is a 15-character optional party field used in GST invoice payloads.

## Ageing

Open balances are bucketed as Current, 1–30, 31–60, 61–90 and 90+ days using invoice due date and an explicit report date.

## Subledger → general ledger

`POST /api/v1/finance/subledger/sync` posts unposted AR/AP invoices, payments and posted goods receipts using the company's sales/procurement posting profiles. Every generated journal:

- is balanced and stamped with `source_type` / `source_id`;
- is linked once through `DocumentLink`, so repeated syncs do not double-post;
- passes the same fiscal-period guard as manual journals;
- is visible in trial balance, including entries later marked `reversed`.

Use `/api/v1/trial-balance` to confirm that subledger and GL balances agree. Reversals create a balancing posted journal and retain the original audit trail.

## Bank reconciliation workbench

- Import statement lines with `POST /api/v1/finance/bank-statement-lines`.
- Match by amount, date tolerance and reference with `POST /api/v1/finance/bank-reconciliations/{id}/auto-match`.
- Optionally post unmatched lines to the configured clearing account.
- Review variance and unmatched ageing buckets with `GET /api/v1/finance/bank-reconciliations/{id}/summary`.

The bank account must have a `gl_account_id` before auto-matching.

## Budgets and cash flow

Budgets are per company, account and period; `cost_center` is stored as a grouping label until journal-level cost-centre dimensions are introduced. `GET /api/v1/finance/budgets/variance` nets posted journal movement (originals and reversals cancel) and raises an alert at the configured utilisation threshold.

`GET /api/v1/finance/cash-flow` reports direct cash movement by operating/investing/financing category plus an indirect operating-profit and working-capital view.

## Multi-currency

- Maintain company currencies with `/api/v1/finance/currencies`.
- Maintain dated rates with `/api/v1/finance/exchange-rates`.
- Invoices and payments capture `exchange_rate`; `base_amount` is exposed by the API.
- `POST /api/v1/finance/fx-revalue` posts once-per-invoice, once-per-date FX gain/loss adjustments using the latest effective rate at or before the revaluation date.

## Fixed assets with GL linkage

Assets can be linked to fixed-asset, accumulated-depreciation and depreciation-expense accounts via `PATCH /api/v1/finance/fixed-assets/{id}`. Supported lifecycle actions:

- `capitalize` — debit fixed asset, credit payable;
- `depreciate` — straight-line over useful life, capped at remaining depreciable amount, idempotent per asset/date/period;
- `dispose` — remove carrying cost (net of impairment) and accumulated depreciation, recognise proceeds and gain/loss.

## Credit/debit notes and reversals

Draft notes can be created against an optional source invoice, posted using posting-profile accounts, and reversed. `POST /api/v1/finance/journals/{id}/reverse` and `POST /api/v1/finance/invoices/{id}/reverse` provide the same controlled lifecycle for journals and invoice GL postings. Reversing an already reversed entry is rejected.

## PeaWork payroll bridge

Finalized payroll and terminal reimbursed expense claims can be brought into the GL from PeaWork-HRMS without duplicating HR data in PeaOps. Configure `Integrations → PeaWork connection`, then pull a run/claim or import an offline JSON dump. The bridge validates finality, currency, account ownership, period status and replay keys before posting one source-keyed journal per source document. Payroll exports must be balanced; claims derive a category-mapped expense/clearing journal only after HRMS marks them `reimbursed`. See `docs/INTEGRATION.md` for the full contract and replay policy.

## Permissions and tenancy

All finance write endpoints require `finance:post` at both the route-policy and dependency layer. Read endpoints require `data:view`. Every path-ID lookup and request body company is tenant-checked; cross-company access is reserved for `super_admin:*`.

## Acceptance evidence

`backend/tests/test_finance_core.py` covers idempotent subledger posting, trial-balance equality, reversal and closed-period rejection, bank matching and clearing posts, budget variance, cash flow, FX revaluation, fixed-asset capitalisation/depreciation/disposal, credit-note reversal and tenant isolation. Migration `20261201_0009` upgrades, downgrades and re-upgrades cleanly on SQLite; PostgreSQL uses the same DDL through Alembic.
