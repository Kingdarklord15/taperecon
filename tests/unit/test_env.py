from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pandas as pd
import pytest

from taperecon.env.agents import DQAgent, MappingAgent, RuleAgent, SubsetSumAgent
from taperecon.env.corrupt import ERROR_TYPES, ErrorLabel, corrupt, corrupt_report_figure
from taperecon.env.environment import EnvData, TapeReconEnv
from taperecon.env.verifiers import score_error_detection, score_root_cause
from taperecon.ingest.dq import balance_identity_residual
from taperecon.ingest.xml_cracker import crack_tape
from taperecon.rules.document import chunk_document, load_document
from taperecon.rules.registry import load_gold

ROOT = Path(__file__).parents[2]
SAMPLE = ROOT / "data/sample/carmax-2025-2"


@pytest.fixture(scope="module")
def env() -> TapeReconEnv:
    sep = crack_tape(SAMPLE / "2026-09/cart20252.xml").to_pandas()
    oct_ = crack_tape(SAMPLE / "2026-10/cart20252.xml").to_pandas()
    doc = load_document(SAMPLE / "prospectus/d30805d424b5.htm")
    data = EnvData(
        prev_tape=sep,
        tape=oct_,
        chunks=chunk_document(doc),
        document_text=doc.text,
        gold_rules=load_gold(ROOT / "docs/gold/rules_carmax-2025-2.json"),
        profile_tape=sep,
        period=date(2026, 10, 31),
    )
    return TapeReconEnv(data, n_loans=150)


def test_corruptor_labels_match_changes(env: TapeReconEnv) -> None:
    clean = env.data.tape
    c = corrupt(clean, seed=4, n_errors=6)
    assert {lab.type for lab in c.labels} <= set(ERROR_TYPES)
    by = {lab.type: lab for lab in c.labels}
    ids = c.df["assetNumber"].astype(str)
    if "duplicate_row" in by:
        assert (ids == by["duplicate_row"].loan_ids[0]).sum() == 2
    if "missing_loan" in by:
        assert by["missing_loan"].loan_ids[0] not in set(ids)
    if "rate_as_percent" in by:
        row = c.df[ids == by["rate_as_percent"].loan_ids[0]].iloc[0]
        assert D(row["reportingPeriodInterestRatePercentage"]) > 1
    if "balance_typo" in by:
        lab = by["balance_typo"]
        row = c.df[ids == lab.loan_ids[0]].iloc[0]
        assert (
            D(row["reportingPeriodActualEndBalanceAmount"])
            == D(str(lab.corrupted))
            != D(str(lab.original))
        )
    # determinism
    c2 = corrupt(clean, seed=4, n_errors=6)
    assert c2.df.equals(c.df) and c2.labels == c.labels


def test_clean_tape_has_no_identity_breaks(env: TapeReconEnv) -> None:
    resid = balance_identity_residual(env.data.tape)
    assert all(abs(r) <= D("0.01") for r in resid)


def test_score_error_detection_by_hand() -> None:
    truth = [
        ErrorLabel(
            error_id="a",
            type="balance_typo",
            loan_ids=["L1"],
            field=None,
            original=None,
            corrupted=None,
        ),
        ErrorLabel(
            error_id="b",
            type="missing_loan",
            loan_ids=["L2"],
            field=None,
            original=None,
            corrupted=None,
        ),
    ]
    # 1 TP, 1 wrong type, 1 hallucinated id: P=1/3, R=1/2, F1=0.4 ; -0.1 for hallucination
    score, d = score_error_detection(
        [
            {"loan_id": "L1", "type": "balance_typo"},
            {"loan_id": "L2", "type": "balance_typo"},
            {"loan_id": "ZZ", "type": "status_flip"},
        ],
        truth,
        {"L1", "L2"},
    )
    assert (
        d["f1"] == pytest.approx(0.4) and d["hallucinated_ids"] == 1 and score == pytest.approx(0.3)
    )


def test_score_root_cause() -> None:
    lab = ErrorLabel(
        error_id="r",
        type="report_off_by_loans",
        loan_ids=["a", "b"],
        field=None,
        original=None,
        corrupted=None,
    )
    assert score_root_cause(["a", "b"], lab, {"a", "b", "c"})[0] == 1.0
    assert score_root_cause(["a", "c"], lab, {"a", "b", "c"})[0] == pytest.approx(1 / 3)
    assert score_root_cause(["a", "x"], lab, {"a", "b"})[0] == pytest.approx(1 / 3 - 0.1)


def test_report_corruption_shift_is_sum_of_loans() -> None:
    new, lab = corrupt_report_figure(
        D("100"), {"a": D("1.5"), "b": D("2"), "c": D("10")}, seed=1, n_loans=2
    )
    assert new - D("100") == sum(
        {"a": D("1.5"), "b": D("2"), "c": D("10")}[i] for i in lab.loan_ids
    )


def test_env_api_and_rewards(env: TapeReconEnv) -> None:
    obs = env.reset("reconciliation_root_cause", seed=2)
    assert obs["diff"] > 0
    obs2, r0, done, _ = env.step(
        {
            "type": "tool",
            "tool": "loan",
            "args": {"asset_number": str(obs["tape"]["assetNumber"].iloc[0])},
        }
    )
    assert not done and r0 == 0.0 and obs2["tool_result"]
    _, r, done, info = env.step({"type": "submit", "answer": {"loan_ids": []}})
    assert done and info["tool_calls"] == 1 and r == pytest.approx(0.0 - 0.01)
    with pytest.raises(RuntimeError):
        env.step({"type": "submit", "answer": {}})
    with pytest.raises(ValueError):
        env.reset("nope", 0)


def test_baseline_agents_run_on_sample(env: TapeReconEnv) -> None:
    r_dq, info = DQAgent(True).run(env, "error_detection", 0)
    assert 0.5 <= info["score"] <= 1.0 and info["hallucinated_ids"] == 0
    r_ab, _ = DQAgent(False).run(env, "error_detection", 0)
    assert r_dq >= r_ab
    assert SubsetSumAgent(True).run(env, "reconciliation_root_cause", 1)[0] == 1.0
    assert (
        MappingAgent("combined").run(env, "column_mapping", 0)[1]["accuracy"]
        > MappingAgent("name").run(env, "column_mapping", 0)[1]["accuracy"] - 0.2
    )
    _, ri = RuleAgent("bm25", 12).run(env, "rule_extraction", 0)
    assert ri["uncited"] == 0 and ri["precision"] > 0.5


def test_episode_is_reproducible(env: TapeReconEnv) -> None:
    a = env.reset("error_detection", 9)["tape"]
    labels_a = list(env.ep.truth)  # type: ignore[union-attr]
    b = env.reset("error_detection", 9)["tape"]
    assert a.equals(b) and labels_a == env.ep.truth  # type: ignore[union-attr]
    assert isinstance(a, pd.DataFrame)


def test_eval_gate_compare_flags_regressions_and_missing_agents() -> None:
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "eval_gate", Path(__file__).resolve().parents[2] / "scripts" / "eval_gate.py"
    )
    assert spec and spec.loader
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    base = {"a": 0.9, "b": 0.5, "c": 0.7}
    now = {"a": 0.9, "b": 0.48, "d": 0.3}
    bad, good = gate.compare(base, now, tol=0.005)
    assert bad == ["b: 0.500 -> 0.480", "c: missing (baseline 0.700)"]
    assert good == ["d: new agent, 0.300"]
