"""End-to-end: LangGraph pipeline on the committed sample, pause for review, resume, export,
and a complete, intact audit chain. Plus the investigator and audit log in isolation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pandas as pd
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from openpyxl import load_workbook

from taperecon.agents.graph import Pipeline, new_run
from taperecon.audit.log import JsonlAuditLog, verify_chain
from taperecon.config import Settings
from taperecon.llm.client import FakeLLM
from taperecon.recon.investigator import (
    Check,
    LLMInvestigator,
    PlaybookInvestigator,
    run_check,
    ungrounded_numbers,
)
from taperecon.recon.reconcile import Evidence, ReconRow
from taperecon.recon.tools import InvestigationTools, LoanQuery, ToolBudgetExceeded
from taperecon.rules.dsl import RuleSet

ROOT = Path(__file__).parents[2]


@pytest.fixture
def pipeline(tmp_path: Path) -> tuple[Pipeline, JsonlAuditLog]:
    s = Settings(data_dir=ROOT / "data")
    s = s.model_copy(update={"data_dir": ROOT / "data"})
    audit = JsonlAuditLog(tmp_path / "audit")
    p = Pipeline(audit, None, ROOT / "data" / "rules", s)
    # write packs into tmp instead of data/processed
    p.s = s.model_copy(update={"data_dir": tmp_path})
    p._tapes = {}
    return p, audit


def test_pipeline_pauses_rejects_bad_input_resumes_and_exports(
    pipeline: tuple[Pipeline, JsonlAuditLog], monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe, audit = pipeline
    # tapes and documents come from the committed sample
    import taperecon.agents.graph as g

    real_find_docs = g.find_documents
    monkeypatch.setattr(
        g, "find_documents", lambda data_dir, *a, **k: real_find_docs(ROOT / "data", *a, **k)
    )
    monkeypatch.setattr(g, "load_processed_tapes", lambda *a, **k: {})
    real_find_tapes = g.find_tapes
    monkeypatch.setattr(
        g, "find_tapes", lambda data_dir, *a, **k: real_find_tapes(ROOT / "data", *a, **k)
    )

    graph = pipe.build(MemorySaver())
    run_id, state = new_run("carmax-2025-2", "2026-10-31", use_sample=True)
    cfg = {"configurable": {"thread_id": run_id}}
    out = graph.invoke(state, cfg)
    assert "__interrupt__" in out
    assert out["__interrupt__"][0].value["breaks"] > 0  # sample != full pool, so breaks exist

    out = graph.invoke(Command(resume={"action": "override", "reviewer": "k"}), cfg)  # no comment
    assert out["__interrupt__"][0].value["previous_error"] == "override requires a comment"

    out = graph.invoke(Command(resume={"action": "approve", "reviewer": "k"}), cfg)
    assert out["status"] == "done:approve"
    xlsx, pdf = Path(out["exports"]["xlsx"]), Path(out["exports"]["pdf"])
    assert xlsx.exists() and pdf.exists() and pdf.read_bytes()[:4] == b"%PDF"
    wb = load_workbook(xlsx)
    assert {
        "Summary",
        "Metrics",
        "Reconciliation",
        "Investigations",
        "Rules",
        "Approval",
        "Audit log",
    } <= set(wb.sheetnames)

    events = audit.events(run_id)
    steps = [e.step for e in events]
    for s in (
        "load_tapes",
        "metrics",
        "label_report",
        "apply_rules",
        "reconcile",
        "investigate",
        "review",
        "export",
    ):
        assert s in steps, s
    assert any(e.actor == "human" and "rejected" in e.event for e in events)
    assert any(e.rule_version for e in events)
    assert verify_chain(events) == []


def test_audit_chain_detects_tampering(tmp_path: Path) -> None:
    log = JsonlAuditLog(tmp_path)
    for i in range(3):
        log.append("r", "system", "s", f"e{i}", payload={"i": i})
    assert verify_chain(log.events("r")) == []
    lines = (tmp_path / "r.jsonl").read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace('"e1"', '"edited"')
    (tmp_path / "r.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert any("hash mismatch" in p for p in verify_chain(log.events("r")))


def _tape(ends: list[str], terms: list[int], graces: list[int]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "assetNumber": [f"L{i}" for i in range(len(ends))],
            "reportingPeriodActualEndBalanceAmount": [D(e) for e in ends],
            "originalLoanTerm": terms,
            "gracePeriodNumber": graces,
            "currentDelinquencyStatus": [0] * len(ends),
        }
    )


def _row(metric: str, ours: str, reported: str, period: date, unit: str = "months") -> ReconRow:
    return ReconRow(
        period=period,
        metric=metric,
        unit=unit,
        ours=D(ours),
        reported=D(reported),
        diff=D(ours) - D(reported),
        diff_pct=None,
        tolerance=D("0.005"),
        status="break",
        severity="major",
        evidence=Evidence(source_file="s", location="l", raw_text="r", formula="f"),
    )


def test_playbook_verifies_payment_convention_by_hand() -> None:
    p = date(2026, 10, 31)
    # end 100 & 300; term 60/72, grace 1/2 -> payments 60, 71 -> WA = (6000+21300)/400 = 68.25
    # calendar-month WA = (6000+21600)/400 = 69.0 -> the reported 68.25 is explained by payments
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())
    inv = PlaybookInvestigator().investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    assert inv.hypotheses[0].verified and inv.conclusion.startswith("EXPLAINED")
    assert inv.hypotheses[0].results[0].residual == D("0")
    inv2 = PlaybookInvestigator().investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "67.00", p)], tools
    )
    assert not inv2.hypotheses[0].verified and inv2.conclusion.startswith("UNEXPLAINED")


def test_tools_are_read_only_validated_and_capped() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools(
        {p: _tape(["100", "0", "50"], [60, 60, 60], [1, 1, 1])}, [], {}, RuleSet(), max_calls=2
    )
    out = tools.query_loans(
        LoanQuery(
            period=p,
            where=[{"field": "reportingPeriodActualEndBalanceAmount", "operator": ">", "value": 0}],
        )
    )  # type: ignore[list-item]
    assert out["count"] == 2 and out["sum_end_balance"] == "150"
    with pytest.raises(ValueError):
        tools.query_loans(
            LoanQuery(period=p, where=[{"field": "DROP TABLE", "operator": "==", "value": 1}])
        )  # type: ignore[list-item]
    with pytest.raises(ToolBudgetExceeded):
        tools.compare_periods("x")


def test_llm_investigator_tool_loop_and_verification() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())
    steps = [
        {
            "thought": "look at variant",
            "action": {
                "type": "call_tool",
                "tool": "compute_variant",
                "args": {"period": "2026-10-31", "variant": "wa_original_term_payments"},
            },
        },
        {
            "thought": "bad",
            "action": {
                "type": "conclude",
                "hypothesis": "x",
                "check": {"kind": "variant_matches_reported", "variant": "not_a_variant"},
            },
        },  # invalid -> retried
        {
            "thought": "conclude",
            "action": {
                "type": "conclude",
                "hypothesis": "Payments convention.",
                "check": {
                    "kind": "variant_matches_reported",
                    "variant": "wa_original_term_payments",
                },
            },
        },
    ]
    fake = FakeLLM({"investigate_break.v3": steps})
    inv = LLMInvestigator(fake, max_steps=4).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    assert inv.hypotheses[0].verified and inv.hypotheses[0].proposed_by == "llm:fake"
    assert inv.tool_calls == 2  # one exploratory call + the verification check
    # trace: agent tool call -> tool observation -> agent conclusion -> verifier check (passed)
    assert [(t.actor, t.kind) for t in inv.trace] == [
        ("agent", "tool_call"),
        ("tool", "observation"),
        ("agent", "conclude"),
        ("verifier", "check"),
    ]
    assert inv.trace[-1].passed is True and inv.trace[0].attempts == 1
    assert inv.trace[2].attempts == 2  # the invalid step was retried once


def test_llm_hypothesis_citing_unseen_numbers_is_rejected() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())
    step = {
        "thought": "conclude",
        "action": {
            "type": "conclude",
            "hypothesis": "Payments convention; 4,812 loans are affected.",  # 4812 never observed
            "check": {"kind": "variant_matches_reported", "variant": "wa_original_term_payments"},
        },
    }
    inv = LLMInvestigator(FakeLLM({"investigate_break.v3": [step]}), max_conclusions=1).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    h = inv.hypotheses[0]
    assert h.results[0].passed and not h.verified and h.ungrounded_numbers == ["4,812"]
    assert inv.trace[-1].kind == "guardrail" and inv.conclusion.startswith("UNEXPLAINED")


def test_llm_investigator_stops_cleanly_when_output_never_validates() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())
    junk = [{"thought": "?"}] * 3  # no action, three times -> gives up after 2 retries
    inv = LLMInvestigator(FakeLLM({"investigate_break.v3": junk})).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    assert inv.hypotheses == [] and inv.conclusion.startswith("UNEXPLAINED")
    assert inv.trace[-1].kind == "guardrail" and inv.trace[-1].attempts == 3


def test_ungrounded_numbers_ignores_small_integers_and_formatting() -> None:
    assert ungrounded_numbers("term - grace + 1 per Item 3(c)", "") == []
    assert ungrounded_numbers("off by $1,381.14", '{"diff": "1381.1400"}') == []
    assert ungrounded_numbers("off by 1381.15", '{"diff": "1381.14"}') == ["1381.15"]


def test_run_check_partial_explanation() -> None:
    p = date(2026, 10, 31)
    df = pd.DataFrame(
        {
            "assetNumber": ["a", "b"],
            "chargedoffPrincipalAmount": [D("1000"), None],
            "otherPrincipalAdjustmentAmount": [D("0"), D("-300")],
        }
    )
    tools = InvestigationTools({p: df}, [], {}, RuleSet())
    # ours 1000 vs reported 690 (diff 310); variant 700 -> residual 10 -> explains 1 - 10/310 = 96.8%
    res = run_check(
        Check(kind="variant_reduces_break", variant="charge_offs_net_of_reinstatements"),
        [_row("charged_off_principal", "1000", "690", p, "USD")],
        tools,
    )
    assert res[0].residual == D("10") and res[0].passed and res[0].explained_fraction == D("0.9677")


def test_llm_investigator_scoping_and_verifier_feedback() -> None:
    p = date(2026, 10, 31)
    df = pd.DataFrame(
        {
            "assetNumber": ["a", "b"],
            "chargedoffPrincipalAmount": [D("1000"), None],
            "otherPrincipalAdjustmentAmount": [D("0"), D("-300")],
        }
    )
    tools = InvestigationTools({p: df}, [], {}, RuleSet())
    row = _row("charged_off_principal", "1000", "690", p)  # variant gives 700: explains 96.8%

    def conclude(kind: str, variant: str) -> dict[str, object]:
        return {
            "thought": "t",
            "action": {
                "type": "conclude",
                "hypothesis": "Defaults are net of reinstatements.",
                "check": {"kind": kind, "variant": variant},
            },
        }

    steps = [
        conclude("variant_matches_reported", "wa_original_term_payments"),  # wrong figure -> retry
        conclude("variant_matches_reported", "charge_offs_net_of_reinstatements"),  # overclaims
        conclude("variant_reduces_break", "charge_offs_net_of_reinstatements"),  # revised
    ]
    fake = FakeLLM({"investigate_break.v3": steps})
    inv = LLMInvestigator(fake).investigate("charged_off_principal", [row], tools)
    assert [h.verified for h in inv.hypotheses] == [False, True]
    assert inv.conclusion.startswith("PARTLY EXPLAINED")
    assert "REJECTED" in fake.calls[-1][2]  # the verifier's verdict was fed back
    assert "wa_original_term_payments" not in fake.calls[0][2]  # only this figure's checks offered


def test_llm_investigator_skips_breaks_without_checks() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100"], [60], [1])}, [], {}, RuleSet())
    fake = FakeLLM({})
    inv = LLMInvestigator(fake).investigate("recoveries", [_row("recoveries", "1", "2", p)], tools)
    assert fake.calls == [] and inv.trace[0].kind == "guardrail" and inv.tool_calls == 0


def test_audit_log_stays_intact_with_two_writers(tmp_path: Path) -> None:
    """`run` and `resume` are separate processes, so each has its own JsonlAuditLog. A writer
    must notice events the other one added and never reuse its remembered position."""
    first, second = JsonlAuditLog(tmp_path), JsonlAuditLog(tmp_path)
    for i in range(3):
        first.append("r", "system", "s", f"first {i}")
        second.append("r", "human", "s", f"second {i}")
    events = first.events("r")
    assert [e.seq for e in events] == list(range(6)) and verify_chain(events) == []


def test_llm_investigator_survives_bad_tool_arguments() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())

    def call(tool: str, args: dict[str, object]) -> dict[str, object]:
        return {"thought": "t", "action": {"type": "call_tool", "tool": tool, "args": args}}

    steps = [
        call("compute_variant", {"period": 2026, "variant": "wa_original_term_payments"}),
        call("compare_periods", {}),
    ]
    inv = LLMInvestigator(FakeLLM({"investigate_break.v3": steps}), max_steps=2).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    errors = [t.result["error"] for t in inv.trace if t.kind == "observation"]
    assert errors[0].startswith("TypeError") and errors[1].startswith("KeyError")


def test_llm_investigator_stops_when_the_budget_runs_out_during_the_check() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools(
        {p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet(), max_calls=0
    )
    step = {
        "thought": "t",
        "action": {
            "type": "conclude",
            "hypothesis": "Payments convention.",
            "check": {"kind": "variant_matches_reported", "variant": "wa_original_term_payments"},
        },
    }
    inv = LLMInvestigator(FakeLLM({"investigate_break.v3": [step]})).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    assert inv.conclusion.startswith("UNEXPLAINED")  # never counted as verified
    assert inv.trace[-1].kind == "guardrail" and "budget" in str(inv.trace[-1].thought)


def test_a_number_the_model_put_in_a_tool_call_is_not_evidence() -> None:
    p = date(2026, 10, 31)
    tools = InvestigationTools({p: _tape(["100", "300"], [60, 72], [1, 2])}, [], {}, RuleSet())
    steps = [
        {
            "thought": "look up a loan id I made up",
            "action": {
                "type": "call_tool",
                "tool": "loan_history",
                "args": {"asset_number": "4812"},
            },
        },
        {
            "thought": "conclude",
            "action": {
                "type": "conclude",
                "hypothesis": "Payments convention; loan 4812 is affected.",
                "check": {
                    "kind": "variant_matches_reported",
                    "variant": "wa_original_term_payments",
                },
            },
        },
    ]
    inv = LLMInvestigator(FakeLLM({"investigate_break.v3": steps}), max_conclusions=1).investigate(
        "wa_original_term", [_row("wa_original_term", "69.0", "68.25", p)], tools
    )
    assert inv.hypotheses[0].ungrounded_numbers == ["4812"] and not inv.hypotheses[0].verified
