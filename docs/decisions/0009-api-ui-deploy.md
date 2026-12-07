# ADR 0009 - API, UI and deployment

Status: accepted (2026-12-07)

## Context
M8 needs an API, a UI with 8 pages and a live demo link. The brief prefers Next.js + TS + Tailwind
"or Streamlit if much faster". Constraints: no paid services, no deploy credentials in the build
environment, and real results must be visible without the ~950 MB of raw EDGAR files.

## Decisions
- **FastAPI** (`taperecon/api/app.py`). Read endpoints serve `demo/bundle/<deal>/` - the real
  full-data outputs of the scripts (160 kB, committed, rebuilt by `scripts/build_demo_bundle.py`).
  `/api/runs` executes the *actual* LangGraph pipeline on the committed sample, so the demo can
  run -> pause -> review -> export live.
- **UI: one static page served by FastAPI** (vanilla JS + CSS, no build step) instead of Next.js.
  One container, one URL, nothing to keep in sync; every page is a thin view over a JSON endpoint,
  so moving to Next.js later is mechanical. Streamlit was rejected because the review flow needs
  real request/response semantics (pause/resume across requests) that Streamlit's rerun model obscures.
- **Deploy target: one Docker container** (Render blueprint `render.yaml`, free web service; any VM
  with `docker compose up` also works). No DB needed for the demo (audit JSONL + SQLite checkpoints);
  Postgres is used when `docker compose` provides it.
- The image is ~2.1 GB (pandas, scikit-learn, scipy, LangGraph); acceptable for Render/Fly, too big
  for serverless. A slimmer "serve-only" image is future work.

## Not done (blocked on credentials)
The live deploy needs Keshav's Render (or Railway/Fly) account; steps in `docs/TODO_FOR_KESHAV.md`.
The image was built and smoke-tested locally (health check + a live run that pauses with an intact
audit chain).
