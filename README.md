<div align="center">

# TapeRecon

**An AI agent that checks a loan servicer's monthly report against the raw loan data, explains every mismatch, and waits for a person to sign off.**

Built on real public SEC filings for CarMax Auto Owner Trust 2025-2.

[![CI](https://github.com/Kingdarklord15/taperecon/actions/workflows/ci.yml/badge.svg)](https://github.com/Kingdarklord15/taperecon/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Tests](https://img.shields.io/badge/tests-182%20passing-brightgreen)
![LangGraph](https://img.shields.io/badge/orchestration-LangGraph-1C3054)

[What it does](#what-it-does) · [Results](#results-at-a-glance) · [How the AI is kept honest](#how-the-ai-is-kept-honest) · [Quick start](#quick-start) · [Tour](#a-tour-of-the-app) · [Limitations](#limitations)

</div>

![TapeRecon overview: the tie-out grid](docs/img/overview.png)

---

## The problem

Every month, credit funds and asset-backed bond investors receive two things from each loan
servicer:

1. a **loan tape**: one row per loan, with balance, rate, payments and delinquency, and
2. a **servicer report**: the pool-level totals the servicer says are true.

An operations analyst then rebuilds the totals from the tape, checks the deal's legal rules,
**ties out** every figure to the report, chases each mismatch (a **break**), and gets sign-off with
an audit trail. It is slow, manual and error-prone, and it is exactly what AI startups in private
credit operations are automating.

TapeRecon does the whole workflow on real data and measures how well each part works.

> **Core principle: AI reads, code computes.** Language models may interpret documents and
> propose explanations. Every number in the output is computed by tested Python, and no
> explanation counts until code has verified it.

## What it does

| Step | What happens | Result on the real data |
|---|---|---|
| **1. Read the loan tape** | Streams the SEC's 240 MB XML file into a typed table whose schema is generated from the SEC's own specification (72 fields). | 316,407 loan-month records, **0 parse errors** |
| **2. Check data quality** | Balance identity (`end = begin − principal − charge-off − adjustment`), month-to-month roll-forward, loans appearing or vanishing. | Identity holds for **100%** of loans |
| **3. Compute pool figures** | About 40 figures (balances, collections, losses, delinquency buckets, weighted averages) in exact decimal arithmetic. | [metrics report](docs/reports/metrics_carmax-2025-2.md) |
| **4. Tie out to the servicer** | Parses the servicer's certificate, cites the exact line for each figure, and compares within the precision the servicer printed. | **23 of 78** figure-months tie exactly; every break is listed ([recon](docs/reports/recon_carmax-2025-2.md)) |
| **5. Apply the deal's rules** | Retrieves rules from the prospectus (BM25 + LSA + RRF), extracts them with verified quotes and page numbers, and applies them. | Delinquency trigger 0.80% vs a 6.54% limit, **consistent with the servicer** in all 3 months |
| **6. Investigate breaks** | An agent uses read-only tools to propose causes; code recomputes the figure to verify each one. | 4 of 20 breaks explained by the playbook, 2 by the LLM agent ([details](#the-llm-agent-on-real-breaks)) |
| **7. Human sign-off** | The LangGraph pipeline pauses; a person approves, overrides (comment required) or sends it back. | Excel + PDF pack, hash-chained audit log |
| **Messy files** | Scrambles a clean tape like a real servicer spreadsheet; a mapping agent recovers the columns. | **92.9%** of columns mapped correctly on 30 held-out seeds |

## Results at a glance

Every number below is produced by a script in this repo. None is typed in by hand.

| What was measured | Result | Source |
|---|---|---|
| Spot errors planted in a loan file | **0.934** (precision 0.976, recall 0.900) | [`results/leaderboard.md`](results/leaderboard.md) |
| Map a messy servicer spreadsheet | **91.4%** (name only: 46.1%, value fingerprints only: 79.1%) | [`results/leaderboard.md`](results/leaderboard.md) |
| Find the loans behind a reporting difference | **1.000** (greedy baseline: 0.000) | [`results/leaderboard.md`](results/leaderboard.md) |
| Read rules from the prospectus | **0.700** on a 16-rule gold set | [`results/leaderboard.md`](results/leaderboard.md) |
| Columns safe to map with no person | **54.2%** at **99.3%** accuracy | [`results/calibration.md`](results/calibration.md) |
| Confidence calibration error (ECE) | **0.178 → 0.025** after isotonic calibration | [`results/calibration.md`](results/calibration.md) |
| LLM agent on 20 real breaks | **2 explained**, 0 wrong-figure proposals, 65% fewer tokens than unscoped | [`results/investigator_ablation.md`](results/investigator_ablation.md) |

## How it works

```mermaid
flowchart LR
    subgraph SEC["SEC EDGAR (public filings)"]
        T["Loan tape<br/>ABS-EE XML"]
        R["Servicer report<br/>10-D"]
        P["Prospectus<br/>424B5"]
    end
    T --> C["Read + validate<br/>typed schema"]
    C --> M["Compute figures<br/>exact decimals"]
    R --> X["Parse report<br/>cited lines"]
    P --> RAG["Retrieve + extract rules<br/>quotes verified"]
    M --> REC["Tie out"]
    X --> REC
    RAG --> ENG["Rule engine"]
    C --> ENG
    REC --> AG["Break investigator<br/>LLM agent + tools"]
    AG --> V{"Verified<br/>by code?"}
    V --> H{{"Person<br/>signs off"}}
    ENG --> H
    H --> OUT["Excel + PDF pack<br/>audit log"]
```

The full diagram is in [`docs/architecture.md`](docs/architecture.md), and every design decision
has a short record in [`docs/decisions/`](docs/decisions/).

## How the AI is kept honest

Every step the agent proposes passes these gates, in order:

| # | Gate | What it stops |
|---|---|---|
| 1 | **Constrained decoding** | The model can only produce JSON in the schema's shape. Each step is a tagged union, *call a tool* or *conclude*, so "both" or "neither" can't be written. |
| 2 | **Schema validation** | Pydantic checks every step. A bad step is retried twice with the error, then the break is closed as open instead of crashing the run. |
| 3 | **Read-only tools** | Typed, parameterised queries over the tape. No SQL from the model, and at most 12 calls per break. |
| 4 | **Recompute in code** | A cause counts only if recomputing the figure that way reproduces the servicer's number **in every month**. |
| 5 | **Grounding check** | If the explanation quotes a number the agent never saw, it is rejected. |
| 6 | **Human sign-off** | Nothing is final until a person approves; overrides need a written reason. |

Every step is stored as a **trace** (thought, tool, arguments, result, tokens, latency) and shown on
the app's *Agent traces* page.

### The LLM agent on real breaks

Same 20 breaking figures (Aug–Oct 2026), same tools, same verifier. The model is
**Qwen2.5-3B-Instruct**, an open-weights model run locally on 2 CPU cores: no API key, no cost.

| Investigator | Breaks explained | Proposals rejected by the verifier | Wrong-figure proposals | Tokens |
|---|---|---|---|---|
| Playbook (hand-written list of causes) | **4 of 20** | 4 of 8 | 0 | – |
| LLM agent, every check offered | 0 of 20 | 16 of 16 | 13 | 63,630 |
| LLM agent, scoped to the figure + verifier feedback | 2 of 20 | 4 of 6 | **0** | 22,048 |

**What this shows:** left alone, the small model proposed plausible but wrong causes, and the
verifier caught **every one**. Limiting it to checks that belong to the broken figure, and feeding
the verifier's verdict back so it can revise, removed the wrong-figure proposals and cut tokens by
65%. It still trails the hand-written playbook, which is reported as it is. A stronger model plugs
in with one setting (`--provider anthropic|openai|local`).

### Can its confidence be trusted?

The column-mapping agent hands low-confidence columns to a person. The threshold is **chosen on
development seeds and reported once on held-out test seeds**, so it isn't tuned to the data it is
scored on: 54.2% of columns are accepted automatically at 99.3% accuracy. Isotonic calibration
cuts the calibration error from 0.178 to 0.025, so the threshold reads as a real probability.

### Evals as tests

CI runs the evaluation suite on every push and **fails the build if any agent's score drops**
below [`results/eval_baseline.json`](results/eval_baseline.json) (`scripts/eval_gate.py`). The
environment (`reset` / `step`, seeded error injection, deterministic rewards) is documented in
[`docs/environment.md`](docs/environment.md), ready to plug into an RL training loop.

## Quick start

Needs Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/). Works on Windows, macOS and Linux.
Everything below runs offline on the small committed sample: no database, API key or download.

```bash
git clone https://github.com/Kingdarklord15/taperecon.git
cd taperecon
uv sync --all-groups
uv run uvicorn taperecon.api.app:app        # open http://localhost:8000
```

New to the code? [`docs/START_HERE.md`](docs/START_HERE.md) says what to read first and which tools
you can ignore.

Other useful commands:

```bash
uv run pytest                               # 182 tests (the Postgres one is skipped without a database)
uv run python scripts/run_all.py            # whole pipeline on the sample, about 3 s
uv run python scripts/eval_gate.py          # the CI evaluation gate
```

<details>
<summary><b>Run on the full real data (about 950 MB from SEC EDGAR, cached)</b></summary>

Copy `.env.example` to `.env` and set `SEC_USER_AGENT="Your Name your@email"` (required by the SEC).

```bash
uv run python scripts/fetch_edgar.py --cik 0002063979 --latest-paired 3
uv run python scripts/fetch_edgar.py --cik 0002063979 --start 2025-03-01 --end 2025-03-31 --no-prospectus
uv run python scripts/run_all.py --full     # every step, about a minute on 2 cores
uv run python scripts/run_pipeline.py run --deal carmax-2025-2 --period 2026-10-31   # pauses for your review
```

Optional, to keep a copy of the loans in Postgres:

```bash
docker compose up -d db
uv run alembic upgrade head
uv run python scripts/run_all.py --full --db
```
</details>

<details>
<summary><b>Run the LLM agent yourself for free (Ollama)</b></summary>

Install [Ollama](https://ollama.com), then:

```bash
ollama pull qwen2.5:3b
uv run python scripts/investigate.py --deal carmax-2025-2 --agent llm --provider local --model qwen2.5:3b --max-steps 4
uv run python scripts/compare_investigators.py
uv run python scripts/build_demo_bundle.py   # shows the run in the app
```
</details>

## A tour of the app

| | |
|---|---|
| **Tie-out vs servicer:** our figure next to the servicer's, with a link to the exact source line. ![Tie-out](docs/img/recon.png) | **Break investigation:** each cause, and how much of the gap it closes in each month. ![Breaks](docs/img/breaks.png) |
| **Agent traces:** every step the agent took, and how the verifier judged it. ![Agent traces](docs/img/agents.png) | **Calibration and eval gate:** when the agent should defer to a person. ![Calibration](docs/img/trust.png) |
| **Deal rules:** rules read from the prospectus, each with its quote and page. ![Rules](docs/img/rules.png) | **Run and approve:** a live run that pauses for your decision. ![Review](docs/img/review.png) |

## Repository layout

```
taperecon/
  ingest/      read the SEC XML, data-quality checks, column mapping, calibration
  analytics/   pool figures as small, tested pure functions
  reports/     servicer-report parser, line labels, Excel/PDF pack
  rules/       prospectus retrieval, rule language, extractor, rule engine
  recon/       tie-out, investigation tools, playbook and LLM investigators
  agents/      LangGraph pipeline with the human-review pause
  llm/         provider-agnostic client, versioned prompts, FakeLLM for tests
  audit/       append-only, hash-chained audit log
  env/         gym-style environment: error injection, tasks, verifiers
  api/         FastAPI backend and the web app
scripts/       one script per step, plus run_all.py and eval_gate.py
results/       generated evaluation results (the only source of README numbers)
docs/          architecture, data dictionary, decisions, learning notes, reports
tests/         unit and integration tests
```

**Stack:** Python 3.12, LangGraph, Pydantic v2, Pandera, pandas + PyArrow, lxml, rank-bm25,
FastAPI, PostgreSQL (SQLAlchemy 2 + Alembic), llama.cpp / Ollama for local models,
pytest, ruff, mypy (strict), GitHub Actions, Docker.

## Limitations

- **One trust, one servicer.** The certificate parser uses a label map for CarMax's format. A second servicer is the next step.
- **Some breaks are still unexplained:** pool balance ($645–$1,230 on about $700M), principal (about ±$8k), interest (about −1%), the 31–60 day delinquency bucket and losses. Findings so far are in [`docs/open_questions.md`](docs/open_questions.md).
- **Only a small local model was run.** No frontier model was used (no API key, no spend). The other LLM paths (report labels, rule extraction, column mapping) are tested with a fake model only.
- **The rule gold set is a draft.** Quotes are machine-verified against the prospectus, but the set still needs a human review.
- **Planted errors are synthetic.** They are realistic, but generated.
- **No public demo URL yet.** A Docker image and a Render blueprint are ready to deploy.

**Scope:** this uses public consumer auto-loan securitisation data. Middle-market private credit
tapes are not public, but the workflow (read, validate, compute, apply rules, reconcile, sign off)
is the same.

## Further reading

- [`docs/START_HERE.md`](docs/START_HERE.md): reading order, the tools and common problems
- [`docs/notes/applied_ai.md`](docs/notes/applied_ai.md): the AI reliability design, with interview questions and answers
- [`docs/notes/`](docs/notes/): one learning note per milestone (M0–M8)
- [`docs/notes/improvements.md`](docs/notes/improvements.md): the project review: bugs found, speed before and after
- [`docs/data_dictionary.md`](docs/data_dictionary.md): every field, sourced from the SEC specification
- [`docs/open_questions.md`](docs/open_questions.md): unresolved breaks and what was tested
- [`PROGRESS.md`](PROGRESS.md): build log with every milestone
