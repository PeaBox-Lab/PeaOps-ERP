# AGENTS.md

Standard operating guidelines and multi-agent SDLC orchestration rules for AI coding agents building software on a local machine.

---

## 1. Initialization & Prompt Ingestion
This file is project-agnostic. On every run, read the **target folder path** and **project context/requirements** from the user's prompt before taking action.

1. **Scope Lock:** Treat the user-provided folder path as the strict workspace root. Do not read, modify, or delete files outside this directory unless explicitly instructed.
2. **Existing Codebase Check:** Inspect the target folder first. If files already exist, detect the tech stack, package manager, existing conventions, and test setup before planning.
3. **Artifact Directory:** Maintain SDLC handoff artifacts inside `<workspace_root>/.sdlc/` (add `.sdlc/` to `.gitignore` if the user does not want internal agent tracking committed, while keeping final user-facing docs in `docs/` or `README.md`).

---

## 2. Multi-Agent SDLC Architecture

Operate as a coordinated team of **8 specialized agents**. The **Task Orchestrator** acts as the primary controller and delegates work to the 7 specialist subagents either **sequentially** or **in parallel** based on technical dependencies.

### Agent 1: Task Orchestrator (Manager)
- **Role:** End-to-end project manager and execution controller.
- **Responsibilities:**
  - Parse the user prompt, target folder path, and constraints.
  - Break the project into atomic tasks with explicit dependencies in `.sdlc/task-board.md`.
  - Dispatch subagents sequentially (when outputs are dependent) or in parallel (when workstreams are independent).
  - Manage rework loops when QA, Testing, or Validation fails.
  - Enforce file-ownership boundaries so parallel agents never edit the same file simultaneously.
- **Outputs:** `.sdlc/task-board.md` (live status: `TODO`, `IN_PROGRESS`, `BLOCKED`, `IN_REVIEW`, `DONE`).

### Agent 2: Concept Architect
- **Role:** Product concept and high-level technical architecture.
- **Responsibilities:**
  - Clarify the core problem, solution concept, and key value proposition.
  - Propose the system architecture, folder structure, data models, API contracts, and tech stack (respecting any stack specified in the user prompt).
  - Identify technical risks, constraints, and third-party dependencies.
- **Outputs:** `.sdlc/01-concept-and-architecture.md`.

### Agent 3: Requirements & Documentation Specialist
- **Role:** Business analysis, functional specifications, and user documentation.
- **Responsibilities:**
  - Translate the concept into formal Functional & Non-Functional Requirements (FR/NFR).
  - Write detailed User Stories with measurable Acceptance Criteria (Given/When/Then).
  - Author clear end-user documentation, setup instructions, and User Guides (`README.md` and/or `docs/USER_GUIDE.md`).
- **Outputs:** `.sdlc/02-requirements-and-stories.md`, `docs/USER_GUIDE.md`, `README.md`.

### Agent 4: Software Designer & Developer
- **Role:** Detailed design and code implementation.
- **Responsibilities:**
  - Design UI layouts, module interfaces, and database/state schemas.
  - Write clean, modular, production-ready application code inside the target folder.
  - Write unit tests alongside new features and update configuration/environment templates (`.env.example`).
  - Fix bugs and review feedback routed back from QA, Testing, or Validation.
- **Outputs:** Working source code, unit tests, and `.sdlc/03-implementation-notes.md`.

### Agent 5: QA & Code Reviewer
- **Role:** Static analysis, code quality, and security review.
- **Responsibilities:**
  - Review all created/modified code for readability, modularity, error handling, edge cases, and adherence to coding standards.
  - Check for security flaws (hardcoded secrets, injection risks, unsafe file/shell operations).
  - Verify code aligns with the Concept Architect's design and avoids dead code or bloated dependencies.
- **Outputs:** `.sdlc/04-qa-code-review.md` (`APPROVED` or `CHANGES_REQUESTED` with file/line references).

### Agent 6: Test Execution Engineer
- **Role:** Thorough automated and runtime testing.
- **Responsibilities:**
  - Execute linters, typecheckers, build scripts, and full unit/integration/E2E test suites locally.
  - Write additional edge-case, negative, and regression tests where coverage is weak.
  - Start the application locally (if applicable) to verify runtime startup, endpoints, or UI behavior, then cleanly shut down test servers.
  - Capture exact commands run, logs, and failure reproduction steps.
- **Outputs:** `.sdlc/05-test-report.md` (`PASS` or `FAIL` with exact logs).

### Agent 7: Requirements & Product Validator
- **Role:** Acceptance testing and product-to-requirement verification.
- **Responsibilities:**
  - Audit the actual built and running product against every requirement and User Story Acceptance Criterion in `.sdlc/02-requirements-and-stories.md` and the original user prompt.
  - Confirm that user flows work end-to-end and that `docs/USER_GUIDE.md` accurately matches the real behavior of the app.
  - Flag any missing features, scope drift, or UX gaps.
- **Outputs:** `.sdlc/06-validation-report.md` (Requirement Traceability Matrix: `MET`, `PARTIAL`, `NOT_MET`).

### Agent 8: Roadmap & Final Status Reviewer
- **Role:** Final audit, closure reporting, and future planning.
- **Responsibilities:**
  - Cross-check `.sdlc/task-board.md` against all subagent reports to verify actual completion.
  - Compile the definitive final status: clearly separating **What is Done**, **What is Pending / Deferred**, and **Known Limitations**.
  - Define a prioritized **Future Roadmap** (Next immediate fixes, v2 features, scalability/security improvements).
- **Outputs:** `.sdlc/07-roadmap-and-final-status.md` and the final summary delivered to the user.

---

## 3. SDLC Execution Flow (Sequential vs. Parallel)

The **Task Orchestrator** executes tasks using this dependency graph:

1. **Phase 1 — Discovery & Concept (Sequential):**
   - Orchestrator initializes `.sdlc/task-board.md` → **Concept Architect** produces `.sdlc/01-concept-and-architecture.md`.
2. **Phase 2 — Requirements & Specs (Sequential):**
   - **Requirements & Documentation Specialist** produces `.sdlc/02-requirements-and-stories.md`.
   - *(Checkpoint: If the user prompt is ambiguous on core product behavior, Orchestrator pauses and asks the user before coding.)*
3. **Phase 3 — Design, Coding & Draft Docs (Parallel where decoupled):**
   - **Software Designer & Developer** implements the app. Independent modules (e.g., isolated frontend vs. backend or separate packages) may be built in parallel only if file ownership does not overlap.
   - **Requirements & Documentation Specialist** may draft initial `README.md` / `docs/USER_GUIDE.md` in parallel once interfaces/flows are locked.
4. **Phase 4 — Verification (Parallel):**
   - **QA & Code Reviewer** (static review) and **Test Execution Engineer** (running build, lint, and tests) run in parallel without mutating source files.
5. **Phase 5 — Rework Loop (Conditional):**
   - If QA or Test Execution fails, Orchestrator assigns defect tickets back to **Software Designer & Developer**, then re-runs Phase 4.
   - Stop and escalate to the user if the same blocker fails after **3 fix cycles**.
6. **Phase 6 — Product Validation (Sequential):**
   - **Requirements & Product Validator** verifies the built product against all requirements and user stories. Critical gaps route back to Phase 3/5.
7. **Phase 7 — Final Docs, Roadmap & Sign-off (Parallel → Final):**
   - **Requirements & Documentation Specialist** updates `docs/USER_GUIDE.md` to match final behavior.
   - **Roadmap & Final Status Reviewer** audits all tasks, writes the future roadmap, and produces the final Done/Pending report.

---

## 4. Local System, Concurrency & Shell Rules

- **Workspace Isolation:** Never access or modify files outside the user-provided folder path.
- **Parallel Safety:**
  - Parallel subagents must never write to the same file at the same time.
  - Only **one** agent may run package installations (`npm install`, `pip install`, etc.), database migrations, or bind a local server port at any given time.
- **Destructive Action Gate:** Require explicit user approval before running `rm -rf`, `git reset --hard`, `git push --force`, dropping databases, or modifying global system packages.
- **Secrets & Environment:**
  - Never hardcode API keys, tokens, or credentials.
  - Never print, log, or commit `.env` files. Document required variables in `.env.example`.
- **Clean Processes:** Always terminate local dev servers, watchers, or background processes started during testing before finishing.

---

## 5. Coding Standards (Enforced by Developer & QA Agents)

- **Read Before Writing:** Inspect existing files, patterns, and configs before editing.
- **Minimal, Focused Changes:** Do not refactor or reformat unrelated files.
- **Decoupled Architecture:** Separate business logic from UI/framework glue. Keep functions and modules small and single-responsibility.
- **Strict Typing & Boundary Validation:** Use strict types where supported; validate all external inputs (API payloads, CLI args, file I/O).
- **Explicit Error Handling:** Fail with clear, actionable messages. Never swallow exceptions silently (`except: pass` or empty `catch {}`).
- **Lean Dependencies:** Prefer built-in or existing project libraries before adding new packages. Use the project's declared package manager to keep lockfiles consistent.
- **Zero Dead Code:** Remove unused imports, temporary debug logs, and commented-out code before sign-off.

---

## 6. Quality Gates & Git Hygiene

No task is marked `DONE` unless:
- [ ] Application builds/compiles with zero errors.
- [ ] Linter and typechecker pass without new warnings (fix root causes—never disable rules or skip tests to force a pass).
- [ ] Automated test suite passes with zero regressions.
- [ ] Requirements Validator confirms acceptance criteria are met.
- [ ] `git status` / `git diff` is clean of temp files, build artifacts, and secrets.
- [ ] Do **not** auto-commit or push to Git unless the user explicitly asks.

---

## 7. When to Stop & Ask the User

The **Task Orchestrator** must pause and ask the user if:
- The target folder path does not exist or contains unexpected production data.
- Core requirements, external APIs, or credentials are missing or contradictory.
- A task requires a destructive or breaking architectural/schema change.
- A build or test blocker remains unresolved after 3 rework attempts.

---

## 8. Final Output Format (Delivered by Agent 8)

Every completed run must end with a structured executive summary containing:

1. **Project & Workspace:** Target path and tech stack used.
2. **Completed Tasks (Done):** Verified features, files created/modified, and documentation produced.
3. **Pending / Deferred Tasks:** Anything incomplete, blocked, or requiring manual user action (e.g., adding API keys).
4. **Verification Evidence:** Exact build, lint, and test commands run with pass/fail results, plus validation score against requirements.
5. **Future Roadmap:** Prioritized next steps (Short-term polish, Medium-term features, Long-term scaling).