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

## M3 — Servicer report extraction + first reconciliation ✅ (2026-12-07)
- **Done:**
  - Deterministic certificate parser: 204 numbered lines, each cited by table, row and line.
  - Curated CarMax label map, validated against the document's label text.
  - LLM labeler using the same validator: Fake-tested, including a hallucination retry.
  - LLM client layer: Anthropic/OpenAI over `httpx`, FakeLLM, disk cache, retry on validation failure.
  - Reconciler with precision-aware tolerances, plus a servicer self-consistency check.
- **Real results** (`docs/reports/recon_carmax-2025-2.md`, 26 figures per month):
  - Matches: 6 (Aug), 8 (Sep) and 9 (Oct).
  - Always exact: active loan count, WAC (to the reported precision), and the 91–120 and 121+ delinquency buckets.
  - The servicer's begin balance equals its previous end balance in both transitions.
  - Breaks (honestly listed):
    - pool balance: $645–$1,230 (minor);
    - weighted-average terms: +0.47 months;
    - 31–60 bucket: off by 1–2 loans;
    - interest collected: about −1%;
    - charge-offs: tape higher by 27–57%;
    - extensions: +3–4%.
- **Tests:** 100 passed.
- **Decisions:** ADR 0006 (LLM layer; no API key during the build, so deterministic paths come first and no invented LLM numbers).
- **For you:**
  - Add an API key to run the LLM labeler (`docs/TODO_FOR_KESHAV.md` §3).
  - Exercise: `reporting_precision`.

## M4 — Rule extraction + rule engine ✅ (2026-12-07)
- **Done:**
  - Rule DSL with quote and page verification.
  - Prospectus chunker with page anchors.
  - Hybrid retrieval (BM25 + LSA + RRF).
  - Generic baseline extractor, plus an LLM extractor (FakeLLM-tested, including a hallucinated-quote retry).
  - Precision/recall evaluation against gold.
  - Deterministic engine with per-loan reasons and trigger tests.
  - Versioned rule sets with approval.
  - The cutoff tape (03/2025) was fetched, and the trust's pool identified (data dictionary F8).
- **Results:**
  - Retrieval gold-quote recall at k = 8: hybrid 15/16, dense 15/16, BM25 13/16.
  - Baseline extraction: P 0.86 / R 0.50.
  - The Delinquency Trigger isn't met (0.80–0.86% vs 6.54%), consistent with the certificate in all 3 months.
  - Eligibility at cutoff: 8 of 10 rules pass 100%. E05 flags 50 loans (a term-convention artifact, F9). E11 flags 2 repossessed loans (unverified).
- **Tests:** 117 passed.
- **Decisions:** ADR 0007 (retrieval).
- **For you:**
  - **Verify the gold rule set** (`docs/TODO_FOR_KESHAV.md` §4).
  - LLM extraction needs an API key.
  - Exercises: `rrf_fuse` and `evaluate_condition`.

## M5 — LangGraph orchestration + Break Investigator + human review + audit log ✅ (2026-12-07)
- **Done:**
  - LangGraph pipeline with conditional edges and an `interrupt` for review (SQLite checkpointer, so `run` and `resume` can be separate processes).
  - Review actions: approve, override (comment required), send-back. Invalid input is re-asked.
  - Append-only, hash-chained audit log (Postgres with a trigger that blocks UPDATE/DELETE, plus a JSONL backend).
  - Read-only investigation tools with a call budget.
  - Playbook investigator, and an LLM investigator (FakeLLM-tested).
  - Excel and PDF reconciliation pack.
- **One command:**
  - `scripts/run_pipeline.py run --deal carmax-2025-2 --period 2026-10-31` pauses for review.
  - `... resume --thread <id> --action override --comment ...` exports the pack.
  - The demo run produced 30 audit events with an intact chain. Committed copies are in `docs/reports/packs/`.
- **Real investigation results** (`docs/reports/investigations_carmax-2025-2.md`, 20 breaking metrics):
  - WA original term: EXPLAINED (payments convention, all 3 months).
  - Charge-offs: PARTLY explained (≥97.7%, reinstatement netting).
  - Tested but not verified: pool balance, WAM, interest.
  - No hypothesis available: 15 metrics.
- **Tests:** 123 passed, including an end-to-end pause/reject/resume/export test on the sample.
- **Decisions:** ADR 0008.
- **For you:** run `--investigator llm` once you have a key. Exercise: none new (M5 is integration; review `run_check`).

## M6 — Messy tape + Column Mapping Agent ✅ (2026-12-07)
- **Done:**
  - `synth/messify.py`: seeded messy servicer CSVs with ground truth. Includes 4 header styles (one of them opaque `Col_N` names), mixed dates, `$`-formatted strings, three percent formats, split dates, junk columns and value maps.
  - `ingest/column_mapper.py`:
    - fingerprints plus value profiles learned from a clean tape;
    - name + fingerprint scoring with Hungarian assignment;
    - a code validation gate that sends anything doubtful to human review;
    - an LLM mapper behind the same validator (FakeLLM-tested).
- **Result** (`results/column_mapping.md`, 30 held-out seeds × 500 loans):

  | Mapper | Accuracy |
  |---|---|
  | Name only | 50.5% |
  | Fingerprint only | 76.1% |
  | Name + fingerprint | **92.9%** (worst seed 83.3%) |

  - The validation gate sends 16.1% of columns to review, which lifts auto-accepted accuracy to 95.1%.
  - Development seeds (0–9) scored 96.0%. The held-out split is what gets reported.
- **Tests:** 137 passed.
- **For you:** run `scripts/eval_mapping.py --mapper llm` with a key. Exercises: `parse_currency` and `name_similarity`.

## M7 — RL environment + eval harness + leaderboard ✅ (2026-12-07)
- **Done:**
  - `env/corrupt.py`: 6 labelled error types, plus report-figure corruption.
  - `env/environment.py`: `reset`/`step` API, 4 tasks, read-only tools, and rewards with efficiency and hallucination penalties.
  - `env/verifiers.py`: pure scoring functions.
  - `env/agents.py`: baseline agents and ablations, plus LLM agents for mapping and rules.
  - `scripts/run_eval.py` → `results/leaderboard.md` (reproducible: a re-run gives identical output).
  - `docs/environment.md`.
- **Leaderboard** (20 seeds):

  | Task | Agent | Score |
  |---|---|---|
  | Error detection | DQ checks | **0.934** |
  | Error detection | DQ checks, no previous month | 0.800 |
  | Column mapping | Combined | **0.914** |
  | Column mapping | Fingerprint only | 0.791 |
  | Column mapping | Name only | 0.461 |
  | Rule extraction | Pattern, BM25@12 | **0.700** |
  | Rule extraction | Pattern, hybrid@8 / dense@8 | 0.632 |
  | Root cause | Subset-sum search | **1.000** |
  | Root cause | Greedy | 0.000 |

  Every error-detection miss is a status flip (12 of 20), and all 3 false positives are real cures.
- **Gap vs the brief:** the brief asks for "at least 2 models". With no API key in the build, the leaderboard compares baselines and ablations only. `--llm provider:model` adds model rows (see TODO §3).
- **Tests:** 145 passed.

## M8 — API + UI + deploy + docs + demo ✅ (2026-12-07, live URL pending)
- **Done:**
  - FastAPI with read endpoints (real full-data results from `demo/bundle/`) and live run/review endpoints (the real pipeline on the sample).
  - An 8-page UI served by the same app.
  - `Dockerfile`, compose `api` service and `render.yaml`. The image was built and smoke-tested locally.
  - README, architecture (Mermaid), demo script, resume bullets and cold email, screenshots.
- **Tests:** 147 passed, including the API end to end (pause → rejected input → send back → approve → pack → 409).
- **Decisions:** ADR 0009 (FastAPI + static UI + one Docker container on Render).
- **For you:**
  - Deploy (`docs/TODO_FOR_KESHAV.md` §5, about 10 minutes).
  - Record the Loom (`docs/demo_script.md`).
  - Verify the gold rules (§4).
  - Add an LLM key and run the LLM rows (§3).

## Commit index (all CI green on GitHub Actions)
| Milestone | Commit |
|---|---|
| M0 | `b098a85`, `f852ee6`, `218513e` |
| M1 | `204b963` |
| M2 | `a43edd5` |
| M3 | `086df55` |
| M4 | `df3b6bc` |
| M5 | `421ce63` |
| M6 | `ad33254` |
| M7 | `2e2c279` |
| M8 | `2eef72b` |

## Post-M8: break investigation, round 2 (2026-12-08)
- **New verified partial explanations (playbook):**
  - `wa_remaining_term`: counting remaining *scheduled payments* (remaining term − grace + 1, the same convention that explains WA original term) closes ≥94.6% of the gap every month. Residual ≤0.03 months.
  - `extended_balance`: the certificate uses END balance, not begin. Exact in Aug and Oct; ≥98.8% in Sep (one $1,381.14 loan, OQ-8).
- **Investigated, not verified (open questions, not in the playbook):** the delinquency gap loans (OQ-6) and the principal ↔ defaults reclassification with its carried pool-balance gap (OQ-7).
- **Tests:** `tests/unit/test_variants.py` (hand-computed values for the two new variants).

## Post-M8: UI redesign (2026-12-08)
- Product-grade web app: sidebar workflow, tie-out grid on the overview, consistent page heads, cited source lines that link to the SEC filing, grouped open breaks, and a redesigned run-and-approve form. Responsive down to phone width; keyboard focus is visible.
- Same API and data. The UI only arranges figures the scripts produced. ADR 0010.
- README screenshots regenerated.

## Post-M8: AI reliability features (2026-12-08)
- **Real LLM agent at no cost:** a `local` provider (Ollama or llama.cpp, OpenAI-compatible) with schema-constrained decoding. Qwen2.5-3B-Instruct ran the break investigator on all 20 real breaks on CPU.
- **Agent design:** tagged-union action (prompt v2), scoped checks, verifier feedback with one revision (prompt v3), graceful stop after 3 invalid outputs, and a grounding check that rejects numbers the agent never saw.
- **Measured** (`results/investigator_ablation.md`): playbook explains 4/20. LLM agent with every check offered: 0/20, all 16 proposals rejected, 13 for the wrong figure, 63,630 tokens. Scoped + feedback: 2/20, 0 wrong-figure proposals, 22,048 tokens.
- **Traces:** every investigation stores agent/tool/verifier steps; new UI page "Agent traces" with a comparison and an ablation table.
- **Calibration and deferral** (`results/calibration.md`): threshold chosen on dev seeds, reported on test: 54.2% of columns auto-accepted at 99.3% accuracy. Isotonic calibration: ECE 0.178 → 0.025. New UI page with charts.
- **Eval regression gate in CI** (`scripts/eval_gate.py`, `results/eval_baseline.json`).
- **Tests:** 163 passed. **Exercise:** `pool_adjacent_violators` (TODO(keshav)), solution in `docs/solutions/`. **Notes:** `docs/notes/applied_ai.md`. **ADR 0011.**

## Post-M8: review, Windows support and speed (2026-12-16)
- **Fixed:** crashes on Windows (text encoding), `run_eval.py` running out of memory, LLM agent crash paths and a
  gap in the grounding check, `get_report_cell` in `scripts/investigate.py`, API 500s, Back button and stale pages.
- **Faster:** every full-data step together 99 s → 58 s on a same-size tape (2 cores), with identical results. First page load 227 kB → 44 kB.
- **Simpler:** Postgres is opt-in (`--db`), and `docs/START_HERE.md` maps the code and tools. No new dependency.
- **Tests:** 184 passed, including Postgres. CI also runs on Windows.
- **Notes:** `docs/notes/improvements.md`.
