# ADR 0008 - Orchestration, human review and audit log

Status: accepted (2026-12-07)

## Decisions
- **LangGraph `StateGraph`** with explicit nodes and conditional edges (invalid LLM labels -> curated
  fallback; no breaks -> skip investigation; review outcome -> export / re-investigate / re-ask).
  State is JSON-only (Pydantic `model_dump(mode="json")`), so it checkpoints cleanly.
- **Human review = LangGraph `interrupt`** with a **SQLite checkpointer** (`data/runs/checkpoints.sqlite`),
  so `run` and `resume` can be separate processes (CLI today, API in M8). Override and send-back require
  a comment. Invalid review input is **logged and re-asked** (route back to `human_review`), never raised:
  raising inside an interrupted node leaves the bad resume value in the checkpoint and wedges the thread
  (found while testing).
- **Audit log**: append-only and **hash-chained** (each event commits to the previous hash).
  Postgres table `audit_log` with a trigger rejecting UPDATE/DELETE (migration 0002); a JSONL backend
  with the same interface for offline runs/tests. Events record actor, step, model, prompt hash,
  input/output hashes, rule-set version and payload.
- **Investigator**: hypotheses must bind to a deterministic `Check`; "verified" means the check passed
  in every period of the break. Read-only, schema-validated tools with a per-break call budget
  (rejected calls count). Deterministic playbook baseline + LLM tool-calling agent.
- **Pack export**: Excel (openpyxl) + PDF (fpdf2) generated from pipeline state only.

## Alternatives considered
Airflow/Prefect (too heavy for one monthly DAG with a human pause); raising on bad review input
(wedges the thread); a mutable audit table (fails the audit requirement).
