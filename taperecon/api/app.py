"""FastAPI backend.

Read endpoints serve the real, script-generated results from ``demo/bundle/<deal>/``
(full-data numbers). The ``/runs`` endpoints execute the actual LangGraph pipeline on the
committed sample (so a deployed demo can run, pause for review and resume live), with the
audit log in JSONL and checkpoints in SQLite under ``data/runs/``.

    uv run uvicorn taperecon.api.app:app --reload
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi import Path as PathParam
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from taperecon.audit.log import JsonlAuditLog, verify_chain
from taperecon.deals import DEALS

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "demo" / "bundle"
STATIC = Path(__file__).with_name("static")
RUNS = ROOT / "data" / "runs"

app = FastAPI(
    title="TapeRecon",
    version="0.1.0",
    description="Agentic loan-tape reconciliation on public SEC Reg AB II data.",
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@cache
def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _bundle(deal: str, name: str) -> Any:
    """Bundle files are immutable at runtime, so each is parsed once and served from memory."""
    p = BUNDLE / deal / name
    if deal not in DEALS or not p.exists():
        raise HTTPException(404, f"no {name} for deal {deal}")
    return _read_json(p)


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/deals")
def deals() -> list[dict[str, Any]]:
    return [_bundle(d, "deal.json") for d in DEALS if (BUNDLE / d / "deal.json").exists()]


@app.get("/api/deals/{deal}/dq")
def dq(deal: str) -> Any:
    return _bundle(deal, "dq_report.json")


@app.get("/api/deals/{deal}/metrics")
def metrics(deal: str) -> Any:
    return _bundle(deal, "metrics.json")


@app.get("/api/deals/{deal}/recon")
def recon(deal: str) -> Any:
    return _bundle(deal, "recon.json")


@app.get("/api/deals/{deal}/investigations")
def investigations(deal: str, agent: str = "playbook") -> Any:
    """Break investigations. ``agent=llm`` returns the LLM agent's run (404 if none was run)."""
    if agent not in ("playbook", "llm"):
        raise HTTPException(400, "agent must be 'playbook' or 'llm'")
    return _bundle(
        deal, "investigations.json" if agent == "playbook" else "investigations_llm.json"
    )


@app.get("/api/deals/{deal}/calibration")
def calibration(deal: str) -> Any:
    return _bundle(deal, "calibration.json")


@app.get("/api/deals/{deal}/investigator-ablation")
def investigator_ablation(deal: str) -> Any:
    return _bundle(deal, "investigator_ablation.json")


@app.get("/api/eval-gate")
def eval_gate() -> Any:
    return _bundle(next(iter(DEALS)), "eval_baseline.json")


@app.get("/api/deals/{deal}/rules")
def rules(deal: str) -> dict[str, Any]:
    gold_path = ROOT / "docs" / "gold" / f"rules_{deal}.json"
    if not gold_path.exists():
        raise HTTPException(404, "no rule set")
    meta = json.loads(gold_path.read_text(encoding="utf-8"))
    from taperecon.rules.registry import load_gold

    gold = load_gold(gold_path)
    approved_path = ROOT / "data" / "rules" / deal / "approved.json"
    approved = (
        json.loads(approved_path.read_text(encoding="utf-8")) if approved_path.exists() else None
    )
    return {
        "status": meta["status"],
        "verified_by": meta["verified_by"],
        "approved": approved,
        "rules": [r.model_dump(mode="json") for r in gold.rules],
        "unstructured": [u.model_dump(mode="json") for u in gold.unstructured],
        "results": _bundle(deal, "rule_results.json"),
        "extraction_eval": _bundle(deal, "rule_extraction.json"),
    }


@app.get("/api/deals/{deal}/audit/demo")
def demo_audit(deal: str) -> dict[str, Any]:
    p = BUNDLE / deal / "demo_audit.jsonl"
    if not p.exists():
        raise HTTPException(404, "no demo audit")
    from taperecon.audit.log import AuditEvent

    events = [
        AuditEvent.model_validate_json(x)
        for x in p.read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    return {
        "events": [e.model_dump(mode="json") for e in events],
        "chain_problems": verify_chain(events),
    }


@app.get("/api/leaderboard")
def leaderboard() -> dict[str, Any]:
    d = "carmax-2025-2"
    return {
        "tasks": _bundle(d, "leaderboard.json"),
        "column_mapping": _bundle(d, "column_mapping.json"),
        "rule_extraction": _bundle(d, "rule_extraction.json"),
    }


# ---------------------------------------------------------------------------------------------
# Live pipeline runs (sample data)
# ---------------------------------------------------------------------------------------------


_build_lock = threading.Lock()


def _pipeline() -> tuple[Any, Any]:
    with _build_lock:  # two first requests at once must share one pipeline
        return _build_pipeline()


@cache
def _build_pipeline() -> tuple[Any, Any]:
    """Built on first use: the LangGraph/pandas stack is only imported when a run is started,
    so the app starts in well under a second and read pages never pay for it."""
    from langgraph.checkpoint.sqlite import SqliteSaver

    from taperecon.agents.graph import Pipeline

    RUNS.mkdir(parents=True, exist_ok=True)
    pipe = Pipeline(JsonlAuditLog(RUNS / "audit"), None)
    conn = sqlite3.connect(RUNS / "api_checkpoints.sqlite", check_same_thread=False)
    return pipe, pipe.build(SqliteSaver(conn))


# One run step at a time: two clicks on "Submit" must not resume the same run twice.
_run_lock = threading.Lock()

# The shape made by ``new_run``. Run ids become file names, so nothing else is accepted.
RunId = Annotated[str, PathParam(pattern=r"^run-\d{8}T\d{6}-[0-9a-f]{6}$")]


class RunRequest(BaseModel):
    deal: str = "carmax-2025-2"
    period: date = date(2026, 10, 31)


class ReviewRequest(BaseModel):
    action: Literal["approve", "override", "send_back"]
    # A sign-off without a name is no use in an audit trail.
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    comment: str = ""


def _summarize(run_id: str, out: dict[str, Any]) -> dict[str, Any]:
    pipe, _ = _pipeline()
    events = pipe.audit.events(run_id)
    res: dict[str, Any] = {
        "run_id": run_id,
        "status": out.get("status"),
        "recon_rows": out.get("recon_rows", []),
        "investigations": out.get("investigations", []),
        "review": out.get("review"),
        "exports": out.get("exports"),
        "audit_events": len(events),
        "chain_problems": verify_chain(events),
    }
    if "__interrupt__" in out:
        res["paused_for_review"] = out["__interrupt__"][0].value
    return res


@app.post("/api/runs")
def start_run(req: RunRequest) -> dict[str, Any]:
    from taperecon.agents.graph import new_run

    if req.deal not in DEALS:
        raise HTTPException(404, f"unknown deal {req.deal!r}; known: {sorted(DEALS)}")
    _, graph = _pipeline()
    run_id, state = new_run(req.deal, req.period.isoformat(), use_sample=True)
    with _run_lock:
        try:
            out = graph.invoke(state, {"configurable": {"thread_id": run_id}})
        except ValueError as e:  # e.g. no tape or no servicer report for that month
            raise HTTPException(422, str(e)) from e
    return _summarize(run_id, out)


@app.post("/api/runs/{run_id}/review")
def review(run_id: RunId, req: ReviewRequest) -> dict[str, Any]:
    from langgraph.types import Command

    _, graph = _pipeline()
    cfg = {"configurable": {"thread_id": run_id}}
    with _run_lock:
        state = graph.get_state(cfg)
        if not state.values:
            raise HTTPException(404, "unknown run")
        if not state.next:
            raise HTTPException(409, "run is not waiting for review")
        out = graph.invoke(Command(resume=req.model_dump()), cfg)
    return _summarize(run_id, out)


@app.get("/api/runs/{run_id}/audit")
def run_audit(run_id: RunId) -> dict[str, Any]:
    pipe, _ = _pipeline()
    events = pipe.audit.events(run_id)
    if not events:
        raise HTTPException(404, "unknown run")
    return {
        "events": [e.model_dump(mode="json") for e in events],
        "chain_problems": verify_chain(events),
    }


@app.get("/api/runs/{run_id}/pack/{kind}")
def pack(run_id: RunId, kind: Literal["xlsx", "pdf"]) -> FileResponse:
    _, graph = _pipeline()
    st = graph.get_state({"configurable": {"thread_id": run_id}}).values
    path = (st.get("exports") or {}).get(kind)
    if not path:
        raise HTTPException(404, "pack not exported yet")
    return FileResponse(path, filename=Path(path).name)
