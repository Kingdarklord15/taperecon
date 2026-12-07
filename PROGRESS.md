# Progress log

## M0 — Setup + data ✅ (2026-12-07)
- **Done:**
  - Scaffold, tooling and CI config.
  - Index-driven EDGAR fetcher.
  - CarMax 2025-2 Aug–Oct 2026 downloaded and cached: 692 MB, 22 requests, and 0 on re-run.
  - 203-loan sample committed.
- **Tests:** 24 passed locally, offline. ruff and `mypy --strict` are clean. The GitHub CI run is still pending (repo not pushed yet).
- **Commit:** `b098a85`
- **Decisions:**
  - ADR 0001: trust and reporting window.
  - ADR 0002: fetching design.
  - ADR 0003: `TODO(keshav)` exercises.
- **Findings:**
  - HTML documents are served 109 bytes larger than the index says.
  - Paid-off loans stay in the CarMax tape.
  - Ally uses a filer CIK folder for its documents.
- **For you:** link GitHub (`docs/TODO_FOR_KESHAV.md` §1). Exercises: `select_filings` and `RateLimiter.wait`.
