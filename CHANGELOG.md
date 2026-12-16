
# Changelog

## Unreleased — E2E coverage for revamp pages
### Tests
- Playwright now asserts reachability of the pages added in the revamp: GSTR inward, ITC summary, number sequences, milestones, report runs, goods receipts, knowledge base, CSAT summary and the own-account MFA page. Suite: **12/12 passed** live.

## Unreleased — Documentation accuracy pass
### Changed
- **`docs/FEATURE_CATALOG.md`** refreshed against the running app (2026-12-16): MFA, tax engine (GST e-invoicing), bank reconciliation, fixed assets, budgets, treasury, FX, consolidation (partial), CRM, landed costs, cycle counting, FIFO valuation, lot/serial tracking, projects/milestones, service desk (KB/CSAT), SSO/MFA, exports and scheduled reports now reflect what ships; remaining gaps (customer portal, WMS/barcode, MRP/quality, payment gateways, EDI, i18n, attachments upload) stay marked missing. The stale feature-driven roadmap section now points at the maintained roadmaps.
- **`docs/USER_GUIDE.md`**: module list matches the current navigation (Finance merged with groups, Service desk and Integrations added; Consolidation & Treasury is a Finance group), tabs described as they render now (labelled create tabs, Actions tab, row-selection detail panel), exports point to the in-app buttons and note `/docs` is disabled in production.
- Login screen no longer advertises a stale test count.

### Verification
`tsc`, `oxlint` and the production build pass; `repository_check.py` and `git diff --check` clean.

## Unreleased — Lint gates adopted from AGENTS.md (ruff + oxlint)
### Added
- **Backend `ruff` gate** (`backend/ruff.toml`): correctness rules E4/E7/E9/F plus modernization UP, simplification SIM, comprehension C4 and PIE, with E701/E702 excluded (documented: the compact one-line house style is a separate reformat decision) and one per-file ignore for the frozen v0.8.0 baseline snapshot. 1,500+ findings triaged: unused imports/variables removed, imports split, `== True` → `.is_(True)`, lambdas → `def`, ambiguous names renamed, nested ifs collapsed, `contextlib.suppress` for best-effort lease release, `StrEnum` for status enums, duplicate `SmtpSettingCreate` fields removed, UTC constant modernized, and two migration table-existence checks simplified.
- **Frontend `oxlint` gate** (`npm run lint`, `--deny-warnings`): 3 findings fixed. ESLint is deliberately deferred because `typescript-eslint` does not yet support the project's TypeScript 7 (peer `<6.1.0`) and forcing peers is not acceptable.
- Lint steps added to CI (`build-test.yml` backend/frontend jobs), `scripts/check.sh`, and `repository_check.py`; `AGENTS.md` adopted at the repo root with `.sdlc/` handoff artifacts gitignored (mapping documented in `docs/operations/AGENT_SDLC.md`).

### Verification
`ruff check backend` clean, `npm run lint` clean, `tsc`/build clean, backend **263 passed + 1 skipped**, Playwright **11/11**, `repository_check` OK, MANIFEST regenerated.

### Follow-up (2026-12-16): RUF + T20 enabled
- Added ruff's own correctness rules and the print-statement rule. Stale `noqa` directives removed (14), unused unpacked variables renamed (19), `[headers, *lines]` packing (and a dead no-op loop removed from `pdf_maker`), and startup/scheduler `print`s replaced with module loggers (`peaops.startup`, `peaops.report_scheduler`). The CLI bootstrap script keeps `print` via a documented per-file ignore. The intentional side-effect imports in alembic scripts are annotated `# noqa: F401 - registers every model on Base.metadata` (verified: F401 satisfied and the directive is now recognized as used).

### Follow-up (same day): bugbear enabled
- Added the `B` rules. `B008` is configured (not ignored): FastAPI's parameter functions and the project's `require_permission` factory are declared immutable calls. All **66 `B904`** raise-without-from sites now chain their exception (`from exc`, binding `except … as exc` where needed) via a reviewed AST-assisted fix; the `B905` zip site documents its intentional unequal lengths with `strict=False`.

## Unreleased — Dependency security fixes (from full verification pass)
### Fixed
- **Vulnerable locked dependencies**: `cryptography` 46.0.7 → **50.0.2** (PYSEC-2026-3552/3553/3554, GHSA-537c-gmf6-5ccf) and `pytest` 8.4.2 → **9.2.0** (PYSEC-2026-1845). Pins raised (`cryptography>=50,<51`, `pytest>=9,<10`), both hashed lockfiles regenerated (with the uvloop re-patch), fresh-venv `--require-hashes` installs verified, `pip-audit` now reports **no known vulnerabilities**.
- **CI security job would have failed on flag parsing**: `pip-audit --quiet` is not a valid flag in pip-audit 2.10.1 — removed.

### Verification pass (all gates replicated locally, 2026-12-15)
Fresh-venv lock installs (full + runtime), full backend suite under the new deps (**263 passed + 1 skipped**), bandit clean (`backend/app` + deployment scripts), pip-audit clean, fresh PostgreSQL 16 migration chain (upgrade → downgrade −1 → upgrade, single head `_0036`, structural parity gate passes), backend + frontend Docker image builds, frontend `tsc`/build, live Playwright 11/11, k6 script syntax, all compose overlays (prod/monitoring/PITR) validate, workflow YAML parses, `repository_check.py` clean.

## Unreleased — Service-desk knowledge base + CSAT
### Added
- **Knowledge base** (`knowledge_articles`, migration `_0036`): draft/published articles with category, author and a view counter. Readers (`data:view`) see published articles only (search/category filters); drafts are writer-only (403 on list-by-status, 404 on direct read); create/patch/delete require `data:write`, all company-scoped and audit-logged.
- **CSAT feedback** (`ticket_feedback`, one per ticket): rating 1–5 + comment collected after a ticket is resolved/closed (409 otherwise), re-submission replaces the previous rating. `GET /service/csat-summary` reports average rating, response distribution, and response rate over finished tickets.
- Frontend (Service desk module): **Knowledge base** page (create/publish, edit, delete, view-counting detail), **CSAT summary** page, and Record/View CSAT feedback actions on tickets. Fixed the DataTable money formatter money-formatting the generic `value` column (CSAT metrics showed ₹0.00).

### Tests
`test_service_kb_csat.py` (3 tests): publish/list/search/view-count, draft visibility rules, patch/delete, cross-company guards, feedback lifecycle (409 pre-resolution, upsert, summary math). Backend **263 passed + 1 skipped**; Playwright 11/11; screenshot QA (`iter8/`) with an article created and published through the UI. Frontend `tsc` clean.

## Unreleased — Cosign release signing (keyless Sigstore bundles)
### Added
- Release workflow now **signs the zip, SBOM and checksum file with cosign keyless signing** (Sigstore bundle format, cosign v3.1.5 via the SHA-pinned `sigstore/cosign-installer` v4.1.4), **verifies every signature in-CI before publishing** (identity regexp scoped to this repo's workflows + GitHub Actions OIDC issuer), and uploads the three `.sigstore.json` bundles as release assets. The SBOM also gets its own build-provenance attestation.
- `docs/operations/RELEASING.md`: artifact inventory and the three verification commands users should run (checksums, cosign verify-blob, `gh attestation verify`).

### Verification
Flag syntax validated against the exact cosign v3.1.5 binary the installer ships (SHA-256 checked against the installer's embedded bootstrap hash): local-key sign→verify round-trip passes and correctly rejects a tampered artifact. Keyless signing itself can only execute under GitHub Actions OIDC — first tagged release is the live proof.

## Unreleased — GSTR inward register + ITC summary
### Added
- **`GET /gst/inward`**: books-side inward register derived live from posted AP invoices (drafts excluded), with supplier GSTIN and CGST/SGST/IGST split by supplier-vs-company state (mirrors the outward `_tax_split` rule). Cess is not modelled on invoice lines and reports 0.00; portal GSTR-2B matching is explicitly not performed.
- **`GET /gst/itc-summary`**: ITC available by head vs outward liability, whole-tax net payable, credit carried forward, and per-head indicative rows (head-wise set-off ordering is documented as indicative, not filing-ready).
- **GSTR-3B** now includes an additive `itc` block plus `net_payable` and `credit_carried_forward` (existing fields unchanged).
- Frontend: **GSTR inward (ITC register)** and **ITC summary** pages under Finance → India tax, backed by a new generic `listKey` page option so object responses render their embedded row arrays as tables.

### Tests
`test_gst_inward_itc.py` (4 tests): intra/inter splits, draft/AR exclusion, netting + carry-forward, inverted-range 400, cross-company 403. Backend **260 passed + 1 skipped**; Playwright 11/11; screenshot QA (`docs/audit/ui-revamp-screens/iter7/`) with a real posted inter-state AP invoice (IGST ₹900.00).

## Unreleased — HA/PITR: WAL-archiving overlay, PITR drill, runbook
### Added
- **`deployment/server/docker-compose.pitr.yml`** (opt-in overlay): enables WAL archiving to a named volume on the production db for point-in-time recovery.
- **`deployment/server/scripts/pitr_drill.sh`**: self-contained drill (throwaway clusters) — archive WAL → base backup → write past the recovery point → restore base + replay archived WAL → assert pre-point row present / post-point row absent. Verified locally (PASSED) and wired into CI's restore-drill job. (Uses an xid recovery target for determinism; the runbook documents time-based targets for real restores.)
- **`docs/operations/HA_PITR_RUNBOOK.md`**: recovery tiers with explicit RTO/RPO (Tier 0 dumps 24h/≤4h → Tier 1 PITR ~15min/≤1h → Tier 2 active-passive ~seconds/≤30min manual → Tier 3 managed HA), PITR enable/restore procedures, two-host failover steps with split-brain fencing, monitoring guidance, drill cadence + evidence log.
- Prometheus alerts: `PeaOpsWALArchiverFailing` (critical) and `PeaOpsDatabaseInRecovery` (warning).

### Verification
Dump restore drill re-run locally against the live stack: **PASSED in ~29s** (demo volume; re-measure at production size). PITR drill PASSED locally. Both drills run in CI on every push.

## Unreleased — Redis-backed rate limiting + scheduler election
### Added
- **Shared rate limiting**: when `PEAOPS_REDIS_URL` is set, the login/credential/abuse endpoint limits are enforced from Redis via an atomic Lua sliding-window script, so limits hold across all API workers/replicas (previously per-process). If Redis is unreachable, requests degrade to the in-process limiter rather than failing (documented in `rate_limit.py`).
- **Scheduler leader election**: with Redis configured, the report-scheduler worker acquires a per-tick lease (`SET NX EX`, compare-and-delete release, TTL `PEAOPS_SCHEDULER_LOCK_TTL_SECONDS`=600s) so enabling the scheduler on every replica is safe — exactly one replica sweeps per tick; a dead leader blocks the schedule for at most one TTL. If Redis is unreachable the tick is skipped instead of risking duplicate runs/emails.
- Production compose gains a digest-pinned, internal-only `redis` service (AOF persistence, healthcheck, memory/CPU limits); the API env anchor sets `PEAOPS_REDIS_URL=redis://redis:6379/0`.
- `redis` added to both hashed lockfiles (regenerated; Windows fresh-venv install and Docker image build re-verified).

### Tests
`test_redis_backends.py`: fake-client tests for shared counting, outage fallback, lease exclusion/release semantics, and tick skip/run behaviour; a real-Redis roundtrip test gated on `PEAOPS_TEST_REDIS_URL` (verified against a live `redis:7-alpine`). Backend suite: **256 passed + 1 skipped** without a Redis URL (257 with).

## Unreleased — Frozen baseline migration (+ reconcile/nullability migrations)
### Fixed
- **Migration `20261116_0001` no longer imports the live models.** It now creates the schema from `backend/alembic/baseline_models_0001.py`, a frozen snapshot of the v0.8.0 models (51 tables, standalone metadata) extracted from the v0.8.0 commit. Fresh installs now build their schema by running the real migration chain instead of whatever the code contained on upgrade day — which previously masked migration bugs (e.g. `_0002` creating `opportunities` before its `pipeline_stages` FK target existed; PostgreSQL rejected it, and `_0002` now creates prerequisites in dependency order).
- Databases already past `0001` are unaffected (the revision is already applied); old-style databases built by the former `create_all` subversion upgrade through the new migrations as guarded no-ops (verified on PostgreSQL).

### Added
- **`20261213_0034_reconcile_schema`** (guarded/idempotent): creates the four tables no migration ever created (`approval_records`, `auth_sessions`, `landed_costs`, `tenants`), the missing `saved_reports.schedule_cron` column, and 14 missing list-page indexes — all exposed by running the frozen chain.
- **`20261213_0035_align_nullability`** (guarded): `journal_entries.posting_date`, `tasks.description`, `tasks.assigned_to` aligned to the models' NOT NULL.
- Guard tests (`test_frozen_baseline.py`) pin the snapshot (51 tables, subset of live, separate metadata, baseline migration must not import live models).

### Changed
- CI `migrations-pg` job: strict `alembic check` replaced with a **structural parity gate** (fails on missing/extra tables, columns, indexes, or nullability drift; tolerates pre-existing FK/constraint *naming* cosmetics from tables created by different historical migrations, documented in the workflow).

### Verification
Fresh chain from empty on **PostgreSQL 16** and SQLite: upgrade head → downgrade −1 → upgrade head, zero structural diffs vs live metadata; old-style DB stamped at `_0033` upgrades cleanly; PG-backed test subset passes on the frozen-chain schema. Backend suite: 252 passed (249 + 3 baseline guards).

## Unreleased — UI revamp iteration 6 (residuals: tasks, e-way status, alerts, money formatting)
Screenshots: `docs/audit/ui-revamp-screens/iter6/`.

### Added
- **Project tasks page** gained a List tasks action (selected project → result panel of its real tasks).
- **Sales deliveries** gained a View e-way bill status action.
- **Dashboard alerts strip**: pending-approval and reorder-alert counts (each degrades independently if its feed fails), linking to the respective pages.
- **DataTable formatting**: money-ish columns (amount/price/total/balance/budget/cost/value) render as ₹ amounts; booleans render Yes/No.

### Tests
Playwright 11/11 live; `tsc` clean; Iter-6 screenshot QA green (alert strip, ₹ formatting, both new actions).

## Unreleased — UI revamp iteration 5 (admin/residual homes)
Screenshots: `docs/audit/ui-revamp-screens/iter5/`.

### Added
- **Own-account MFA for everyone**: per-page `readPermission` — the MFA (TOTP) page is now visible to any signed-in user (`data:view`) inside the otherwise admin-only Administration module, sidebar/sub-nav/search filter per page, and deep links to a forbidden page render a proper "Not permitted" panel. Added **Reset MFA (re-auth)** (password confirmation; revokes other sessions).
- **Assign role** action on Users (role select + approved `role_assignment` approval id, `admin:roles`).
- **Bulk import** page (super-admin): import items/parties CSV from a textarea. Backend now accepts both the legacy raw-string body (existing tests unchanged) and a JSON `{entity, csv_text}` object; regression tests for both.
- **Privacy / DSR** page (super-admin): export user data JSON download; disable+lock user (DSR delete) with session revocation.
- **Milestones page** (Projects): create milestones and list a project's register into the result panel.
- **Service tickets**: View comments (result panel). **Invoices**: View e-invoice status (IRN) and Download e-invoice XML actions.

### Tests
Backend **249 passed** (247 + 2 bulk-import body-shape regressions). Playwright 11/11 live; Iter-5 screenshot QA covers MFA reset, bulk-import/DSR pages, milestones, ticket comments, IRN status/XML actions.

## Unreleased — UI revamp iteration 4 (form engine + buried endpoints)
Screenshots: `docs/audit/ui-revamp-screens/iter4/`.

### Changed
- Action/edit forms are seeded from the selected row (editing an employee no longer opens blank); settings pages' tab reads **Edit settings** instead of "Create".
- Line editors use item selects (sales/purchase/BOM lines) instead of raw item IDs; warehouse, project, invoice and finished-item fields converted from number inputs to selects.
- All hardcoded 2026 date defaults replaced with relative `today()`/`todayPlus(n)` helpers.
- Actions are gated per-action: read-only users now see GET/download actions (payslip detail, PDFs, exports) instead of losing the whole Actions tab.
- Convert quote → order moved from Sales Orders to the Quotes page where it belongs; Sales Orders gained **Create integrated invoice (GL)** (idempotency-keyed, posts the atomic GL journal, gated `integration:operate`).
- Payroll runs gained **statutory summary/register downloads** (`payroll:view`); Trial balance gained a **CSV export** button (`reports:view`) — neither requires the API anymore.
- Dashboard tiles link to their lists (Sales → invoices, Receivables → ageing, Inventory → balances), the inventory tile no longer shows the unrelated integration-success %, loading tiles show "…" instead of fake ₹0, the AR donut gains an "Other customers" slice, and Quick Actions' invoice link opens the create form.

### Tests
Playwright 11/11 live (continuously green after the suite's API-login change); `tsc` + production build clean.

## Unreleased — UI revamp iteration 3 (one Finance module, IA consolidation)
Screenshots: `docs/audit/ui-revamp-screens/iter3/`.

### Changed
- **Finance / Finance core / Consolidation & Treasury are now one Finance module** with sidebar groups: Accounting & GL, Receivables & payables, Banking & treasury, Budgets/FX & assets, India tax (GST/TDS). Every retired hash still works forever: `finance-core/<page>` and `finance-ops/<page>` alias to `finance/<page>` (record segment preserved), and the two exact-duplicate reversal pages fold into Journal entries / Invoices (which carry the Reverse actions). Page IDs unchanged; no feature dropped.
- Display renames for consistency: Users/Roles (were verb titles "Create user/role"), Customers & suppliers, Supplier invoices.
- Number sequences now shows its register (list endpoint added in iteration 1); new pages surface previously invisible documents: **Posting profiles** (with a create form — the silent prerequisite for integrated GL posting), **Sales deliveries**, **Goods receipts**, **Report runs**.

### Tests
New e2e alias-contract test (legacy and canonical hashes both resolve; new pages render). Playwright suite uses one API login + injected session (per-test UI sign-ins tripped the login rate limiter) with a dedicated UI sign-in test: **11/11 passed** live in ~14s.

## Unreleased — UI revamp iteration 2 (router v2, shell, detail drawer)
Screenshots: `docs/audit/ui-revamp-screens/iter2/`.

### Added
- **Topbar**: breadcrumb (Module / Page / #record), current company name pill, and a "Find a page" combobox that searches all ~99 registry pages by title (Enter jumps to the first hit). Module pages also get a top segmented sub-nav; the duplicate footer tab strip is gone.
- **Record detail drawer**: selecting a row (or a `#/module/page/<id>` deep link) now shows the record's fields with humanised labels plus a shortcut to its actions, instead of silently hiding the id in the Action form. Legacy record links keep working.
- **GET-action result panel**: report/comparison/payslip/profitability GET actions render their payload as a table instead of a JSON toast.
- **Hash query routing**: `#/finance/invoices?tab=create|actions|view` deep-links tabs; module roots (`#/finance`) redirect to the first page; unknown pages/modules render a real "Page not found" panel. Switching company now keeps the current page (data reloads in place).

### Fixed
- React hooks-order crash (blank app after sign-in) from the module-redirect effect sitting below conditional returns — caught by live screenshot QA, covered by the Playwright suite.

### Tests
Playwright suite green against the live Docker stack (PDF test now drives the row-selection → Actions tab flow); screenshots in `docs/audit/ui-revamp-screens/iter2/`.

## Unreleased — UI revamp iteration 1 (P0 fixes + design tokens)
Roadmap: `docs/audit/UI_REVAMP_ROADMAP_2026-12-12.md`. Screenshots:
`docs/audit/ui-revamp-screens/iter1/`.

### Fixed
- **Mobile/tablet navigation**: the ≤860px drawer never restored `display` from the ≤1000px `display:none` block, and 861–1000px had no navigation at all. Single 1000px drawer breakpoint now; Escape closes; verified live at 390px.
- **PDF downloads**: AP invoice, quote, sales-order and PO "Download PDF" actions dumped binary as JSON text. Download detection now treats any `/pdf` GET (and `.pdf/.xml/.csv/.xlsx`) as a document.
- **Login to an unknown company returned 500** (security_events FK violation on the denied-login insert) instead of 401; event recording can no longer mask auth failures. Regression tests added.
- **Docker image build**: hashed lockfiles were generated on Windows, so Linux-only `uvloop` (via `uvicorn[standard]`) was never pinned and `--require-hashes` installs failed on Linux. `uvloop==0.24.0` (non-Windows marker) pinned in `requirements.txt` and both lockfiles; Docker build and fresh-venv Windows install both verified.

### Changed
- Design tokens (`:root` custom properties, dark-scheme remap), 40px button/input targets, one strong focus ring, AA-safe muted text, required-field `*`, `role=status/alert`, sticky form action bars, `prefers-reduced-motion` guard.
- Create-only pages (run-report, PeaWork pull/import, number sequences) now open on their form instead of a blank panel; tabs show real labels ("Create invoice", "Save connection", "Actions"); breadcrumbs show the module name; `document.title` follows the route.
- Row selection is visible: selected-row highlight, keyboard-selectable rows, and a "Selected record #N" chip with an Actions shortcut.
- Forms no longer auto-select the first customer/item/account or seed demo values (invoice party/lines, payment/journal references, account code/name, user password). SpecForm/TypedForm are real `<form>`s (Enter submits, native `required` works); line fields are labelled; unbalanced journals and incomplete invoice lines are blocked client-side.
- DataTable: humanised headers, union of row keys, skeleton loading, `aria-sort`.
- New read-only backend lists (tenant-scoped): posting profiles, number sequences, report runs (+ per-saved-report runs), sales deliveries, goods receipts — ready for the Iteration-5 IA homes.

### Tests
Backend 247 passed (242 + 3 list-endpoint + 2 login regressions). Frontend `tsc` + build clean; Playwright suite 9/9 against the live Docker stack (2 expectations updated for the new tab labels/selection flow); screenshot QA in `docs/audit/ui-revamp-screens/iter1/`.

## Unreleased — Phase 4 container hardening & repository cleanup
### Added
- Container hardening: every service image pinned by digest (postgres, nginx, Prometheus, Alertmanager, postgres-exporter, Grafana, and both Dockerfiles' base images; Dependabot `docker` ecosystems keep them current), `no-new-privileges` everywhere, `cap_drop: [ALL]` + read-only rootfs with tmpfs `/tmp` on the API, read-only rootfs with tmpfs cache/run dirs on web and proxy, and CPU/memory limits per service. `db` keeps default capabilities for its entrypoint.
- Release archives additionally exclude stray `*.key`/`*.pem`/`*.dump` files.

### Removed
- Orphan insecure `deployment/server/docker-compose.yml` (hard-coded `change-me` secrets, published API port; unreferenced) and tracked debug scripts (`backend/_dbg.py`, `_smoke2.py`, `_test_gst.py`, `_verify_enrich.py`, `fix_demo_seed*.py`, `enrich_existing_demo.py`, Playwright `test-results`). `repository_check.py` now rejects tracked `_*.py` debug scripts and `.gitignore` covers test results and backup dumps. MANIFEST regenerated (266 entries).

### Changed
- No test-count change (242 passing). First CI e2e run against the hardened compose (read-only filesystems, limits) is the runtime proof; if nginx needs more writable paths, the e2e job will surface it.

## Unreleased — Phase 4 release evidence (CI gates & reproducibility)
### Added
- **PostgreSQL migration job** in CI: fresh PG16 database → `alembic upgrade head` → `downgrade -1` → upgrade → `alembic check`, with `auto_create_schema=false` so the chain itself (not `create_all`) builds the schema. The backend test job stays on the fast SQLite path; `tests/conftest.py` now honours `PEAOPS_TEST_DATABASE_URL` so the full suite can run against PostgreSQL unchanged.
- **k6 write-path gate** (`deployment/load/k6-write.js` + CI job): authenticated item/invoice create + invoice post (atomic GL) under load against the seeded demo stack, with failure-rate and p95 thresholds. Complements the read-only smoke script.
- **Restore-drill CI job**: seeds the production stack, runs `backup.sh`, then `restore_drill.sh` into an isolated database with checksum + row-count verification.
- **Hashed lockfiles**: `backend/requirements.lock` (full dev+CI set incl. pinned `pip-audit==2.10.1`) and `backend/requirements.runtime.lock` (production image), both generated with `--generate-hashes` and verified to install cleanly in fresh venvs. CI installs and the backend Dockerfile use `--require-hashes`; lockfiles are required files in `repository_check.py`.
- **Pinned actions:** every third-party action across build-test, security-scan and release workflows is pinned by commit SHA (resolved via `ls-remote`, tagged in comments; Dependabot's weekly github-actions updates maintain them). Bandit now also scans deployment scripts; pip-audit audits the lockfile.
- **Release provenance:** release archives get an `attest-build-provenance` attestation (id-token/attestations permissions) alongside SBOM and SHA-256.

### Changed
- Production compose enables the report scheduler.

## Unreleased — Phase 3 scheduled-report email delivery & payroll statutory exports
### Added
- Scheduled-report email delivery (migration `20261212_0033`): saved reports can carry a `delivery_email`; completed scheduled runs email the persisted result JSON as an attachment via a new `send_text_email` helper (env or DB SMTP, secrets decrypted). Delivery outcome is recorded on the run (`delivery_status`: `sent`/`skipped`/`failed`, `delivered_at`); unconfigured SMTP skips gracefully and transport failures mark the delivery failed without failing the run. The schedule endpoint accepts/validates `delivery_email`, and saved-report listings expose schedule + delivery fields.
- Payroll statutory exports for the local HR engine: `GET /payroll/runs/{id}/statutory-summary` (PF/ESI/PT/TDS/net totals) and `GET /payroll/runs/{id}/statutory-register` (per-employee UAN/PAN and component amounts for challan preparation), both `payroll:view`-gated and tenant-scoped. (Integrated deployments keep PeaWork as payroll system of record.)

### Fixed
- `run_due_reports` now expunges each run after refresh so later commits in the same sweep cannot expire/detach earlier returned runs; `send_text_email` handles the unconfigured `(None,)` SMTP tuple.

### Changed
- Backend suite expanded from 238 to 242 passing tests.

## Unreleased — Phase 3 e-way bills & TDS/TCS withholding
### Added
- E-way bills (`eway_bill_records`, migration `20261212_0032`): generate/cancel per posted sales delivery through the same NIC gateway seam as IRN (fail-closed when unconfigured, failures persisted, generation idempotent), with transporter/vehicle/distance/PIN inputs and GSTINs from the seller/buyer records.
- TDS/TCS withholding: company-configurable rate table (`tds_rates`: section, rate %, threshold, nature, active flag) with CRUD under Finance core. Payments/receipts may name a section; withholding is computed at creation (threshold-aware, atomic — unconfigured sections 409 and persist nothing), stored on the payment (`tds_section`/`tds_rate_pct`/`tds_amount`), and split in the GL journal via the procurement profile's new `tax_withheld_account_id` (TDS: Cr withheld on supplier payments; TCS: Dr withheld on receipts). Challan references can be recorded per payment, and a 26AS-style summary (`/gst/tds-summary`) rolls up gross/withheld/challan coverage by section and kind.

### Changed
- Backend suite expanded from 233 to 238 passing tests.

## Unreleased — Phase 3 GST e-invoice IRN & GSTR exports
### Added
- E-invoice registration persistence (`e_invoice_records`, migration `20261212_0031`): per-invoice IRN/ack/QR/status with tenant scoping and audit events. Registration is idempotent (re-registering a registered invoice returns the stored record without a second gateway call), rejects drafts and AP invoices, and fails closed with a persisted `failed` record (409) when the gateway is unconfigured. Registered IRNs can be cancelled with a NIC reason code + remark.
- GST gateway client (`app/services/gst_client.py`) behind `PEAOPS_GST_API_BASE_URL` / `PEAOPS_GST_API_TOKEN`; unconfigured environments never fake success. Tests mock the transport at the httpx seam — live NIC sandbox verification still requires real credentials.
- `GET /gst/gstr1` (B2B/B2CL sections with buyer GSTIN, HSN summary, totals; registered IRNs annotated) and `GET /gst/gstr3b` (outward taxable value with CGST/SGST split for intra-state and IGST for inter-state supplies), both over posted AR invoices in a date range. Frontend: Register-IRN/Cancel-IRN actions on Invoices and GSTR-1/GSTR-3B pages under Finance core.

### Changed
- Backend suite expanded from 229 to 233 passing tests. E-way bill generation and TDS/TCS remain Phase 3 follow-ups.

## Unreleased — Phase 3 report scheduler worker
### Added
- Scheduled report execution (migration `20261212_0030`): `saved_reports.next_run_at` and persisted `report_runs.result_json`. A dependency-free 5-field cron engine (`app/domain/cron_rules.py`: `*`, steps, ranges, lists, dom/dow OR semantics) and an in-process worker (`app/services/report_scheduler.py`, daemon thread started at API startup only when `PEAOPS_REPORT_SCHEDULER_ENABLED=true`, enabled in the production compose) that executes due reports through the same engine as on-demand runs, records completed/failed runs, advances or parks (`next_run_at=NULL`) broken schedules, and audits each scheduled run as actor `scheduler`.
- The schedule endpoint validates the cron expression (400 on invalid), computes `next_run_at`, requires `reports:manage` (aligned with saved-report creation), and returns the next run time. On-demand runs now also persist `result_json`.

### Changed
- Backend suite expanded from 223 to 229 passing tests. Email delivery of scheduled results remains a follow-up (runs are queryable via `/reports/saved` history); multi-replica deployments should enable the scheduler on one instance only.

## Unreleased — Phase 2C inventory depth (lots, expiry, FIFO, cycle counts)
### Added
- Lot/serial register (`inventory_lots`, migration `20261212_0029`): tracked lots with remaining quantities, unit costs and expiry dates; FIFO issues consume oldest layers first (`consume_fifo`/`fifo_value` in `inventory_rules.py`) and maintain lot quantities plus balance average cost. Serial-tracked items always use FIFO layers.
- Costing method on inventory policies (`weighted_average` default | `fifo`); FIFO receipts create/extend lot layers, FIFO issues price at the blended layer cost (stored as the movement `unit_cost`) and fail atomically with 409 when lot cover is insufficient rather than repricing. Lot-tracked weighted-average issues still require and decrement the named lot.
- Cycle counts (`inventory_cycle_counts`): counted-vs-system variance posts an auditable adjustment movement valued at current average cost (adjustment-approval exempt by design — the count itself is the control; the record is audited), and zero-variance counts are recorded without a movement.
- Endpoints: lot create/list (with `expiring_within_days` filter and `days_to_expiry`), cycle-count create/list, and movement responses now report `costing_method`, blended `unit_cost` and `movement_value`. Frontend: Lots & expiry and Cycle counts pages, costing selector on policies, lot/expiry fields on the movement form.

### Changed
- Backend suite expanded from 218 to 223 passing tests.

## Unreleased — Phase 2C service/support desk
### Added
- Service/support tickets (migration `20261212_0028`): company-scoped tickets with auto-issued `TKT` numbers, priority-driven SLA deadlines (`service_rules.py`: critical 1h/8h, high 4h/24h, medium 8h/72h, low 24h/168h response/resolution), customer and assignee validation, comments, and a state machine (`open → in_progress → resolved → closed`, reopen from resolved/closed).
- Endpoints under `/api/v1/service/tickets`: create, list (status/priority/assignee/breached filters), detail with comments and live SLA state, PATCH (status/priority/assignee/category/description; priority changes recompute SLA from creation), and comment create/list. The first public comment records `first_response_at` and starts work; closed tickets reject comments.
- Frontend **Service desk** module with a Tickets page (create form, Add-comment and Update-ticket actions), and a Playwright smoke entry. Also fixed two stale smoke assertions flagged by the audit (`Create budget`/`Save connection` buttons do not exist; now `Create`).
- `service_ticket` number sequence seeded by company/tenant provisioning, the demo seed and the bootstrap script.

### Changed
- The authorization-coverage meta-test now walks **every** `api/*_routes.py` module (not just `routes.py`), so new route modules cannot regress the principal-dependency gate.
- Backend suite expanded from 212 to 218 passing tests.

## Unreleased — Phase 2C manufacturing GL journals
### Added
- Work-order GL postings via the procurement profile's clearing account as WIP clearing: component issue posts Dr clearing / Cr inventory (source `work_order_issue`, one journal per issue call, idempotency keyed on its first movement), finished-goods receipt posts Dr inventory / Cr clearing with any WIP rounding variance to the procurement expense account (source `work_order_receipt`). Both are atomic with their inventory movements — a missing/incomplete profile fails 409 and rolls back stock, WIP and journals together. Trial-balance verified end-to-end (clearing nets to zero across issue+receipt; GRN stock GL still arrives via subledger sync). Demo seed now provisions the clearing account on both profiles.

### Changed
- Backend suite expanded from 210 to 212 passing tests.

## Unreleased — Phase 2C inventory reversal and manufacturing postings
### Added
- Goods-receipt voiding (`POST /goods-receipts/{id}/void`): restores PO received quantities and order status, reverses the receipt's inventory value, writes an auditable `receipt_void` movement, and refuses (409) when the stock was already consumed or the receipt has a posted GL journal (reverse it first).
- Sales-delivery voiding (`POST /sales-deliveries/{id}/void`): returns issued stock at its original cost and reopens the order to `confirmed`/`partially_delivered`; refused when the order is invoiced or the delivery was already voided.
- Manufacturing postings: `POST /work-orders/{id}/issue` consumes BOM components only (404 for non-BOM items), validates stock, accumulates WIP cost (new `work_orders.wip_cost`, migration `20261205_0027`); `POST /work-orders/{id}/receipt` produces finished goods at average WIP unit cost, records any rounding variance, and completes the order.
- Frontend actions: void goods receipt, void delivery, issue components (line editor), receive finished goods.

### Changed
- Backend suite expanded from 206 to 210 passing tests. Manufacturing GL journals (WIP/COGS posting profiles) remain a follow-up; postings are inventory-costed and audited.

## Unreleased — Phase 2C document lifecycle (cancel transitions)
### Added
- Cancel endpoints for operational documents with state guards and audit events: sales quotes (`draft`/`sent`), sales orders (`draft`/`confirmed`), purchase requests (`draft`/`submitted`), RFQs (`draft`/`issued`), purchase orders (`draft`/`confirmed`), stock transfers (`draft` only — posted transfers are immutable here), and work orders (`draft`/`planned`/`released`). Documents already delivered/received/posted/completed reject cancellation with 409; cross-tenant attempts 403. Frontend Cancel actions added on all seven pages.
- New `backend/tests/test_document_lifecycle.py` (4 tests).

### Changed
- Backend suite expanded from 202 to 206 passing tests. GRN/delivery voiding (inventory + GL reversal) remains a follow-up slice.

## Unreleased — Phase 2B frontend completion (HR edits/deletes, settings prefill, permission gating)
### Fixed
- Permission gating mirrors backend `authorize()` semantics: `admin:*` no longer satisfies `super_admin:*`, and domain-prefix matching (`data:view` implying `data:write`) is gone — read-only users no longer see Create/Action tabs they cannot use.
- Settings forms (SMTP, SSO, PeaWork connection) now prefill from the loaded record instead of demo defaults, so saving can no longer overwrite production config with example values; secrets stay blank (backend preserves them).
- API errors render FastAPI 422 validation arrays legibly (`field: message`) instead of `[object Object]`.
- Dashboard reloads its KPIs when the active company changes (effect now depends on `companyId` and clears stale tiles first).

### Added
- DELETE support in the action framework (with confirmation) and Edit/Delete actions for HR resources: departments, designations, employees, attendance, leave balances, leave requests (delete), salary structures, expense claims, time entries (edit via project-aware path), payroll runs and payslips (delete). Sparse edit forms use opt-in checkboxes so untouched fields are never sent. Removed the spoofable `decided_by` fields from leave/claim approval forms (attribution now comes from the principal server-side).

## Unreleased — Phase 2B projects depth
### Added
- Project milestones: `project_milestones` table (migration `20261205_0026`) with create/list/update/delete endpoints (achieved stamps `achieved_at`), tenant-scoped and audited; frontend Add-milestone action on the Projects page.
- Budget consumption in project profitability: `budget`, `cost_pct_of_budget`, `revenue_pct_of_budget` and `budget_exceeded` alongside the existing revenue/cost/margin figures.
- Billable time → invoice draft: `POST /projects/{id}/billable-invoice` (`finance:invoice`) drafts an AR invoice from recorded billable entries (one line per entry), marks them `invoiced` with a new `invoice_id` link (migration `20261205_0026`), and 409s when nothing billable remains. Frontend Bill-time action added. Posting the draft goes through the atomic invoice-post GL flow.

### Changed
- Backend suite expanded from 199 to 202 passing tests.

## Unreleased — Phase 2B PeaWork egress allowlist & HR mutation auditing
### Fixed
- PeaWork SSRF residual: bridge fetches now resolve the configured hostname and refuse non-public results (private/loopback/link-local/reserved) unless the operator allowlists the host via `PEAOPS_PEAWORK_ALLOWED_HOSTS` (exact or `*.suffix` entries — the supported path for internal compose service names); redirects are explicitly never followed. TOCTOU residual documented in `docs/INTEGRATION.md`.
- HR auditing completed: every HR create/update (departments, designations, employees, attendance incl. upsert branches, leave balances/requests, salary structures incl. upsert, expense claims, time entries) and payroll-run deletion now write audit events with actor + company, joining the deletes/generation/approvals covered previously. HR entity names in audit rows are now uniformly the table names.

### Changed
- Backend suite expanded from 197 to 199 passing tests.

## Unreleased — Phase 2B atomic GL posting
### Fixed
- Invoice posting and payment creation now post their GL journals **atomically** in the same transaction (shared `post_invoice_gl`/`post_payment_gl` helpers in `finance_routes.py`, also used by subledger sync with identical mappings). A missing posting profile or account fails the whole operation with 409 and persists nothing, instead of leaving posted subledgers with no GL counterpart until a manual sync. `POST /invoices/{id}/post` permission aligned to `finance:invoice`.
- Integrated sales/supplier invoicing no longer completes silently with `journal_id=None` when the posting profile is incomplete: matched postings without a complete profile fail 409 and roll back (retryable with the same idempotency key); unbalanced integrated journals surface as 409 instead of 500. Also fixed a latent bug in both integrated paths where `journal.post()` ran before flush (status still `None`, always failing).
- Removed the legacy record-only `POST /fixed-assets/{id}/depreciate` route (no GL, uncapped, non-idempotent); depreciation exists only via the GL-posting finance endpoint. Frontend already used the finance endpoint.

### Changed
- Backend suite expanded from 193 to 197 passing tests; subledger-sync tests updated for atomic semantics (sync now finds invoice/payment journals already linked).

## Unreleased — Phase 2B audit-actor threading
### Fixed
- Audit trail attribution: `AuditEvent` now records the acting user and company (`company_id` added by migration `20261205_0025`) at every `audit()`/`_audit()` call site in routes, finance and PeaWork modules — including auto-posted journals, which thread the actor through `_post_journal`/`_post_source_journal`. Previously every row defaulted to actor `system` with no tenant scope.
- HR mutations: hard deletes (via `_delete`), payroll generation, and leave/expense approvals now write audit events with actor + company. HR creates/patches remain unaudited (tracked in the roadmap).

### Changed
- Backend suite expanded from 191 to 193 passing tests.

## Unreleased — Phase 2B secrets encryption & rate-limit expansion
### Fixed
- Secrets at rest: SMTP password, SSO client secret and MFA TOTP secrets are now Fernet-encrypted under a key derived from `PEAOPS_SECRET_KEY` (`app/security/secretbox.py`, `enc:v1:` prefix, legacy plaintext rows still readable and upgraded on next save). Migration `20261205_0024` widens the affected columns. Note: rotating `PEAOPS_SECRET_KEY` makes stored secrets undecryptable — treat it as a credential-rotation event.
- Rate limiting: expanded beyond login/refresh to MFA verify/reset/setup, change-password, switch-company, SSO callback, bulk-import, DSR delete, document send-email, PeaWork operate endpoints and exports; keys are per (rule, client IP, account), `X-Forwarded-For` is honoured only with `PEAOPS_TRUST_PROXY_HEADERS`, buckets are pruned/bounded, and limits now correctly return **429** (previously an exception raised inside middleware).

### Changed
- Backend suite expanded from 187 to 191 passing tests. Redis-backed limiting remains a Phase 4 item (documented in `core/rate_limit.py`); rules above are the contract it must preserve.

## Unreleased — Phase 2B legacy-route authorization sweep
### Fixed
- Every non-public endpoint in `backend/app/api/routes.py` now has an endpoint-level permission dependency and tenant check (69 endpoints previously relied solely on the middleware fallback), with domain permissions mirroring the central policy (e.g. `finance:configure` for fiscal/bank/number-sequence masters, `reports:view` for report reads). An AST coverage test gates this permanently.
- Ad-hoc exact-company checks (which also denied platform super admins) normalized to `require_company_access` across BOM/project/maintenance/treasury/landed-cost/approval/schedule endpoints; the PDF document helper now fails closed instead of skipping its tenant check when no principal is passed.
- Foreign-key company validation on creates: BOM item/component, maintenance work-order asset, treasury/payment/bank-reconciliation bank accounts, bank-account GL account, and notification recipient must belong to the caller's company (404 otherwise).

### Changed
- Backend suite expanded from 185 to 187 passing tests.

## Unreleased — Phase 2B identity hardening & CRM completion
### Fixed
- Privilege escalation via roles: role creation/assignment now validates against a permission catalog (`security/sod.py`); unknown permissions are rejected, platform permissions (`super_admin:*`, `admin:*`) are grantable only by platform super admins, and nobody can grant permissions they do not hold.
- Session lifecycle: password change revokes all other sessions (current session survives), DSR delete and company-switch revoke sessions, and access-token validation now also requires the account to be active.
- MFA: failed MFA login attempts count toward the 5-strike lockout (the counter was reset before the MFA check); MFA reset now requires a valid refresh token or the account password — a stolen access token alone no longer disables MFA.
- HR attribution/reads: leave and expense-claim approvers are recorded from the authenticated principal (client `decided_by` ignored); employee/expense reads require `hr:view` and salary/payroll/payslip reads require `payroll:view` on top of `data:view`.

### Added
- CRM completion: opportunity `stage`/`probability`/`pipeline_stage_id` persisted (migration `20261205_0023`, with default-stage backfill for existing companies); default pipeline stages seeded by company provisioning, tenant provisioning, bootstrap and demo seeds; `PATCH /opportunities/{id}` stage progression with tenant/FK validation; `POST /leads/{id}/convert` idempotent lead→party conversion; frontend Convert/Advance-stage actions.

### Changed
- Backend suite expanded from 170 to 185 passing tests.

## Unreleased — 2026-12-10 audit & hardening sprint (Phase 2A)
### Fixed
- Cross-tenant bypass: company admins (`admin:*`) could cross tenants on middleware-only endpoints; middleware and inline warehouse/item checks now honour `super_admin:*`-only crossing (switch-company exempt via its own accessible-company check). `allocate_payment` now tenant-checks the payment by path ID.
- Platform settings/provisioning: SMTP/SSO singleton settings, bare company creation and legacy tenant provisioning now require `super_admin:*`; `GET /companies` is scoped to accessible companies.
- PeaWork bridge SSRF/env exfiltration: `credential_env` must start with `PEAWORK_`; base URLs reject embedded credentials and private/loopback/link-local/reserved literal IPs.
- Frontend: silent refresh now persists the rotated refresh token; download actions with query strings (CSV/XLSX/PeaWork dumps) actually download; spec actions seed the record ID from row-click/deep-link instead of always targeting record 1; CRM pipeline/task forms send query params; pipeline stages sort ascending and task lead/opportunity links are company-validated.

### Added
- GET list endpoints the UI already called: payments, journal entries, supplier quotes, inventory movements/policies/reservations, stock transfers, approvals, admin users/roles, CRM tasks — all tenant-scoped with regression tests.
- `deployment/server/scripts/bootstrap_first_admin.py`: clean (non-demo) installs now bootstrap the first company + superadmin (forced password change); both installers run it, and the Linux installer passes superadmin env to both seeds. CI e2e now seeds demo transactions (`INV00001`).
- Production/staging API docs (`/docs`, `/redoc`, `/openapi.json`) disabled in FastAPI and unproxied in prod nginx; Prometheus metrics endpoint scrapeable without a user token (was 401).
- `app/core/timeutil.utcnow()` replacing deprecated `datetime.utcnow()` (suite warnings 840 → 3).
- `docs/audit/AUDIT_2026-12-10.md` and roadmap §8 (Phase 2A done; 2B/2C/3/4 re-sequenced).

### Changed
- Backend suite expanded from 163 to 170 passing tests. README quick-start no longer enables demo seeding; demo credentials are local-evaluation only.

## Unreleased — PeaWork expense-claim bridge
### Added
- Terminal `reimbursed` expense claims can be pulled from PeaWork `/api/v2/expense_claims/{id}` or imported from an offline JSON dump into one source-keyed GL journal per claim.
- Connection-level default expense account, reimbursement payable fallback account and category-to-account mappings; HRMS approval state is never recalculated in PeaOps.
- Guided **Pull expense claim**, **Import expense claim dump** and **Expense bridges** pages with downloadable audit dumps.
- Alembic revision `20261203_0011` and six backend acceptance tests for reimbursement posting, replay, API pull, organisation mismatch, permissions, tenancy, currency, unmapped categories, closed periods and rule validation.

### Changed
- Backend suite expanded from 153 to 159 passing tests.

## Unreleased — PeaWork integration bridge
### Added
- PeaWork HRMS connection configuration that maps one company to one HRMS organisation, stores only a token environment-variable name, and validates the HRMS bearer session.
- Payroll accounting-export pull and offline JSON dump import into one source-keyed GL journal per finalized run, with explicit account-label mapping, currency/finality/balance checks, period guards, integration events, document links and JSON dump export.
- Guided **Integrations** navigation group for connection setup, connection test, payroll pull/import, bridged runs and downloadable audit dumps.
- Alembic revision `20261202_0010` and six backend acceptance tests for mapping, replay, API pull, permissions, tenancy, currency, unmapped labels, closed periods and rule validation.

### Changed
- Backend suite expanded from 147 to 153 passing tests; Playwright list now includes eight smoke tests.

## Unreleased — Phase 1 finance core
### Added
- `finance:post`-guarded finance API: currency/rate masters, FX revaluation, budgets and variance, direct/indirect cash flow, subledger-to-GL sync, bank statement import/auto-match/summary, credit/debit notes, journal/invoice reversals and fixed-asset capitalisation/depreciation/disposal.
- Source-linked GL journals with `DocumentLink` protection, a database-level unique source key, reversal metadata and closed-period enforcement on every generated posting.
- Guided **Finance core** navigation group and finance-aware fixed-asset row actions in the web UI; action bodies and exact action permissions are now honored.
- Alembic revision `20261201_0009` with reversible SQLite/PostgreSQL-safe DDL and 13 finance acceptance tests.

### Fixed
- Trial balance, income statement and balance sheet now include historically posted entries that were later reversed, so reversals net to zero.
- Foreign-currency invoices and payments post `base_amount` to the GL at the captured rate; `exchange_rate` and `base_amount` are exposed by the API.
- Budget variance nets journal movement before taking the magnitude, so reversals no longer double-count actuals.
- GRN subledger sync uses received quantity rather than ordered quantity; fixed-asset disposal accounts for impairment.
- Cash-flow queries no longer produce ambiguous joins; date filters apply to both direct and indirect views.
- Optional account selectors in guided forms stay optional, and domain wildcards such as `finance:*` satisfy exact action checks as they do in the backend.

### Changed
- Backend suite expanded from 134 to 147 passing tests; page-level write checks now require the exact configured permission.

## Unreleased — market-aligned SME ERP revamp
### Added
- Market-gap audit, consolidated roadmap and release gate in `docs/audit/MARKET_GAP_AND_REVAMP_ROADMAP.md`.
- HR/payroll foundation: departments, designations, employees, attendance, leave balances/requests, salary structures, payroll runs, payslips, expense claims and project timesheets, with PF/ESI/professional-tax math and approval permissions.
- Guided UI for every HR/payroll/timesheet page, project profitability action, PWA shell and hidden-console desktop launcher.
- Superadmin credentials generated by both VM installers and shown once; opt-in monitoring stack, k6 load gates and upgrade/rollback docs.

### Fixed
- MFA setup/reset/login binding, refresh-token rotation and active-session JWT binding.
- Path-ID tenant isolation and exact action permissions; platform admins no longer inherit tenant access by accident.
- SSO state, expiry, PKCE, issuer and company mapping checks; failed SSO state no longer creates a session.
- GST CGST/SGST vs IGST payloads, HSN/POS data, XML escaping, PDF text escaping and safe download filenames.
- GRN inventory postings, real report execution, journal account ownership and bulk-import error reporting.
- React hook crash, unauthenticated downloads, silent token refresh, logout revocation, API contract mismatches, company switching, global search navigation and RBAC-aware responsive navigation.
- Linux/Windows installer env/preflight/cert issues, CI E2E port/secrets/seed, Bandit path, release gates and stale documentation.
- Vite dev proxy now defaults to the local backend on `:8000` and accepts `VITE_API_PROXY`, removing 502 sign-in errors when the Docker proxy is not running.

### Changed
- Frontend dependencies pinned with a lockfile and `npm ci`; backend test suite expanded to 134 passing tests.
- Alembic revision `20261130_0008_hr_payroll` adds HR tables and company GST fields with a reversible downgrade.

## Unreleased — deployment, CI and operations hardening
### Added
- Safe `deployment/server/scripts/upgrade.sh` (preflight, verified pre-upgrade backup, build, health gate).
- Opt-in localhost monitoring profile (Prometheus, Alertmanager, Grafana, postgres_exporter) and `make monitor-up`/`monitor-down`.
- k6 load smoke thresholds and baseline gates documented in `docs/operations/LOAD_TESTING.md`.
- Windows/Linux desktop launcher uninstall scripts and a Linux "Stop PeaOps" desktop entry; launchers now wait for health before opening the browser.
- Secret scanning (gitleaks) and Dockerfile/Compose checks in security CI; SPDX SBOM with releases.

### Fixed
- Linux installer now sources `.env.production` before preflight, resolves its own directory, creates `certs/` first, copies Let's Encrypt files without a quoted brace expression, and uses a restrictive umask for private keys.
- Installers and Makefile consistently use `.env.production` (legacy `.env` is migrated); CI E2E now uses port 8090, supplies compose secrets and seeds demo data.
- Off-site backups now read DB/container settings from the env file, require encryption at rest, verify checksums/decryption and apply retention; restore drills restore an archived backup file.
- Hosting cron recipe no longer truncates passwords containing `=`; cert renewal restarts the proxy by service name.
- Release ZIP excludes `.env`, certs, backups and logs; repository checks ignore local untracked `.env` files but still reject committed secrets.

## 0.8.2 - 2026-11-17 — Approval Binding
### Added
- Exact approval binding for four high-risk business/admin actions.
- Approval-binding security guide and four cumulative user stories.
- Five approval-binding rule tests.

### Fixed
- Missing API imports used by authentication and integrated sales posting.
- Mutable report-parameter defaults.

### Changed
- Product/API/frontend version advanced to 0.8.2.

## 0.8.1 - 2026-11-16 — Controlled pilot hardening
### Added
- Central deny-by-default route authorization policy.
- Revocable refresh sessions and logout.
- Maker-checker approval records and selected SoD conflicts.
- Optimistic approval version checks.
- Pilot operations, session/access and SoD guides.
- 16 pilot-hardening tests.

### Changed
- Product/API/frontend version advanced to 0.8.1.
- Controlled-pilot access posture strengthened.

## Unreleased (earlier) — VM-ready, guided UI, hosting playbook, invoice PDF/email
### Added
- Global cross-module search (`GET /api/v1/search`, typed hits across invoices, sales/purchase orders, quotes, parties, items)
- Sidebar search input + `#/search/<query>` results page (type pills, reference labels)
- CSV/XLSX export for sales orders, purchase orders and parties
- Invoice PDF export (professional layout, party GSTIN, lines, totals)
- Invoice e-invoice XML export (existing, retained)
- Invoice email via optional SMTP; **mailto fallback** when SMTP is not configured
- Prometheus metrics at `/metrics/prometheus`
- Test session isolation (`conftest.py`) and period-close enforcement tests
- Web container IPv6 listen fix (healthcheck no longer fails)
- `.dockerignore` files, runtime/dev requirements split, VM installers, hosting and audit docs, help-topics guide, UI walkthrough
- Guided, schema-driven forms for every create action in the web UI
- Dashboard charts (capital profile, top customers, AR donut) and live KPI tiles
- Silent session refresh (see Fixed)

### Changed
- Frontend tables render status columns as colored pills; legacy `/health` removed; connection pool pre-ping enabled.
- End-to-end API flow test (login → invoice → allocation) running in CI on an isolated database; test-session isolation via `tests/conftest.py`.
- `deployment/server/install.sh` / `deployment/server/install.ps1`: one-command VM installers (Docker, .env generation, self-signed or real TLS certs, build, start, optional demo seed, preflight).
- `deployment/server/scripts/seed_pilot_demo.py` and `gen_self_signed_cert.py` shared helpers.
- Client-hosting guide `docs/operations/HOSTING_AND_CLIENT_ONBOARDING.md` (Linux & Windows VMs, tenancy models, TLS, backups, client onboarding).
- Help-topics guide `docs/help/HELP_TOPICS.md` and a UI walkthrough section in `docs/USER_GUIDE.md`.
- `.dockerignore` for backend/frontend builds.

### Fixed
- **Silent session expiry**: frontend never used the refresh token — every call failed after 15 minutes with "Token expired". `api.ts` now refreshes 30s before expiry and retries once on 401 (single-flight), with graceful sign-out on failure.
- Web container health check failing behind IPv6 (`[::]:80/443` listens added) — proxy now starts.
- Frontend build used absolute `http://localhost:8000` API URLs; now same-origin with dev/preview proxies.
- Post-create lists now refresh automatically; guided forms preselect the first available option; invoice form no longer wipes line items on save.
- Number sequence coverage for all document types in the pilot seed.

## 0.8.0 - 2026-11-16
### Added
- User, role, permission, user-role and security-event models.
- Password policy, PBKDF2 hashing, signed expiring access tokens and lockout.
- Protected administration APIs and production runtime validation.
- Alembic migration baseline and production migration job.
- Liveness/readiness endpoints and request/security headers.
- On-prem production Docker stack with PostgreSQL, web, API and TLS proxy.
- Backup, checksum, restore, preflight and bootstrap-admin tooling.
- Apache-2.0 license, notice and complete GitHub community/governance files.
- CI, migration smoke test, CodeQL, dependency review, Dependabot and release workflows.
- Production, security, database, incident, maintenance, upgrade and publishing guides.
- Security, operations and open-source user stories.

### Changed
- Product/API/frontend version advanced to 0.8.0.
- Production schema ownership moves from automatic creation to Alembic.
- Release classified as controlled-pilot candidate, not GA.

## 0.7.0 - 2026-11-16
### Added
- Insight, statements, KPIs, reports, exports, data quality and complete documentation suite.

## 0.6.0 - 2026-11-16
### Added
- Idempotent integration, trace, delivery, matching and GL posting.

## 0.5.0 - 2026-11-16
### Added
- Inventory ledger, balances, valuation, transfers and reorder.

## 0.4.0 - 2026-11-16
### Added
- Procurement request-to-receipt.

## 0.3.0 - 2026-11-16
### Added
- Sales quote-to-order and credit controls.

## 0.2.0 - 2026-11-16
### Added
- Finance AR/AP and ageing.

## 0.1.0 - 2026-11-16
### Added
- ERP foundation and GL.
