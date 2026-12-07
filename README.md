# TapeRecon

An agentic loan-tape reconciliation system built on real, public SEC Regulation AB II
filings. It cracks a monthly loan-level tape, recomputes pool metrics with tested
deterministic code, extracts deal rules from the prospectus with cited LLM output, reconciles
against the servicer's monthly report, investigates breaks, and keeps an audit trail for
human approval.

> **Status:** under construction. See [PROGRESS.md](PROGRESS.md) for the current milestone.
> Metrics will appear here only once produced by scripts in this repo.

**Core principle:** LLMs read and interpret; deterministic code computes. Every number in the
output is computed by tested Python, and every LLM output is schema-validated and cited.

## Data
CarMax Auto Owner Trust 2025-2 (SEC CIK 0002063979), reporting periods Aug–Oct 2026:

| Source | EDGAR form / exhibit |
|---|---|
| Loan tape (79,102 loans in the Oct-2026 file) | ABS-EE, EX-102 (Schedule AL XML) |
| Notes on the tape | ABS-EE, EX-103 |
| Monthly servicer's certificate | 10-D, EX-99.1 |
| Prospectus | 424B5 |

Why this trust: [docs/decisions/0001-trust-selection.md](docs/decisions/0001-trust-selection.md).

## Quick start
```bash
uv sync --all-groups
cp .env.example .env   # set SEC_USER_AGENT="Your Name you@example.com"
uv run pytest           # runs offline against the committed sample
uv run python scripts/fetch_edgar.py --cik 0002063979 --latest-paired 3   # ~700 MB
uv run python scripts/build_sample.py --cik 0002063979 --name carmax-2025-2
```

## Honest scope statement
This uses public consumer auto ABS data. Middle-market private credit tapes are not public,
but the workflow (crack → validate → compute → apply rules → reconcile → human review) is the
same.
