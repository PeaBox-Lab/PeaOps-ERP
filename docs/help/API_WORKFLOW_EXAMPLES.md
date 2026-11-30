
# API Workflow Examples

Use `/docs` for exact request schemas.

## Quote to cash

1. Create customer and items.
2. Configure `sales_quote`, `sales_order`, `sales_delivery`, `ar_invoice` sequences.
3. Create/send quotation; convert to order; confirm order.
4. Deliver order with one stable idempotency key.
5. Create integrated invoice with another stable key.
6. Fetch integration trace and reports.

## Procure to pay

1. Create supplier, items and warehouse.
2. Create request; issue RFQ; record and compare quotes.
3. Convert quote; confirm PO; receive goods.
4. Submit integrated supplier invoice with match tolerances.
5. Inspect match result, event and journal link.

## Subledger to GL and period close

1. Confirm the posting date falls inside an `open` fiscal period.
2. `POST /api/v1/finance/subledger/sync` with `{ "company_id": 1 }`. Re-run safely; each invoice, payment and GRN posts at most once.
3. `GET /api/v1/trial-balance?company_id=1` and reconcile with AR/AP ageing.
4. `POST /api/v1/finance/journals/{entry_id}/reverse` with `{ "reversal_date": "2026-11-30" }` where allowed.
5. Close the period; further generated or reversed postings are rejected with HTTP 409.

## Bank reconciliation

1. `POST /api/v1/bank-reconciliations` to open a statement with opening/closing balances.
2. `POST /api/v1/finance/bank-statement-lines` for each imported line.
3. `POST /api/v1/finance/bank-reconciliations/{id}/auto-match` with `{ "tolerance_days": 3, "auto_post_unmatched": true }`.
4. `GET /api/v1/finance/bank-reconciliations/{id}/summary` for variance and unmatched ageing.

## Multi-currency close

1. `POST /api/v1/finance/currencies` and `/api/v1/finance/exchange-rates`.
2. Create invoices/payments with `currency` and `exchange_rate`.
3. Sync the subledger, then `POST /api/v1/finance/fx-revalue` with `{ "company_id": 1, "as_of": "2026-11-30" }`.
4. Re-running revaluation for the same invoice and date skips already-posted adjustments.

## Fixed assets and notes

1. `PATCH /api/v1/finance/fixed-assets/{id}` to link GL accounts.
2. `POST .../capitalize`, `.../depreciate` and `.../dispose` in lifecycle order.
3. `POST /api/v1/finance/credit-debit-notes`, then `.../{id}/post` and `.../{id}/reverse` as needed.

## PeaWork payroll bridge

1. Put a dedicated PeaWork service user's bearer token in `PEAWORK_SESSION_TOKEN` on the PeaOps API host.
2. `POST /api/v1/integrations/peawork/connections` with `company_id`, `base_url`, `organization_id`, `credential_env` and the five GL account IDs.
3. `POST /api/v1/integrations/peawork/connections/test` to verify API access.
4. `POST /api/v1/integrations/peawork/payroll-runs/pull` with `{ "company_id": 1, "run_id": "<finalized-run-uuid>" }`, or `POST .../payroll-runs/import` with `{ "company_id": 1, "run": {...}, "export": {...} }` for an offline dump.
5. `GET /api/v1/integrations/peawork/payroll-runs?company_id=1` to inspect the bridge, then `GET .../payroll-runs/{run_id}/export?company_id=1` to download the validated JSON payload.
6. Repeat the pull/import safely: the same finalized revision replays the original journal instead of posting twice.

## PeaWork reimbursed expense claims

1. In PeaWork, submit and approve the claim through `/api/v2/expense_claims/{id}/transition` and `/api/v2/approvals/{task_id}/decide`, then transition it to `reimbursed`. PeaOps does not perform HR approvals.
2. `POST /api/v1/integrations/peawork/expense-claims/pull` with `{ "company_id": 1, "claim_id": 42 }`, or `POST .../expense-claims/import` with `{ "company_id": 1, "claim": {...} }` for an offline dump.
3. `GET /api/v1/integrations/peawork/expense-claims?company_id=1` to inspect bridges, then `GET .../expense-claims/{claim_id}/export?company_id=1` to download the validated payload.
4. Re-running the same reimbursed claim replays the original journal. Only the terminal `reimbursed` status is accepted; `approved` claims are not posted.
