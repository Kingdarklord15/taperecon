"""API: read endpoints serve the committed demo bundle; a live run pauses and resumes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from taperecon.api.app import app

client = TestClient(app)
DEAL = "carmax-2025-2"


def test_read_endpoints() -> None:
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/deals").json()[0]["cik"] == "0002063979"
    dq = client.get(f"/api/deals/{DEAL}/dq").json()
    assert dq["periods"][-1]["rows"] == 79102
    recon = client.get(f"/api/deals/{DEAL}/recon").json()
    assert any(
        r["metric"] == "loan_count_active_end" and r["status"] == "match" for r in recon["rows"]
    )
    rules = client.get(f"/api/deals/{DEAL}/rules").json()
    assert len(rules["rules"]) == 12 and rules["status"].startswith("DRAFT")
    audit = client.get(f"/api/deals/{DEAL}/audit/demo").json()
    assert audit["chain_problems"] == [] and audit["events"]


def test_ai_reliability_endpoints() -> None:
    pb = client.get(f"/api/deals/{DEAL}/investigations").json()
    assert all("trace" in i for i in pb)
    llm = client.get(f"/api/deals/{DEAL}/investigations?agent=llm").json()
    assert llm[0]["agent"].startswith("llm:")
    assert client.get(f"/api/deals/{DEAL}/investigations?agent=x").status_code == 400
    cal = client.get(f"/api/deals/{DEAL}/calibration").json()
    assert cal["calibrated"]["ece"] < cal["ece"]
    abl = client.get(f"/api/deals/{DEAL}/investigator-ablation").json()
    assert [r["file"] for r in abl][0] == "investigations.json"
    assert client.get("/api/eval-gate").json()["scores"]
    assert client.get("/api/leaderboard").json()["tasks"]
    assert client.get("/").status_code == 200
    assert client.get("/api/deals/nope/dq").status_code == 404


def test_live_run_pause_review_resume() -> None:
    r = client.post("/api/runs", json={"deal": DEAL, "period": "2026-10-31"}).json()
    assert "paused_for_review" in r and r["chain_problems"] == []
    bad = client.post(
        f"/api/runs/{r['run_id']}/review", json={"action": "override", "reviewer": "t"}
    ).json()
    assert bad["paused_for_review"]["previous_error"] == "override requires a comment"
    done = client.post(
        f"/api/runs/{r['run_id']}/review",
        json={"action": "send_back", "reviewer": "t", "comment": "check WAM"},
    ).json()
    assert "paused_for_review" in done  # re-investigated, asks again
    final = client.post(
        f"/api/runs/{r['run_id']}/review", json={"action": "approve", "reviewer": "t"}
    ).json()
    assert final["status"] == "done:approve" and final["exports"]
    assert client.get(f"/api/runs/{r['run_id']}/pack/pdf").status_code == 200
    assert (
        client.post(
            f"/api/runs/{r['run_id']}/review", json={"action": "approve", "reviewer": "t"}
        ).status_code
        == 409
    )
    a = client.get(f"/api/runs/{r['run_id']}/audit").json()
    assert a["chain_problems"] == [] and any(e["actor"] == "human" for e in a["events"])
