# Agent SDLC workflow (AGENTS.md adoption)

How the multi-agent SDLC guidelines in `AGENTS.md` map onto this repository.
Internal handoff artifacts live in `.sdlc/` (gitignored); durable, user-facing
output stays in `docs/`, `CHANGELOG.md` and `README.md`.

## Artifact mapping (avoid duplication)

| `.sdlc/` artifact | Existing repo equivalent | Convention |
|---|---|---|
| `task-board.md` | roadmap §8 log (`docs/audit/MARKET_GAP_AND_REVAMP_ROADMAP.md`) | live working board; only milestones go to the roadmap |
| `01-concept-and-architecture.md` | `docs/ARCHITECTURE.md` | update the durable doc; keep the working note internal |
| `02-requirements-and-stories.md` | `docs/FEATURE_CATALOG.md`, `docs/USER_GUIDE.md` | acceptance criteria live with the feature catalog |
| `03-implementation-notes.md` | `CHANGELOG.md` (Unreleased section) | every user-visible change is logged there |
| `04-qa-code-review.md` | `docs/audit/AUDIT_<date>.md` postscripts | dated audit docs carry durable findings |
| `05-test-report.md` | CI workflows (`.github/workflows/build-test.yml`) | exact commands/results echoed in the run summary |
| `06-validation-report.md` | roadmap §8 acceptance notes | requirement traceability summarized in the roadmap |
| `07-roadmap-and-final-status.md` | `docs/ROADMAP.md`, `docs/ADVANCED_ROADMAP.md` | prioritized next steps land in the roadmap docs |

## Operating decisions for this repo

- **Workspace isolation:** scratch scripts, venvs and drill work dirs go under
  `.sdlc/` inside the repo (gitignored), not the system temp directory.
- **Destructive-action gate:** database drops, `rm -rf`, `docker rm -f`,
  force-pushes and global package installs need explicit approval first.
  Non-destructive test-container cleanup (`docker rm` of a drill container the
  run created) is part of normal cleanup.
- **Process cleanup:** containers/servers started for testing are removed at
  the end of the run; the long-running local demo stack is only stopped when
  the user asks.
- **Git:** no commit or push unless the user explicitly asks (§6). When asked,
  follow the repo's `MANIFEST.txt` + `repository_check.py` conventions.
- **Quality gates:** `ruff` (backend) and ESLint (frontend) join the existing
  pytest / bandit / pip-audit / tsc / Playwright gates.
