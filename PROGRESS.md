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

## M1 — Tape Cracker + data quality ✅ (2026-12-07)
- **Done:**
  - Field dictionary generated from the official SEC XSD v3.1: 72 fields, 14 code lists.
  - Streaming cracker producing typed Arrow tables (exact decimals).
  - Pandera schema validation.
  - Parquet and Postgres storage (Alembic migration 0001, idempotent `COPY` load).
  - DQ report covering single-period and cross-month checks.
- **Real data:**
  - 3 months: 79,101 / 79,102 / 79,102 records. 0 parse issues, 0 unknown elements, and schema valid.
  - Pool end balances: $744,970,118.95 / $715,581,029.23 / $688,359,257.04.
  - Findings F1–F7 are in `docs/data_dictionary.md`, and the full report is `docs/reports/dq_carmax-2025-2.md`.
  - Paid-off loans stay in the tape (OQ-2 answered).
  - The balance identity holds for 100% of loans.
  - 4 charged-off loans were reinstated.
  - Credit balances exist.
  - 1 loan appeared in September.
- **Tests:** 59 passed locally (including the Postgres test). CI now has a Postgres service and runs `alembic upgrade`.
- **Commit:** `204b963` (CI run 47789002199 green).
- **Decisions:**
  - ADR 0004: canonical schema = SEC names, `decimal128`.
  - ADR 0005: hard schema vs soft DQ findings; balance identity chosen empirically.
- **New open questions:** OQ-3 (reinstated charge-offs in the servicer's loss figures) and OQ-4 (the loan that appeared).
- **For you:** exercises `parse_value` and `roll_forward_breaks`.

## M2 — Pool Analytics ✅ (2026-12-07)
- **Done:** 20 exact metric functions (~40 metric values per period) and `scripts/compute_metrics.py`. The report is `docs/reports/metrics_carmax-2025-2.md`.
- **Tests:** 88 passed. Analytics coverage is 99%, against hand-computed values.
- **First comparison with the certificate (October):**
  - Exact: active count, two delinquency buckets, WAC.
  - Close: the 31–60 bucket.
  - Unexplained: pool balance (about $834), WA terms (+0.47 months), charge-offs and extensions. All of this goes to M3.
- **Decisions:** documented in `docs/notes/M2.md`: end-balance weighting, both pool-balance conventions, a per-loan prepayment proxy.
- **New open question:** OQ-5 (is `repossessedProceedsAmount` cumulative?).
- **For you:** exercises `weighted_average` and `delinquency_buckets`.
