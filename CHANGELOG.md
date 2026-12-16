# Changelog

## Unreleased — Lint group S enabled (bandit-style security checks)
### Changed
- Enabled ruff `S` (rule set now E4/E7/E9/F/B/UP/SIM/C4/PIE/RUF/T20/I/N/A/ARG/DTZ/PT/S), which surfaced three real app issues now fixed: `verify_password` relied on an `assert` (stripped under `python -O`) for the algorithm check — replaced with an explicit early `False` (and the exception tuple narrowed to `ValueError`/`TypeError`); the tenant middleware swallowed every exception while peeking at request bodies — now only non-JSON body errors are absorbed (with a comment), so unexpected failures surface; the hardened fake-body path is unchanged for valid JSON. Documented per-file ignores cover tests (asserts are the point, fixture passwords are test data, one test parses XML it just generated) and `app/core/config.py` (development-only `secret_key` default rejected by production startup, plus public issuer/audience identifiers that merely match the heuristic name pattern).
- Added a regression assertion that `verify_password` rejects non-PBKDF2 encoded hashes.

### Verification
`ruff check backend` clean; backend **265 passed + 1 skipped** (security/hardening modules re-run after the change).

## Unreleased — Lint group PT enabled (pytest style)
### Changed
- Enabled ruff `PT` (rule set now E4/E7/E9/F/B/UP/SIM/C4/PIE/RUF/T20/I/N/A/ARG/DTZ/PT). Composite assertions split into one assertion per fact (60 sites), `pytest.raises` calls now pin the expected message via `match=` (password validation, cron parsing, PeaWork base-URL rejection) instead of accepting any `ValueError`, and the `/peawork/connections/test` route function is renamed (`check_connection`) so pytest-style rules no longer mistake a route for a test.

### Verification
`ruff check backend` clean; backend **265 passed + 1 skipped**.

## Unreleased — Lint group DTZ enabled (timezone-aware datetimes)
### Changed
- Enabled ruff `DTZ` (rule set now E4/E7/E9/F/B/UP/SIM/C4/PIE/RUF/T20/I/N/A/ARG/DTZ). App code no longer calls `date.today()` implicitly: a new `app.core.timeutil.business_date()` (local business date via an aware clock) replaces all 14 call sites and the `default_factory` references, so document, expiry and inventory dates keep their operator-timezone semantics explicitly. Tests construct naive datetimes deliberately (the schema stores naive UTC), so the test tree has a documented per-file ignore for DTZ001/003/005/011; the frozen v0.8.0 baseline snapshot keeps its verbatim `utcnow()` via the same mechanism. New `tests/test_timeutil.py` covers `utcnow` (naive UTC) and `business_date` (local calendar date).

### Verification
`ruff check backend` clean; backend **265 passed + 1 skipped**.

## Unreleased — Lint groups extended: A (builtin shadowing) + ARG (unused arguments)
### Changed
- Enabled ruff `A` and `ARG` (rule set now E4/E7/E9/F/B/UP/SIM/C4/PIE/RUF/T20/I/N/A/ARG). Renamed `credits` → `credit_lines` / `credit_total` and `reversed` → `reversal_response` (builtin shadowing), marked framework/interface parameters as intentionally unused (`_principal` on permission-only FastAPI dependencies, `_db` on `_record_view`, `_company_name`/`_doc_number`/`_document_type` on `send_email`, `_connection`/`_path`/`_host`/`_proto` on fetch and socket fakes), removed the dead `cron` parameter from the scheduler test helper, and swapped fixture-only pytest parameters for `@pytest.mark.usefixtures`. The FakeRedis stand-in now records `ex` TTLs (asserted in the lease test) instead of silently dropping them, and the GST httpx fakes absorb extra keyword arguments via `**_kwargs`.

### Verification
`ruff check backend` clean; backend **263 passed + 1 skipped**.

## v0.9.0 — E2E coverage for revamp pages
### Tests
- Playwright now asserts reachability of the pages added in the revamp: GSTR inward, ITC summary, number sequences, milestones, report runs, goods receipts, knowledge base, CSAT summary and the own-account MFA page. Suite: **12/12 passed** live.

## v0.9.0 — Documentation accuracy pass
### Changed
- **`docs/FEATURE_CATALOG.md`** refreshed against the running app (2026-12-16): MFA, tax engine (GST e-invoicing), bank reconciliation, fixed assets, budgets, treasury, FX, consolidation (partial), CRM, landed costs, cycle counting, FIFO valuation, lot/serial tracking, projects/milestones, service desk (KB/CSAT), SSO/MFA, exports and scheduled reports now reflect what ships; remaining gaps (customer portal, WMS/barcode, MRP/quality, payment gateways, EDI, i18n, attachments upload) stay marked missing. The stale feature-driven roadmap section now points at the maintained roadmaps.
- **`docs/USER_GUIDE.md`**: module list matches the current navigation (Finance merged with groups, Service desk and Integrations added; Consolidation & Treasury is a Finance group), tabs described as they render now (labelled create tabs, Actions tab, row-selection detail panel), exports point to the in-app buttons and note `/docs` is disabled in production.
- Login screen no longer advertises a stale test count.

### Verification
`tsc`, `oxlint` and the production build pass; `repository_check.py` and `git diff --check` clean.

## v0.9.0 — Lint gates adopted from AGENTS.md (ruff + oxlint)
### Added
- **Backend `ruff` gate** (`backend/ruff.toml`): correctness rules E4/E7/E9/F plus modernization UP, simplification SIM, comprehension C4 and PIE, with E701/E702 excluded (documented: the compact one-line house style is a separate reformat decision) and one per-file ignore for the frozen v0.8.0 baseline snapshot. 1,500+ findings triaged: unused imports/variables removed, imports split, `== True` → `.is_(True)`, lambdas → `def`, ambiguous names renamed, nested ifs collapsed, `contextlib.suppress` for best-effort lease release, `StrEnum` for status enums, duplicate `SmtpSettingCreate` fields removed, UTC constant modernized, and two migration table-existence checks simplified.
- **Frontend `oxlint` gate** (`npm run lint`, `--deny-warnings`): 3 findings fixed. ESLint is deliberately deferred because `typescript-eslint` does not yet support the project's TypeScript 7 (peer `<6.1.0`) and forcing peers is not acceptable.
- Lint steps added to CI (`build-test.yml` backend/frontend jobs), `scripts/check.sh`, and `repository_check.py`; `AGENTS.md` adopted at the repo root with `.sdlc/` handoff artifacts gitignored (mapping documented in `docs/operations/AGENT_SDLC.md`).

### Verification
`ruff check backend` clean, `npm run lint` clean, `tsc`/build clean, backend **263 passed + 1 skipped**, Playwright **11/11**, `repository_check` OK, MANIFEST regenerated.

## v0.9.0 — Dependency security fixes (from full verification pass)
### Fixed
- **Vulnerable locked dependencies**: `cryptography` 46.0.7 → **50.0.2** (PYSEC-2026-3552/3553/3554, GHSA-537c-gmf6-5ccf) and `pytest` 8.4.2 → **9.2.0** (PYSEC-2026-1845). Pins raised (`cryptography>=50,<51`, `pytest>=9,<10`), both hashed lockfiles regenerated (with the uvloop re-patch), fresh-venv `--require-hashes` installs verified, `pip-audit` now reports **no known vulnerabilities**.
- **CI security job would have failed on flag parsing**: `pip-audit --quiet` is not a valid flag in pip-audit 2.10.1 — removed.

### Verification pass (all gates replicated locally, 2026-12-15)
Fresh-venv lock installs (full + runtime), full backend suite under the new deps (**263 passed + 1 skipped**), bandit clean (`backend/app` + deployment scripts), pip-audit clean, fresh PostgreSQL 16 migration chain (upgrade → downgrade −1 → upgrade, single head `_0036`, structural parity gate passes), backend + frontend Docker image builds, frontend `tsc`/build, live Playwright 11/11, k6 script syntax, all compose overlays (prod/monitoring/PITR) validate, workflow YAML parses, `repository_check.py` clean.

## v0.9.0 — Service-desk knowledge base + CSAT
### Added
- **Knowledge base** (`knowledge_articles`, migration `_0036`): draft/published articles with category, author and a view counter. Readers (`data:view`) see published articles only (search/category filters); drafts are writer-only (403 on list-by-status, 404 on direct read); create/patch/delete require `data:write`, all company-scoped and audit-logged.
- **CSAT feedback** (`ticket_feedback`, one per ticket): rating 1–5 + comment collected after a ticket is resolved/closed (409 otherwise), re-submission replaces the previous rating. `GET /service/csat-summary` reports average rating, response distribution, and response rate over finished tickets.
- Frontend (Service desk module): **Knowledge base** page (create/publish, edit, delete, view-counting detail), **CSAT summary** page, and Record/View CSAT feedback actions on tickets. Fixed the DataTable money formatter money-formatting the generic `value` column (CSAT metrics showed ₹0.00).

### Tests
`test_service_kb_csat.py` (3 tests): publish/list/search/view-count, draft visibility rules, patch/delete, cross-company guards, feedback lifecycle (409 pre-resolution, upsert, summary math). Backend **263 passed + 1 skipped**; Playwright 11/11; screenshot QA (`iter8/`) with an article created and published through the UI. Frontend `tsc` clean.

## v0.9.0 — Cosign release signing (keyless Sigstore bundles)
### Added
- Release workflow now **signs the zip, SBOM and checksum file with cosign keyless signing** (Sigstore bundle format, cosign v3.1.5 via the SHA-pinned `sigstore/cosign-installer` v4.1.4), **verifies every signature in-CI before publishing** (identity regexp scoped to this repo's workflows + GitHub Actions OIDC issuer), and uploads the three `.sigstore.json` bundles as release assets. The SBOM also gets its own build-provenance attestation.
- `docs/operations/RELEASING.md`: artifact inventory and the three verification commands users should run (checksums, cosign verify-blob, `gh attestation verify`).

### Verification
Flag syntax validated against the exact cosign v3.1.5 binary the installer ships (SHA-256 checked against the installer's embedded bootstrap hash): local-key sign→verify round-trip passes and correctly rejects a tampered artifact. Keyless signing itself can only execute under GitHub Actions OIDC — first tagged release is the live proof.

## v0.9.0 — GSTR inward register + ITC summary
### Added
- **`GET /gst/inward`**: books-side inward register derived live from posted AP invoices (drafts excluded), with supplier GSTIN and CGST/SGST/IGST split by supplier-vs-company state (mirrors the outward `_tax_split` rule). Cess is not modelled on invoice lines and reports 0.00; portal GSTR-2B matching is explicitly not performed.
- **`GET /gst/itc-summary`**: ITC available by head vs outward liability, whole-tax net payable, credit carried forward, and per-head indicative rows (head-wise set-off ordering is documented as indicative, not filing-ready).