
# Finance User and Controller Guide

## Core workflows

- Create and post balanced journals.
- Create AR/AP invoices and post them to open status.
- Record receipts/supplier payments and allocate them without exceeding outstanding balances.
- Review ageing, trial balance, income statement and balance sheet.
- Configure and review sales/procurement posting profiles with administrators.
- Resolve three-way-match exceptions before AP journal posting.

## Period-end checklist

1. Review unposted/draft documents.
2. Resolve integration exceptions and incomplete profiles.
3. Reconcile AR, AP, inventory value and trial balance.
4. Review statement classification and balance-sheet difference.
5. Export evidence and retain report parameters.

## Key controls

Debits equal credits. Posted journals are immutable in principle. Allocations cannot exceed balances. Supplier match exceptions do not auto-post. Reporting depends on correct account types.

## v0.8.2 journal posting
Posting a journal requires an approved `journal_post` record bound to that journal entry. The preparer and checker must be distinct.

## Finance core workspace (new)

The **Finance core** navigation group contains the controller-facing workflows added in Phase 1:

1. **Currencies / Exchange rates** — maintain company currencies and dated rates.
2. **FX revaluation** — revalue open foreign-currency invoices once per invoice and date; gains/losses post automatically.
3. **Budgets / Budget variance** — set account and period budgets, then review actuals and alert thresholds.
4. **Subledger → GL sync** — post unposted invoices, payments and goods receipts. Re-running is safe; each document posts once.
5. **Bank statement lines / Bank reconciliation workbench** — import lines, auto-match by amount/date/reference and post unmatched lines to a clearing account.
6. **Credit & debit notes** — create, post and reverse notes against source invoices.
7. **Journal / Invoice reversals** — reverse a posted journal or an invoice that has been synced to the GL.
8. **Cash flow** — review direct cash movement and the indirect operating-profit view.

The existing **Finance → Fixed assets** page now links GL accounts and supports capitalisation, depreciation and disposal from the same row actions.

### Recommended month-end order

1. Confirm all source documents are posted and period status is open.
2. Run **Subledger → GL sync** and review **Trial balance**.
3. Import and auto-match bank statement lines; investigate anything left in clearing.
4. Revalue foreign-currency balances.
5. Capitalise/depreciate/dispose fixed assets.
6. Post credit/debit notes and any approved reversals.
7. Review **Budget variance** and **Cash flow**, then export evidence.

All generated journals respect closed periods. If a period is closed, the action is rejected with the period code instead of posting silently.

## PeaWork payroll integration

Use **Integrations → PeaWork connection** to map a PeaOps company to a PeaWork organisation and its GL accounts. An integration operator can save and test the connection; a user who also holds `finance:post` can pull a finalized run or import an offline JSON dump from **Integrations → Pull payroll run** / **Import payroll dump**.

The bridge posts one journal per finalized run and records the source run, integration event and JSON payload. Re-running the same run returns the original journal instead of duplicating it. Use **Payroll bridges → Download JSON dump** to retain the validated payload for audit. Payroll calculations, payslips and statutory filings stay in PeaWork.

For reimbursements, use **Pull expense claim** or **Import expense claim dump**. PeaOps accepts only claims that HRMS has marked `reimbursed`; it debits the mapped expense account and credits the bank / reimbursement clearing account. **Expense bridges** lists posted claims and provides their audit dumps. Approval, receipts and reimbursement decisions remain in PeaWork.
