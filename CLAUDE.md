Project Brief: TapeRecon — an Agentic Loan Tape Reconciliation System

Paste this whole file as your first message to Claude, or save it as CLAUDE.md in the project root so it is read in every session.

0. Who I am and how I want you to work with me

I am Keshav, a 3rd-year B.Tech student at IIT Roorkee. I know Python, FastAPI, React/Next.js, PostgreSQL, LangChain/LangGraph basics, RAG (I built a hybrid dense + BM25 retrieval system with citation grounding), and classical ML. I am building this project to (1) get an internship at agentic-AI startups in private credit operations, such as Elimentary (YC F26), and (2) learn deeply. I will be interviewed on every line of this code, so I must understand all of it.

Rules for how you work with me:

Work milestone by milestone (Section 9). Do not jump ahead. At the start of each milestone, give me a short plan (files, functions, decisions) and wait for my "go".
Explain as you build. After each milestone, write a short docs/notes/MX.md explaining what was built, why each design choice was made, the alternatives, and 3–5 interview questions I should be able to answer about it, with answers.
Let me write some parts. For each milestone, mark 1–2 small, well-scoped functions as # TODO(keshav) with a docstring and tests, and let me implement them. Review my code honestly afterwards.
Ask before big decisions (new dependency, schema change, changing the architecture). For small decisions, pick the sensible default and tell me.
Never invent data or numbers. If you don't know an SEC field name, a filing structure or a figure, look it up in the actual files or official SEC documentation, or ask me. Every metric in the README must be produced by a script in the repo.
Commit after every working step with clear conventional commit messages (feat:, fix:, test:, docs:). Keep main green.
Be direct. If my idea is bad, say so and explain why.
1. The business problem (understand this first)

Private credit / structured credit back offices spend huge manual effort every month on:

Cracking loan tapes: taking a messy loan-level file from a servicer (every loan with balance, rate, status, delinquency…), cleaning it, standardizing it and validating it.
Recomputing pool metrics: total balance, delinquency buckets (30/60/90/120+ days), charge-offs, prepayments, weighted average coupon (WAC) and remaining term (WAM), concentration by state, obligor and so on.
Checking eligibility and concentration rules defined in legal deal documents (prospectus, indenture, credit agreement).
Reconciling their own numbers against the servicer's monthly report and investigating every "break" (mismatch).
Keeping an audit trail so every number traces back to a source row, page or cell, with a human approving the final result.

Startups like Elimentary, Levocred, Ellis and Zarna build AI agents for exactly this. My goal is a credible, working, honest demo of one of these workflows on real public data, plus a rigorous evaluation of how well it works.

Core design principle (non-negotiable):

LLMs read and interpret; deterministic code computes. The LLM may map columns, extract rules from legal text and extract figures from reports, but every number in the final output is computed by tested Python code, and every LLM output is validated against a schema and cited to its source. Finance cannot trust an LLM to do arithmetic.

2. The data (all real and public, from SEC EDGAR)

US public auto-loan securitizations must file loan-level data every month under Regulation AB II.

For one auto ABS trust (start with one, e.g. a CarMax Auto Owner Trust or Ally Auto Receivables Trust deal; pick one with clean filings), we need:

Source	EDGAR form	What it contains	Our use
Loan tape	Form ABS-EE, exhibit EX-102 (Asset Data File, XML, Schedule AL)	One record per loan per reporting period	Ground-truth loan data
Asset-related doc	ABS-EE exhibit EX-103	Explanatory notes on the asset data	Context for field meanings
Servicer report	Form 10-D (the monthly distribution/servicer report is usually attached as an EX-99 exhibit)	Reported pool balance, collections, delinquencies, losses, note balances	What we reconcile against
Deal rules	Prospectus (424B-type filing) and transaction agreements	Eligibility criteria, pool composition, concentration limits, delinquency/loss triggers	Rules the agent extracts and applies

Data acquisition requirements:

Write scripts/fetch_edgar.py that downloads these filings for a given trust CIK and date range.
Follow SEC EDGAR's fair-access policy: send a User-Agent header with a name and contact email (read from .env), stay under the SEC's request-rate limit (≤10 requests/second; use far less), cache everything locally in data/raw/, and never re-download what is cached.
If downloading isn't possible in your environment, tell me exactly which files to download manually and where to put them.
Do not hardcode Schedule AL field names from memory. Read them from the actual XML and the SEC's official technical specification / XSD for ABS-EE auto loans, and build the field dictionary from that. Record the source of each field definition in docs/data_dictionary.md.
Start with 3 consecutive months for one trust. Scale later.
Large raw files go in .gitignore. Commit a tiny sample (e.g. 200 loans) to data/sample/ so tests and the demo run without downloading.

Honest scope statement (must appear in the README): this uses public consumer auto ABS data. Middle-market private credit tapes are not public, but the workflow (crack → validate → compute → apply rules → reconcile → human review) is the same.

3. What the system does (end-to-end)
 ABS-EE XML ─┐
             ├─► [1 Tape Cracker] ─► clean loan table (Parquet + Postgres)
 messy CSV ──┘          │
 (synthetic)            ▼
               [2 Pool Analytics]  (deterministic metrics)
                        │
 10-D report ─► [3 Report Extractor] (LLM + validation, cited)
                        │
 Prospectus ──► [4 Rule Extractor]  (RAG + LLM → typed rules, cited)
                        │
                        ▼
               [5 Rule Engine + Reconciler]  (deterministic)
                        │
                        ▼
               [6 Break Investigator Agent]  (LLM explains likely causes,
                        │                    drills into loan rows)
                        ▼
               [7 Human Review + Audit Log]  → approved monthly report

Orchestrated with LangGraph: typed state, explicit nodes, conditional edges, retries on validation failure, and an interrupt for human approval.

4. Components in detail
4.1 Tape Cracker
Parse the EX-102 XML (stream it with lxml.iterparse, because files can be large) into a typed DataFrame, then store it as Parquet and in Postgres.
Canonical schema (taperecon/schema/loan.py): Pydantic model / Pandera schema with types, units, allowed codes and nullability. Map SEC codes (e.g. payment status, delinquency) to readable enums using the official code lists.
Data quality report: nulls, out-of-range values, duplicate loan IDs, balance identities (e.g. beginning balance − principal paid − charge-offs ≈ ending balance, within tolerance), and loans that disappear between months without a payoff or charge-off code.
Messy-tape mode (to show off the agentic part): taperecon/synth/messify.py turns a clean tape into a realistic "servicer CSV": renamed or abbreviated columns, mixed date formats, currency strings like "$1,234.50", percents as "5.2%" vs 0.052, extra junk columns, split or merged fields. Then a Column Mapping Agent (LLM) proposes a mapping from messy columns to the canonical schema, with a confidence score and a reason for each. Code validates the mapping by checking type parse rates and value-distribution fingerprints against expected ranges. Low-confidence mappings go to the human.
4.2 Pool Analytics (pure Python, fully unit-tested)

For each reporting period compute: loan count, beginning and ending pool balance, scheduled and unscheduled principal, interest collected, delinquency buckets by count and balance, charge-offs / net losses, recoveries, WAC, WAM / weighted average remaining term, top-N obligor and state concentrations, and any other metric present in the servicer report. Every metric is a small named function with a docstring giving its formula and a test with hand-computed expected values.

4.3 Servicer Report Extractor
Parse the 10-D servicer report (often HTML tables, sometimes PDF). Prefer deterministic table parsing (pandas.read_html, BeautifulSoup) first, and use the LLM only to label which reported line corresponds to which canonical metric.
Output: ReportedFigure(metric, value, period, source_file, location, raw_text). Validate with Pydantic. Each figure must trace back to its exact table/row/cell or page.
4.4 Rule Extractor (RAG over the prospectus)
Chunk the prospectus by section, keeping page or section anchors. Use hybrid retrieval (dense + BM25 + RRF; reuse ideas from my Carter project).
The LLM extracts rules into a typed rule DSL, for example:
python
class Rule(BaseModel):
    rule_id: str
    kind: Literal["eligibility", "concentration", "trigger"]
    description: str
    field: str                 # canonical field
    operator: Literal["<=", ">=", "<", ">", "==", "in", "not_in", "between"]
    threshold: float | str | list
    basis: Literal["per_loan", "pool_pct_balance", "pool_pct_count"]
    citation: Citation         # file, page/section, exact quoted span
    confidence: float
Every rule must quote its source span, and a validator checks that the quoted text actually exists in the document (anti-hallucination check). Rules that can't be expressed in the DSL are kept as unstructured and flagged for a human. Don't force them.
Rule extraction is cached and versioned, and a human can approve or edit rules in the UI before they are applied.
4.5 Rule Engine + Reconciler (deterministic)
Apply the approved rules to the tape: per-loan pass/fail with reasons, pool-level concentration checks and trigger tests.
Reconcile our computed metrics against the ReportedFigures with configurable tolerances (absolute and relative). Output Break(metric, ours, reported, diff, diff_pct, severity, evidence).
4.6 Break Investigator Agent

For each break, an agent with read-only tools investigates likely causes:

query_loans(filter) (safe, parameterized; no raw SQL from the LLM), compare_periods(metric), get_report_cell(id), get_rule(rule_id), loan_history(loan_id).
It produces a hypothesis ("difference of $X equals the balance of 3 loans marked charged-off in the tape but still counted in the servicer's pool balance"), verifies it with a deterministic check, and reports verified: true/false. Unverified hypotheses are clearly labeled as such.
Cap its tool calls and cost per break, and log every call.
4.7 Human Review + Audit Log
A LangGraph interrupt before finalizing. The reviewer can approve, override with a mandatory comment, or send back.
An append-only audit log table records every agent step, tool call, model, prompt hash, input/output hash, rule version, reviewer action and timestamp.
Export the monthly reconciliation pack as Excel and PDF: summary, metrics, rules, breaks, investigations, approvals.
5. Evaluation harness + RL environment (this is what makes the project stand out)

Build taperecon/env/ as a gym-style environment for LLM agents, plus an offline eval suite.

Corruptor (env/corrupt.py): takes a clean real tape and injects labeled, realistic errors with a seed, e.g.
a status flip (delinquent → current), a balance typo (digit transposition), a duplicate loan row, a missing loan, a wrong date format, a charge-off not removed from the balance, a rate entered as a percent instead of a decimal, a column rename (for the mapping task), or a servicer-report figure off by the balance of N loans. Each injection writes a ground-truth label: {error_id, type, loan_ids, field, original, corrupted}.
Tasks: column_mapping, error_detection, rule_extraction (against a small hand-labeled gold set of rules that I verify myself), reconciliation_root_cause.
Environment API: reset(task, seed) -> observation, step(action) -> observation, reward, done, info, with the same tools as the agent.
Verifier / reward: deterministic scoring, e.g. precision/recall/F1 on detected errors, exact-match accuracy on column mappings, rule-level match on field + operator + threshold, root-cause match, with penalties for hallucinated loan IDs or uncited claims, and an efficiency term (tool calls and tokens).
Leaderboard: scripts/run_eval.py runs N seeds × tasks for several configurations (different models, with/without retrieval, with/without the verification step) and writes results/leaderboard.md. The README metrics come only from this file.
Make the reward function and task definitions clear enough that someone could plug the environment into an RL training loop later. Document this in docs/environment.md.
6. Tech stack
Python 3.11+, managed with uv (or poetry if uv is unavailable)
LangGraph for orchestration, Pydantic v2 for every LLM I/O schema, Pandera for DataFrame validation
LLM provider behind a thin interface (taperecon/llm/client.py) supporting Anthropic and OpenAI through .env, plus a FakeLLM for deterministic tests. Use structured outputs / tool calling, never free-text parsing with regex.
pandas / polars + pyarrow, lxml
Retrieval: sentence-transformers + rank-bm25 (or reuse my Carter components), FAISS or pgvector
FastAPI backend, PostgreSQL (SQLAlchemy 2 + Alembic migrations)
Frontend: Next.js + TypeScript + Tailwind (or Streamlit for a first version if it's much faster; ask me). Pages: Upload/Select deal, Tape Quality, Metrics, Rules (approve/edit), Breaks & Investigations, Review & Approve, Audit Log, Eval Leaderboard
Docker Compose (api, db, frontend), pytest + coverage, ruff + mypy, pre-commit, GitHub Actions CI
Observability: structured logging, per-run token and cost tracking (optionally LangSmith or Langfuse)
7. Repository structure (starting point; propose changes if needed)
taperecon/
├── CLAUDE.md                  # this brief
├── README.md
├── docker-compose.yml
├── pyproject.toml
├── .env.example               # SEC_USER_AGENT, LLM keys, DB URL
├── data/
│   ├── raw/                   # gitignored EDGAR downloads
│   ├── processed/             # gitignored parquet
│   └── sample/                # small committed sample
├── scripts/
│   ├── fetch_edgar.py
│   ├── build_sample.py
│   └── run_eval.py
├── taperecon/
│   ├── schema/                # canonical loan schema, metrics, rules, breaks
│   ├── ingest/                # XML cracker, CSV loader, column mapper
│   ├── synth/                 # messify
│   ├── analytics/             # pool metrics (pure functions)
│   ├── reports/               # 10-D servicer report extraction
│   ├── rules/                 # prospectus RAG, rule DSL, extractor, engine
│   ├── recon/                 # reconciler, break investigator tools
│   ├── agents/                # LangGraph graph, nodes, state
│   ├── llm/                   # client, prompts (versioned), FakeLLM
│   ├── audit/                 # audit log
│   ├── env/                   # RL environment, corruptor, tasks, verifiers
│   └── api/                   # FastAPI routers
├── frontend/
├── tests/                     # unit + integration + golden tests
├── results/                   # leaderboard.md, eval JSON
└── docs/
    ├── architecture.md        # with a Mermaid diagram
    ├── data_dictionary.md
    ├── environment.md
    ├── decisions/             # short ADRs
    └── notes/                 # M0.md, M1.md … (learning notes for me)
8. Quality bar
Pool analytics and rule engine: ≥90% test coverage, with hand-computed expected values.
Every LLM call: a versioned prompt in llm/prompts/, a Pydantic output schema, retry-on-validation-failure (max 2), and a FakeLLM-backed test.
No secrets in git; .env.example only.
Type-checked (mypy) and linted (ruff); CI runs tests on every push.
Deterministic runs given a seed.
The README contains: a problem statement in plain English, an architecture diagram, a GIF/screenshots, a live demo link, setup in under 5 commands, eval results table (from results/leaderboard.md), limitations and the honest scope statement, and a future-work section.
9. Milestones (do them in order; each ends with passing tests, a commit, and docs/notes/MX.md)

M0 — Setup + data (day 1–2) Repo scaffold, tooling, CI, Docker Compose with Postgres. Pick the trust together with me. fetch_edgar.py downloads 3 months of ABS-EE, the matching 10-Ds and the prospectus. Build data/sample/. Done when: raw files are cached, the sample is committed, and CI is green.

M1 — Tape Cracker + data quality (day 3–4) XML → canonical schema → Parquet/Postgres. Data dictionary from official sources. Data quality report (HTML/Markdown). Done when: all 3 months load, schema validation passes, and the DQ report shows real findings.

M2 — Pool Analytics (day 5) All metrics in 4.2 with formulas and tests. Done when: metrics are computed for 3 periods, and tests use hand-checked numbers.

M3 — Servicer report extraction + first reconciliation (day 6–7) 10-D parsing, metric labeling, reconciler with tolerances. Done when: a reconciliation table for 3 months exists, every reported figure is cited, and real breaks (if any) are listed honestly.

M4 — Rule extraction + rule engine (day 8–10) Prospectus RAG, rule DSL, quote-verification, a hand-labeled gold set (~15–25 rules I verify), and engine application. Done when: rule extraction precision/recall against the gold set is reported, and the engine gives per-loan reasons.

M5 — LangGraph orchestration + Break Investigator + human review + audit log (day 11–13) Done when: one command runs the full pipeline for a period, pauses for approval, resumes, and exports the reconciliation pack; the audit log is complete.

M6 — Messy tape + Column Mapping Agent (day 14) Done when: the mapping accuracy on messified tapes is measured across seeds.

M7 — RL environment + eval harness + leaderboard (day 15–17) Corruptor, tasks, verifiers, rewards, run_eval.py, and the leaderboard comparing at least 2 models and 2 ablations. Done when: results/leaderboard.md is generated by script and reproducible from a seed.

M8 — API + frontend + deploy + docs + demo (day 18–21) FastAPI endpoints, UI pages, deploy (e.g. Render/Railway + Vercel, or one VM with Compose), README, architecture doc, and a 2-minute demo script for a Loom video showing: messy tape in → mapped → metrics → rules with citations → breaks investigated → human approves → audit pack exported → eval leaderboard. Done when: a stranger can open the live link and understand the project in 2 minutes.

10. Things to avoid
No LLM arithmetic in final numbers. No raw LLM-generated SQL.
No made-up SEC field names, codes, metrics or results.
No confidential or non-public data. No copyrighted material beyond the SEC filings themselves (which are public records).
Don't over-engineer early (no Kubernetes, no microservices). A clean monolith plus a worker is enough.
Don't build 15 half-finished features. Depth, correctness and measured results beat breadth.
11. Final deliverables
Public GitHub repo with green CI
Live demo link
results/leaderboard.md with real eval numbers
2-minute demo video script
3–4 resume bullets (written at the end, using only verified numbers from the repo)
A short 5-line cold email to a founder at a private-credit AI startup describing the project, with the demo link

Start with M0: tell me your plan for the scaffold and how we'll pick the trust, then wait for my go.