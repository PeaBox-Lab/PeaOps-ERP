
# Integration Module - v0.6

## Design principles

Integrated operations are explicit API commands, not hidden model hooks. Every operation requires an idempotency key. The first successful execution stores its result; a replay returns that result rather than writing duplicate inventory, invoice or journal records.

## Quote to cash

`Sales Order → Sales Delivery → Inventory Issue → AR Invoice → Sales Journal`

Delivery validates cumulative quantity against each order line, checks warehouse stock, writes inventory issues and records cost. Invoice creation requires a posted delivery. With a complete Sales posting profile, PeaOps creates balanced AR/revenue and COGS/inventory journal lines.

## Procure to pay

`Purchase Order → Goods Receipt → Supplier Invoice → Three-Way Match → AP Journal`

A supplier invoice requires a partially or fully received order. Each line compares invoice quantity to received quantity and invoice price to PO price. Configurable tolerances determine `matched` or `exception`. Only matched invoices are eligible for automatic procurement journals.

## PeaWork HRMS finance bridge

PeaWork-HRMS remains the system of record for employees, attendance, leave, payroll calculation, statutory rules, payslips, expense claims and approvals. PeaOps never recalculates payroll. It consumes only a finalized accounting export and turns it into one source-keyed, reversible GL journal.

### Flow

`PeaWork finalized run → accounting export → account-label mapping → PeaOps journal → DocumentLink + IntegrationEvent`

Two paths feed the same validator and posting service:

- `POST /api/v1/integrations/peawork/payroll-runs/pull` calls PeaWork `GET /api/v1/payroll-runs` and `GET /api/v1/payroll-runs/{run_id}/accounting-export` using a bearer token from the configured environment variable.
- `POST /api/v1/integrations/peawork/payroll-runs/import` accepts an offline JSON bundle with `run` and `export` objects. Use it for scheduled dumps or installations where PeaOps cannot reach PeaWork directly.

`GET /api/v1/integrations/peawork/payroll-runs/{run_id}/export` returns the validated stored bundle for audit or transfer to another PeaOps company.

### Configuration

1. Create a dedicated PeaWork service user with the `payroll` or `admin` role and sign in once. Copy its session token into a secret environment variable on the PeaOps API host, for example `PEAWORK_SESSION_TOKEN`. The token is never stored in the PeaOps database. For security the configured credential variable name **must** start with `PEAWORK_` (other server secrets such as the JWT signing key cannot be referenced), and the base URL must not embed credentials or point at a private/loopback/link-local literal IP — use the HRMS DNS name over HTTPS where possible. At fetch time PeaOps also resolves the host and refuses non-public results (SSRF/DNS-rebinding defence; redirects are never followed). For an on-prem HRMS reachable only by internal name/IP, allowlist the host with `PEAOPS_PEAWORK_ALLOWED_HOSTS` (comma-separated exact hosts or `*.suffix` entries); allowlisted hosts are trusted as configured. Residual: resolution is checked immediately before connecting, so a hostile DNS server racing TTL=0 answers could still theoretically rebind between check and connect.
2. `POST /api/v1/integrations/peawork/connections` maps one PeaOps `company_id` to one PeaWork `organization_id`, the base URL, the token environment-variable name and five GL accounts:
   - salary expense;
   - statutory payable (default for labels ending in `Payable`);
   - employer statutory expense;
   - employer statutory payable;
   - salary / reimbursement clearing;
   - default expense-claim expense account;
   - reimbursement payable fallback account.
3. Add exact label overrides in `account_mappings` for any non-standard PeaWork payroll component labels, and category overrides in `expense_category_mappings` for expense claims.
4. `POST /api/v1/integrations/peawork/connections/test` verifies bearer access and payroll-run visibility.

### Posting controls

- Only runs with status `finalized` or `paid`, a `finalized_at` timestamp and a currency matching the PeaOps company are accepted.
- The export must be balanced before Decimal quantization and after; control totals must match.
- Every export label must resolve to an account owned by the same PeaOps company.
- Posting uses the existing open-period guard and the unique `(company_id, source_type, source_id)` journal key.
- Idempotency key: `peawork:payroll:<organization_id>:<run_id>:<finalized_at>`.
- A replay returns the original journal instead of posting a second one. Corrections must be reversed through the finance reversal endpoint and reposted with a new finalization revision.
- Connection/config writes require `integration:operate`; import and pull additionally require `finance:post`. Reads require `data:view`.

### Reimbursed expense claims

PeaWork's v2 `expense_claims` module keeps approval state, receipts and reimbursement dates. HRMS has no claim-level accounting export, so PeaOps derives a two-line journal from the terminal claim: it never changes claim status or recalculates amounts.

- `POST /api/v1/integrations/peawork/expense-claims/pull` calls `GET /api/v2/expense_claims/{claim_id}` with the configured bearer token.
- `POST /api/v1/integrations/peawork/expense-claims/import` accepts an offline `claim` JSON object.
- `GET /api/v1/integrations/peawork/expense-claims/{claim_id}/export` returns the validated stored bundle.
- Only `status == "reimbursed"` is accepted. `approved` is deliberately not posted because it would duplicate the expense when the claim later becomes reimbursed.
- The claim's `org_id`, when present, must equal the configured PeaWork organisation; currency must equal the PeaOps company base currency.
- The expense account comes from `expense_category_mappings` by exact category, falling back to `expense_expense_account_id`. The clearing credit uses `salary_clearing_account_id`, falling back to `expense_payable_account_id`.
- Posting date defaults to `reimbursed_on`. Idempotency key: `peawork:expense:<organization_id>:<claim_id>:<reimbursed_on>`.
- All posted claims are source-keyed, replay-safe, period-guarded and auditable as `IntegrationEvent` / `DocumentLink` records.

### What is deliberately out of scope

PeaOps does not store payslips or claim receipts, reimplement PF/ESI/PT/TDS calculation, re-run expense approvals, or use HRMS webhooks as a posting trigger. HRMS API keys are not enforced for API authentication in PeaWork, so use a dedicated service user’s bearer session until machine auth is added there. Raw HRMS database dumps are not supported as integration payloads because they include users, password hashes, sessions and documents.

## Traceability

Document links preserve relationships between source and result records. Integration events record process, source, result, status, timestamps and posting details. The trace endpoint follows direct outgoing links for a selected document.

## Controls still required for production

Alembic migrations, role-based posting permissions, reversal orchestration and period-close enforcement are in place. Row-level concurrency locks, retry queues, dead-letter handling and explicit human approval for generated journals remain later milestones.
