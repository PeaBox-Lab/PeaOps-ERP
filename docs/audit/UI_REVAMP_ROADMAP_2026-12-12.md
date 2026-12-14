# UI Revamp Roadmap — 2026-12-12

Goal: keep **every feature and every existing hash route** (`#/module/page[/record]`,
all 99 registry pages + dashboard/search/add-company), but make the app simple,
clean and usable: one Finance home, visible record selection, real forms, no
dangerous seeded defaults, working PDF downloads, a usable mobile drawer, and a
consistent design-token system (with dark mode).

Baseline audits (2026-12-12, three parallel agents): UX structure, visual design
system, feature→page map. Root causes they agree on:

- `styles.css` carries two generations; at ≤1000px the sidebar is `display:none`
  and the ≤860px drawer never restores it → no navigation on phone/tablet.
- Row click only hides the selected id in state; record deep-links land on a
  bare Action form; 6 create-only pages open blank (default tab `view` with no
  View tab); 4 of 5 PDF actions fall through to a JSON dump of binary.
- Forms auto-select the first customer/item/account, seed demo values and even a
  ready-to-submit password; they are not `<form>`s, so `required` never fires and
  errors render far from the submit button.
- Finance is split across three modules (Finance / Finance core / Consolidation),
  six pages duplicate another page's list, and several backend capabilities
  (posting profiles, integrated invoicing path, payroll statutory exports, MFA
  reset, role assignment, bulk import, DSR, milestones list, ticket comments…)
  are unreachable or buried in manual-ID dropdowns.

## Iterations (each committed, tested, screenshot-QA'd)

### Iteration 1 — P0 correctness + design tokens ✅ done 2026-12-12
Evidence: `docs/audit/ui-revamp-screens/iter1/` (login, dashboard, invoice list
with selected row, blank-by-default invoice form, mobile drawer). Playwright
9/9 live; backend 247 passed. Also fixed en route: unknown-company login 500
(FK on security event), and the Windows-generated lockfiles missing Linux-only
`uvloop` (Docker `--require-hashes` build failed) — both pinned/tested.

### Iteration 1 detail
- Mobile/tablet drawer fixed: single 1000px nav breakpoint, `display:flex`
  restored, Escape/scrim close, focusable toggle.
- Design tokens (`:root` custom properties, light + `prefers-color-scheme: dark`),
  base button/input sizing (40px targets), one strong `:focus-visible` ring,
  AA-safe muted text, required-field `*`, `role=status/alert`, sticky form
  action bar, selected-row treatment, `prefers-reduced-motion` guard.
- Create-only pages open on Create; tab labels use `post.label` ("New invoice").
- PDF/download detection: any GET action whose path contains `/pdf` (or ends
  `.pdf/.xml/.csv/.xlsx`) or has `download` goes through preview/download —
  never `JSON.stringify` of a blob.
- No auto-first-option in SpecForm (blank "Select…" placeholder, required
  validation), no seeded password/reference defaults in typed forms, invoice
  party not auto-selected; add `aria-label`s to line inputs/remove buttons.
- Docker runtime-lock build failure investigated (see QA notes).

### Iteration 2 — Router v2 + shell ✅ done 2026-12-12
Evidence: `docs/audit/ui-revamp-screens/iter2/` (module-root redirect, detail
drawer, `?tab=create` deep link, page-search, 404). Hooks-order crash on
sign-in found by screenshot QA and fixed. Company switch preserves route.

### Iteration 2 detail
- Hash query support (`?tab=&q=&from=&to=&action=`) with legacy URLs unchanged;
  module roots redirect to first page; real 404; `document.title` per page;
  breadcrumb `Finance / Invoices`; top segmented sub-nav replaces footer strip.
- Topbar page-search combobox searching the page registry + entity hits.
- Company name always visible in topbar; switch preserves current route.

### Iteration 3 — EntityPage v2 + DataTable v2 ✅ done 2026-12-12 (with Iteration 5 IA merge)
Detail drawer + GET result panel landed in Iteration 2; DataTable human
headers/union keys/skeletons/keyboard selection in Iteration 1. The Finance
IA consolidation (formerly Iteration 5) also landed here: one Finance module
with 5 groups, permanent hash aliases, duplicate reversal pages folded, and
posting-profiles/deliveries/goods-receipts/report-runs pages wired to the new
list endpoints. Evidence: `docs/audit/ui-revamp-screens/iter3/`, Playwright
11/11 (incl. alias-contract test).

### Iteration 3 detail
- Selected-row highlight + sticky "selected record" chip; record segment opens
  a detail drawer (fields + actions) instead of a hidden ID; row kebab actions
  for the common operations; exports as header buttons.
- GET/report actions render a result panel (table) — no JSON toasts.
- DataTable: humanised headers, union of keys, money/date formatting, skeleton
  loading, "updated HH:MM:SS", page-size selector, `aria-sort`, labelled filter.

### Iteration 4 — One form engine (SpecForm ≈ TypedForm) ✅ done 2026-12-12
Real `<form>`s, no auto-selection and no seeded demo values landed in
Iteration 1; Iteration 4 added row-seeded action/edit forms, item/warehouse/
project/invoice selects replacing raw-ID inputs, `todayPlus()` date defaults,
per-action tab visibility, and buried-endpoint homes (integrated invoice,
convert-on-Quotes, statutory downloads, trial-balance CSV). Evidence:
`docs/audit/ui-revamp-screens/iter4/`. Remaining polish items are tracked
below under "Residual".

### Iteration 4 detail
- Real `<form onSubmit>` (Enter works), inline per-field errors with focus to
  first invalid, sticky footer with error summary.
- `*_id` number fields → remote selects with "code — name" labels; line editors
  become labelled stacked cards on mobile with per-line totals; journal lines
  removable; unbalanced journal blocks Save.
- Edit/PATCH forms seeded from the selected row; stale hardcoded 2026 dates →
  `todayPlus(n)` helper; settings pages become prefilled **Edit** forms.

### Iteration 5 — IA consolidation (features retained, aliases kept)
- Finance / Finance core / Consolidation & Treasury → one **Finance** module
  with groups (Accounting, Receivables & payables, Banking & treasury,
  Budgets/FX/assets, India tax). Retired hashes alias to canonical pages
  (record segment preserved), e.g. `finance-core/fc-journal-reversals/5` →
  `finance/journal/5`.
- Orphan backends get homes: posting profiles, number sequences, report runs,
  statutory exports (download), MFA reset + per-page permission for own MFA,
  assign-role action, bulk import, DSR, item edit, trial-balance CSV button,
  IRN/e-way status views, milestones page, ticket comment thread, integrated
  invoice action on Sales orders, convert-quote on Quotes, project-tasks fix.
- Dashboard: per-widget skeleton/error (never fake ₹0), linked tiles, alerts
  strip, donut "Other", as-of timestamp.

### Iteration 6 — QA, screenshots, docs
- Playwright runs (desktop + mobile viewport), screenshots saved under
  `docs/audit/ui-revamp-screens/` (before/after), backend suite, `tsc`, build,
  compose validation, repository check. CHANGELOG/README/roadmap updated.

## Residual (not yet built — honest list)
- Iteration 6 (2026-12-13) closed: project-tasks listing, e-way status view,
  dashboard alerts strip, DataTable money/boolean formatting. Evidence:
  `docs/audit/ui-revamp-screens/iter6/`, Playwright 11/11.
- Iteration 5 (2026-12-13) closed: own-account MFA + reset (per-page
  `readPermission`), assign-role, bulk-import page (JSON+raw bodies), DSR
  page, Milestones page, ticket comments read, IRN status + e-invoice XML.
  Evidence: `docs/audit/ui-revamp-screens/iter5/`, backend 249 passed.
- Still open: project-tasks listing real tasks of a selected project
  (page currently lists projects + add-task form); e-way bill status view.
- Remaining raw-ID fields without a source registry entry (e.g. transporter,
  approval `expected_version` auto-fill, BOM component lines inline).
- Dashboard alerts strip (pending approvals/reorder/overdue counts) and
  per-widget error states; DataTable money/date column formatting and
  server-side paging.
- Frozen baseline migration ✅ done 2026-12-13 (see CHANGELOG: v0.8.0 snapshot
  in `backend/alembic/baseline_models_0001.py`, reconcile `_0034`, nullability
  `_0035`; fresh PG16 + SQLite chains verified, old-style DB upgrade path
  verified). Redis rate limiting + scheduler election ✅ done 2026-12-14
  (shared Lua limiter with in-process outage fallback, per-tick Redis lease;
  real-Redis roundtrip verified). HA/PITR ✅ done 2026-12-14
  (`docs/operations/HA_PITR_RUNBOOK.md`, PITR overlay + drill; dump drill
  re-verified locally ~29s at demo volume).
- GSTR inward/ITC ✅ done 2026-12-14 (`/gst/inward`, `/gst/itc-summary`,
  GSTR-3B ITC block; screenshots iter7).
- Cosign signing ✅ done 2026-12-14 (keyless bundles for zip/SBOM/checksums,
  in-CI verification, `RELEASING.md`; flag syntax proven against cosign
  v3.1.5 locally — first tagged release is the live OIDC proof).
- Knowledge base + CSAT ✅ done 2026-12-15 (KB articles with draft/published
  visibility, per-ticket feedback + summary; screenshots iter8). The
  long-running roadmap is now fully built; remaining items are operational
  (first green Actions run, first tagged release, live-sandbox verifications
  for NIC GST / OIDC IdP / PeaWork).

## Compatibility rule
Page IDs and hash shapes never break: renames are display-only, merges keep
aliases forever, and a route-inventory check (registry ids extracted and
asserted resolvable) guards every refactor step.
