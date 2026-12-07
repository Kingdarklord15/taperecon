"""Run the full monthly pipeline for one period; it pauses for human review.

    uv run python scripts/run_pipeline.py run --deal carmax-2025-2 --period 2026-10-31 [--sample]
    uv run python scripts/run_pipeline.py resume --thread <run_id> --action approve --reviewer Keshav
    uv run python scripts/run_pipeline.py resume --thread <run_id> --action override --reviewer Keshav --comment "..."
    uv run python scripts/run_pipeline.py resume --thread <run_id> --action send_back --reviewer Keshav --comment "..."

State is checkpointed in data/runs/checkpoints.sqlite; the audit log goes to Postgres when
reachable (--audit pg) or to data/runs/audit/<run_id>.jsonl (--audit jsonl, default).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from taperecon.agents.graph import Pipeline, new_run
from taperecon.audit.log import AuditLog, JsonlAuditLog, PostgresAuditLog, verify_chain
from taperecon.config import Settings

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"


def make_audit(kind: str) -> AuditLog:
    return (
        PostgresAuditLog(Settings().database_url) if kind == "pg" else JsonlAuditLog(RUNS / "audit")
    )


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--deal", required=True)
    r.add_argument("--period", required=True)
    r.add_argument("--sample", action="store_true")
    r.add_argument("--labeler", choices=["curated", "llm"], default="curated")
    r.add_argument("--investigator", choices=["playbook", "llm"], default="playbook")
    r.add_argument("--provider", default="anthropic")
    r.add_argument("--model", default="")
    r.add_argument("--audit", choices=["jsonl", "pg"], default="jsonl")
    s = sub.add_parser("resume")
    s.add_argument("--thread", required=True)
    s.add_argument("--action", choices=["approve", "override", "send_back"], required=True)
    s.add_argument("--reviewer", required=True)
    s.add_argument("--comment", default="")
    s.add_argument("--audit", choices=["jsonl", "pg"], default="jsonl")
    a = p.parse_args()

    RUNS.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(RUNS / "checkpoints.sqlite", check_same_thread=False)
    llm = None
    if a.cmd == "run" and "llm" in (a.labeler, a.investigator):
        from taperecon.llm.client import make_client

        llm = make_client(a.provider, a.model)
    pipe = Pipeline(make_audit(a.audit), llm)
    graph = pipe.build(SqliteSaver(conn))
    if a.cmd == "run":
        run_id, state = new_run(a.deal, a.period, a.sample, a.labeler, a.investigator)
        cfg = {"configurable": {"thread_id": run_id}}
        out = graph.invoke(state, cfg)
    else:
        run_id = a.thread
        cfg = {"configurable": {"thread_id": run_id}}
        out = graph.invoke(
            Command(resume={"action": a.action, "reviewer": a.reviewer, "comment": a.comment}), cfg
        )
    if "__interrupt__" in out:
        payload = out["__interrupt__"][0].value
        print(json.dumps(payload, indent=1))
        print(
            f"\nPAUSED for review. Resume with:\n  uv run python scripts/run_pipeline.py resume --thread {run_id} --action approve --reviewer <name>"
        )
    else:
        print(f"status: {out.get('status')}")
        print(json.dumps(out.get("exports", {}), indent=1))
        events = pipe.audit.events(run_id)
        print(f"audit events: {len(events)}; chain problems: {verify_chain(events)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
