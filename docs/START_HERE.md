# Start here

A short map of the project: what to run, what to read first, and which tools you can ignore.

## Run it
You need Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/). No database, API key or download.

```bash
uv sync --all-groups
uv run python scripts/run_all.py            # the whole check on the 203-loan sample
uv run uvicorn taperecon.api.app:app        # the web app: http://localhost:8000
uv run pytest                               # the tests
```

## Read the code in this order
Each file builds on the one before it.

| # | File | The question it answers |
|---|---|---|
| 1 | `taperecon/analytics/metrics.py` | How is each pool figure computed? Small functions; the docstring is the formula. |
| 2 | `taperecon/reports/servicer.py` | How do we read the servicer's numbers, with the exact line they came from? |
| 3 | `taperecon/recon/reconcile.py` | When do two numbers "match"? |
| 4 | `taperecon/recon/tools.py`, then `investigator.py` | Why do they differ, and how does code check the explanation? |
| 5 | `taperecon/agents/graph.py` | How do the steps run in order and pause for a person? |
| 6 | `taperecon/api/app.py` | How does the web app get its data? |
| 7 | `taperecon/ingest/xml_cracker.py` | How does a 240 MB file load without filling memory? |
| 8 | `taperecon/env/environment.py` | How is an agent scored? |

Every file has a test with the same topic in `tests/`. Reading the test first is often easier.

## The tools, and which ones you need

| Tool | What it does here | Needed? |
|---|---|---|
| pandas + PyArrow | Tables. Arrow keeps money as exact decimals. | Yes |
| Pydantic | Checks the shape of data, above all what an AI model returns. | Yes |
| FastAPI | The web API. The pages are plain HTML, CSS and JavaScript with no build step. | Yes |
| LangGraph | Runs the steps, pauses for the reviewer and resumes later. | Yes |
| lxml | Reads the SEC's XML and HTML files. | Yes |
| scikit-learn, rank-bm25 | Search the prospectus for rules. | Yes |
| SQLite, Parquet | Files on disk. Nothing to install or start. | Yes |
| PostgreSQL, Alembic | A database copy of the loans and the audit log. | Optional: `--db`, `--audit pg` |
| Docker | Starts Postgres, or packages the app for deployment. | Optional |
| Ollama, Anthropic, OpenAI | A real AI model for the agent. Without one, the fixed playbook runs. | Optional |

## If something goes wrong

| You see | Do this |
|---|---|
| `no processed tapes` | Run `uv run python scripts/run_all.py` first. |
| The computer slows down during `run_eval.py` | Use fewer processes: `--workers 1`. Each needs about 750 MB on the full data. |
| `SEC_USER_AGENT` error | Only downloads need it. Put your name and email in `.env`. |
| One test is skipped | That's the Postgres test. It runs when the database is up. |
