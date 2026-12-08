# TapeRecon — agentic loan-tape reconciliation on real SEC data

[![CI](https://github.com/Kingdarklord15/taperecon/actions/workflows/ci.yml/badge.svg)](https://github.com/Kingdarklord15/taperecon/actions/workflows/ci.yml)

**The problem.** Every month, private-credit and ABS back offices receive a loan-level "tape"
from each servicer. They clean it, recompute the pool's numbers, check them against the deal's legal
rules, reconcile them with the servicer's own report, chase every mismatch, and get a human to sign
off, with an audit trail for every figure. Most of this is manual.

**TapeRecon** automates that workflow end to end on real public data: CarMax Auto Owner Trust
2025-2's monthly Reg AB II filings from SEC EDGAR (≈79,100 loans in each of 4 monthly tapes, the servicer
certificates and the prospectus).

> **Core principle:** LLMs read and interpret; deterministic code computes. Every number is
> produced by tested Python. Every LLM output is schema-validated and cited, and is never used as arithmetic.

**Live demo:** _pending deploy (see `docs/TODO_FOR_KESHAV.md` §5)_ · Run locally in 3 commands (below).

![Overview](docs/img/overview.png)

## What it does
| Step | What happens | Result on real data |
|---|---|---|
| **Crack** | Streams the 240 MB EX-102 XML into a typed table whose schema is *generated from the SEC's XSD* (72 fields, 14 code lists), then validates it with Pandera. | 316,407 loan-month records, **0 parse issues** ([DQ report](docs/reports/dq_carmax-2025-2.md)) |
| **Data quality** | Balance identity, roll-forward, zero-balance retention, appear/disappear checks. | Identity `end = begin − principal − charge-off − adj` holds for **100%** of loans; paid-off loans stay in the tape (44% of records) ([findings](docs/data_dictionary.md#findings-on-the-carmax-2025-2-tapes-aug-oct-2026)) |
| **Analytics** | ~40 exact `Decimal` metrics: balances, collections, losses, delinquency buckets, WAC/WAM, concentration. | [metrics report](docs/reports/metrics_carmax-2025-2.md) |
| **Report extraction** | Deterministic parse of the servicer certificate. Line → metric labels are anchored to the report's own text. | 204 cited lines per month |
| **Reconcile** | Ours vs reported, with tolerance set by the precision of each printed figure. | Oct 2026: **9/26 figures match exactly**; breaks listed honestly ([recon](docs/reports/recon_carmax-2025-2.md)) |
| **Rules** | Prospectus RAG (BM25 + LSA + RRF) → typed rules with **verified quotes and pages** → human approval → engine. | Delinquency Trigger 0.80% vs 6.54%: not met, **consistent with the certificate in all 3 months** ([rules](docs/reports/rules_carmax-2025-2.md)) |
| **Investigate breaks** | Hypotheses are *verified by code* in every period, using read-only tools under a call budget. | WA original term **explained** (payments convention); charge-offs **≥97.7% explained** ([investigations](docs/reports/investigations_carmax-2025-2.md)) |
| **Review + audit** | A LangGraph `interrupt` for approve / override (comment required) / send back. Append-only, hash-chained audit log. Excel + PDF pack. | [demo pack](docs/reports/packs/) |
| **Messy tapes** | A seeded messifier (incl. opaque `Col_N` headers) and a Column Mapping Agent with a validation gate. | **92.9%** accuracy on 30 held-out seeds ([mapping](results/column_mapping.md)) |
| **LLM agent** | A tool-calling break investigator run on a free open-weights model (Qwen2.5-3B, local, CPU) with schema-constrained decoding, a tagged-union action, a grounding check and verifier feedback. Every step is traced. | scoped agent explains **2 of 20** real breaks with **0 wrong-figure proposals** ([ablation](results/investigator_ablation.md)) |
| **Trust** | Confidence calibration (ECE, isotonic regression) and a human-deferral threshold chosen on dev seeds, reported on held-out test seeds. | **54.2%** of columns auto-accepted at **99.3%** accuracy; ECE 0.178 → 0.025 ([calibration](results/calibration.md)) |
| **Evaluate** | A gym-style environment (`reset`/`step`), a corruptor, deterministic verifiers, a leaderboard, and an **eval regression gate in CI**. | see below |

## Evaluation (from [`results/leaderboard.md`](results/leaderboard.md), 20 seeds)
| Task | Best agent | Score | Ablation |
|---|---|---|---|
| Error detection (6 injected error types) | DQ checks with previous month | **0.934** | no previous month: 0.800 |
| Column mapping (messified tapes) | name + value fingerprints | **0.914** | name only 0.461 · fingerprints only 0.791 |
| Rule extraction (16-rule gold set) | pattern baseline, BM25@12 | **0.700** | hybrid@8 0.632 · dense@8 0.632 |
| Reconciliation root cause | exact subset-sum search | **1.000** | greedy 0.000 |

CI runs the suite on the committed sample and **fails the build if any agent's score drops**
below [`results/eval_baseline.json`](results/eval_baseline.json) (`scripts/eval_gate.py`).
The environment is documented in [`docs/environment.md`](docs/environment.md).

## The LLM agent on real breaks (from [`results/investigator_ablation.md`](results/investigator_ablation.md))
Same 20 breaking figures (Aug–Oct 2026), same read-only tools, same verifier. The model is
Qwen2.5-3B-Instruct (open weights, Q4_K_M) served locally by llama.cpp on 2 CPU cores: no API key,
no cost. A cause counts only if code reproduces the servicer's figure with it in every month.

| Investigator | Explained | Proposals rejected by verifier | Wrong-figure proposals | Tokens | Model time |
|---|---|---|---|---|---|
| Playbook (fixed list of causes) | **4 of 20** | 4 of 8 | 0 | – | – |
| LLM agent, all checks offered | 0 of 20 | 16 of 16 | 13 | 63,630 | 19.9 min |
| LLM agent, scoped + verifier feedback | 2 of 20 | 4 of 6 | **0** | 22,048 | 7.0 min |

What this shows: a small model left alone proposed plausible-sounding but wrong causes, and **every
one was caught** by the deterministic verifier. Scoping its options to the figure's own checks and
feeding the verifier's verdict back removed wrong-figure proposals and cut tokens by 65%, but the
3B model still trails the hand-written playbook. Every step is visible on the UI's **Agent
traces** page. Frontier models plug in with one setting (`--provider anthropic|openai`); none were
run, because the build spends no money (ADR 0006).

## Quick start
```bash
uv sync --all-groups && cp .env.example .env     # set SEC_USER_AGENT="Name email"
uv run pytest                                    # 147 tests, offline, on the committed sample
uv run uvicorn taperecon.api.app:app             # UI at http://localhost:8000
```
Full pipeline on real data (downloads ~950 MB from EDGAR, cached):
```bash
uv run python scripts/fetch_edgar.py --cik 0002063979 --latest-paired 3
uv run python scripts/fetch_edgar.py --cik 0002063979 --start 2025-03-01 --end 2025-03-31 --no-prospectus
docker compose up -d db && uv run alembic upgrade head
uv run python scripts/crack_tapes.py --deal carmax-2025-2
uv run python scripts/compute_metrics.py --deal carmax-2025-2
uv run python scripts/reconcile.py --deal carmax-2025-2
uv run python scripts/rules.py apply --deal carmax-2025-2
uv run python scripts/run_pipeline.py run --deal carmax-2025-2 --period 2026-10-31   # pauses for review
uv run python scripts/run_eval.py
```

## Speed
`uv run python scripts/run_all.py` runs the whole project on the committed sample in **~3 s**;
`--full` runs everything on the real data (4 × 79k-loan tapes, all reports, all three evals) in
**~83 s** on a 2-core machine. Tapes are converted column-wise with Arrow (6 s per 240 MB file),
cracked in parallel, and skipped entirely when unchanged; evals run in parallel. Timings come
from `run_all.py`'s own summary.

## Architecture
See [`docs/architecture.md`](docs/architecture.md) (Mermaid diagram), and the ADRs in [`docs/decisions/`](docs/decisions/).

| | |
|---|---|
| ![Reconciliation](docs/img/recon.png) | ![Investigations](docs/img/breaks.png) |
| ![Rules](docs/img/rules.png) | ![Review](docs/img/review.png) |
| ![Agent traces](docs/img/agents.png) | ![Calibration](docs/img/trust.png) |

## Limitations
- **One trust, one servicer.** CarMax's certificate format is parsed with a curated label map. Ally 2025-1 is shortlisted as the second servicer.
- **Unexplained breaks remain.** Pool balance ($645–$1,230), principal (about ±$8k), interest (−1%), the 31–60 delinquency bucket (1–2 identified loans) and losses. WA remaining term and extensions are only partly explained. See [`docs/open_questions.md`](docs/open_questions.md).
- **Draft gold set.** The rule gold set is drafted from the prospectus with machine-verified quotes, and still needs human verification.
- **Injected errors in the environment.** These are realistic but synthetic. Root cause is constructed to have an exact answer.
- **Only a small local model was run.** The LLM agent numbers come from a 3B open-weights model on CPU. No frontier model was run (no key, no spend); the report labeller, rule extractor and column mapper LLM paths are FakeLLM-tested only.
- **No deployed URL yet.** The deploy is a Docker image plus a Render blueprint; a live URL needs an account.

## Honest scope statement
This uses public consumer auto ABS data. Middle-market private credit tapes are not public, but
the workflow (crack → validate → compute → apply rules → reconcile → human review) is the same.

## Future work
- Run frontier models through the same harness and add them to the investigator ablation and the leaderboard.
- Extend the investigator's checks to delinquency timing, interest allocation and extension definitions.
- Add a second servicer (Ally 2025-1) to test generalization of the report parser and the mapping.
- Neural dense retrieval, compared on the same retrieval-recall table.
- A slimmer serve-only image; a Next.js front end if the UI grows.

## Repository guide
`PROGRESS.md` (milestone log) · `docs/notes/M0–M8.md` (learning notes with interview Q&A) ·
`docs/solutions/` (reference solutions for the `TODO(keshav)` exercises) · `docs/TODO_FOR_KESHAV.md`.
