from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pytest
from pydantic import ValidationError

from taperecon.llm.client import FakeLLM, LLMValidationError
from taperecon.rules.document import Chunk, chunk_document, load_document
from taperecon.rules.dsl import Citation, Rule, RuleSet, quote_offsets, verify_quote, verify_ruleset
from taperecon.rules.engine import apply_rules, evaluate_condition
from taperecon.rules.evaluate import score_extraction
from taperecon.rules.extract import baseline_extract, llm_extract
from taperecon.rules.registry import approve, load_gold, load_ruleset, ruleset_version, save_ruleset
from taperecon.rules.retrieval import HybridRetriever, rrf_fuse
from taperecon.schema.loan import arrow_schema

ROOT = Path(__file__).parents[2]
PROSPECTUS = ROOT / "data/sample/carmax-2025-2/prospectus/d30805d424b5.htm"
GOLD = ROOT / "docs/gold/rules_carmax-2025-2.json"
CIT = Citation(file="f", page=1, quote="a quote that is long enough")


def rule(
    rid: str,
    field: str,
    op: str,
    thr: Any,
    basis: str = "per_loan",
    as_of: str = "every_period",
    kind: str = "eligibility",
) -> Rule:
    return Rule(
        rule_id=rid,
        kind=kind,
        description=rid,
        field=field,
        operator=op,
        threshold=thr,
        basis=basis,
        as_of=as_of,
        citation=CIT,
    )  # type: ignore[arg-type]


class TestRRF:
    def test_by_hand(self) -> None:
        # a: 1/61 + 1/62 ; b: 1/62 + 1/61 ; c: 1/63 only
        got = rrf_fuse([["a", "b", "c"], ["b", "a"]])
        assert [d for d, _ in got] == ["a", "b", "c"]  # a,b tie -> id order
        assert got[0][1] == pytest.approx(1 / 61 + 1 / 62)
        assert got[2][1] == pytest.approx(1 / 63)

    def test_k_parameter_and_empty(self) -> None:
        assert rrf_fuse([["x"]], k=0)[0][1] == pytest.approx(1.0)
        assert rrf_fuse([]) == []

    def test_doc_in_one_ranking_only_can_win(self) -> None:
        got = rrf_fuse([["z"], ["a", "b", "c", "d"]])
        assert got[0][0] == "z" or got[0][1] == pytest.approx(1 / 61)


class TestEvaluateCondition:
    def test_numeric(self) -> None:
        assert evaluate_condition(D("650"), ">=", 650) is True
        assert evaluate_condition("649", ">=", 650) is False
        assert evaluate_condition(D("0.2500"), "<=", 0.25) is True
        assert evaluate_condition(31, "<=", 30) is False
        assert evaluate_condition(5, "<", 5) is False and evaluate_condition(5, ">", 4) is True

    def test_strings_and_bools(self) -> None:
        assert evaluate_condition("1", "==", "1") is True
        assert evaluate_condition(False, "==", "false") is True
        assert evaluate_condition(True, "==", "false") is False
        assert evaluate_condition("2", "in", ["1", "2"]) is True
        assert evaluate_condition("3", "not_in", ["1", "2"]) is True

    def test_between_inclusive(self) -> None:
        assert evaluate_condition(10, "between", [10, 20]) is True
        assert evaluate_condition(21, "between", [10, 20]) is False

    def test_impossible_comparisons_are_none(self) -> None:
        assert evaluate_condition(None, ">=", 1) is None
        assert evaluate_condition(float("nan"), ">=", 1) is None
        assert evaluate_condition("NONE", ">=", 650) is None
        assert evaluate_condition("x", "between", [1, 2]) is None


def test_rule_validation() -> None:
    with pytest.raises(ValidationError):
        rule("x", "madeUpField", ">=", 1)
    with pytest.raises(ValidationError):
        rule("x", "vehicleNewUsedCode", "in", "1")
    with pytest.raises(ValidationError):
        rule("x", "obligorCreditScore", ">=", 1, basis="pool_ratio")
    with pytest.raises(ValidationError):
        rule("x", "originalLoanTerm", "between", [1])


def test_quote_verification_normalizes() -> None:
    doc = "The “Delinquency Trigger”  means\n6.54%. FICO® score at origination"
    assert verify_quote('"Delinquency Trigger" means 6.54%', doc)
    assert verify_quote("fico score at origination", doc)
    assert not verify_quote("Delinquency Trigger means 7.00%", doc)
    assert quote_offsets("means 6.54%", doc) == [doc.index("means")]


def test_gold_set_is_valid_and_cited() -> None:
    gold = load_gold(GOLD)
    doc = load_document(PROSPECTUS)
    assert len(gold.rules) == 12 and len(gold.unstructured) == 4
    assert verify_ruleset(gold, doc.text) == []
    for r in [*gold.rules, *gold.unstructured]:
        assert r.citation.page in {
            doc.page_at(o) for o in quote_offsets(r.citation.quote, doc.text)
        }, r.rule_id


def test_chunker_and_pages() -> None:
    doc = load_document(PROSPECTUS)
    chunks = chunk_document(doc)
    crit = next(
        c
        for c in chunks
        if "greater than or equal to 650" in c.text and c.section.startswith("Criteria")
    )
    assert crit.page == 55
    # provenance: every chunk is made of whole blocks of the document, in order
    assert all(c.text.split(" ")[0] in doc.text for c in chunks)
    assert [c.start for c in chunks] == sorted(c.start for c in chunks)


def _chunks(texts: list[str]) -> list[Chunk]:
    return [Chunk(f"c{i}", 1, "s", t, 0) for i, t in enumerate(texts)]


def test_hybrid_retriever_small_corpus() -> None:
    docs = (
        ["the delinquency trigger means 6.54%"]
        + [f"filler text about notes and trustees number {i}" for i in range(30)]
        + ["criteria applicable to selection of receivables fico score"]
    )
    r = HybridRetriever(_chunks(docs), dense_dims=8)
    assert r.search("delinquency trigger", k=3)[0].chunk.chunk_id == "c0"
    assert r.search("selection criteria receivables", k=3, mode="bm25")[0].chunk.chunk_id == "c31"


def test_baseline_extractor_generic_patterns() -> None:
    text = (
        "each Receivable: • had a remaining Principal Balance of not less than $1,000 as of the Cutoff Date; "
        "• has a Contract Rate of not more than 19.5%; • FICO score greater than or equal to 700; "
        "“Delinquency Trigger” means 4.10%. the pool balance is 5% or less of the pool balance as of the cutoff date"
    )
    rs = baseline_extract(_chunks([text]), "f")
    keys = {(r.field, r.operator, r.threshold) for r in rs.rules}
    assert ("reportingPeriodActualEndBalanceAmount", ">=", 1000.0) in keys
    assert ("originalInterestRatePercentage", "<=", 0.195) in keys
    assert ("obligorCreditScore", ">=", 700.0) in keys
    assert ("dpd_61_plus_balance_pct_of_pool", ">=", 0.041) in keys
    assert ("pool_balance_pct_of_cutoff", "<=", 0.05) in keys
    assert verify_ruleset(rs, text) == []


def test_score_extraction_by_hand() -> None:
    gold = RuleSet(
        rules=[
            rule("G1", "obligorCreditScore", ">=", 650),
            rule("G2", "paymentTypeCode", "==", "2"),
            rule("G3", "vehicleNewUsedCode", "in", ["1", "2"]),
        ]
    )
    pred = RuleSet(
        rules=[
            rule("P1", "obligorCreditScore", ">=", 650.0),
            rule("P2", "vehicleNewUsedCode", "in", ["2", "1"]),
            rule("P3", "originalLoanTerm", "<=", 84),
            rule("P4", "obligorCreditScore", ">=", 650),
        ]
    )
    sc = score_extraction(pred, gold)
    # P1->G1, P2->G3 (set compare), P3 fp, P4 fp (G1 already used): P=2/4 R=2/3
    assert (sc.matched, sc.precision, round(sc.recall, 4)) == (2, 0.5, 0.6667)
    assert sc.missed == ["G2"] and sc.false_positives == ["P3", "P4"]
    assert round(sc.f1, 4) == round(2 * 0.5 * (2 / 3) / (0.5 + 2 / 3), 4)


def _tape(rows: list[dict[str, Any]], period: date) -> pd.DataFrame:
    full = []
    for i, r in enumerate(rows):
        base: dict[str, Any] = {f.name: None for f in arrow_schema()}
        base.update(
            {
                "period": period,
                "source_file": "t",
                "source_row": i,
                "assetTypeNumber": "X",
                "assetNumber": f"L{i}",
            }
        )
        base.update(r)
        full.append(base)
    df: pd.DataFrame = pa.Table.from_pylist(full, schema=arrow_schema()).to_pandas()
    return df


def test_engine_by_hand() -> None:
    cut = _tape(
        [
            {
                "reportingPeriodActualEndBalanceAmount": D("1000"),
                "obligorCreditScore": "700",
                "currentDelinquencyStatus": 0,
            },
            {
                "reportingPeriodActualEndBalanceAmount": D("400"),
                "obligorCreditScore": "640",
                "currentDelinquencyStatus": 31,
            },
            {
                "reportingPeriodActualEndBalanceAmount": D("600"),
                "obligorCreditScore": "NONE",
                "currentDelinquencyStatus": 0,
            },
        ],
        date(2025, 3, 31),
    )
    now = _tape(
        [
            {"reportingPeriodActualEndBalanceAmount": D("900"), "currentDelinquencyStatus": 61},
            {"reportingPeriodActualEndBalanceAmount": D("100"), "currentDelinquencyStatus": 0},
            {
                "reportingPeriodActualEndBalanceAmount": D("0"),
                "currentDelinquencyStatus": 90,
            },  # not active
        ],
        date(2026, 10, 31),
    )
    rules = [
        rule("E01", "obligorCreditScore", ">=", 650, as_of="cutoff"),
        rule("E04", "reportingPeriodActualEndBalanceAmount", ">=", 500, as_of="cutoff"),
        rule(
            "T01", "dpd_61_plus_balance_pct_of_pool", ">=", 0.5, basis="pool_ratio", kind="trigger"
        ),
        rule("T02", "pool_balance_pct_of_cutoff", "<=", 0.6, basis="pool_ratio", kind="trigger"),
    ]
    res, fails = apply_rules(rules, cut, "c", True, D("2000"))
    by = {r.rule_id: r for r in res}
    assert (by["E01"].passed, by["E01"].failed, by["E01"].unknown) == (1, 1, 1)  # NONE -> unknown
    assert (by["E04"].passed, by["E04"].failed) == (2, 1)
    assert {f.asset_number for f in fails if f.rule_id == "E04"} == {"L1"}
    res2, _ = apply_rules(rules, now, "n", False, D("2000"))
    by2 = {r.rule_id: r for r in res2}
    # 61+ dpd balance 900 / pool 1000 = 0.9 >= 0.5 -> met ; pool 1000 / cutoff 2000 = 0.5 <= 0.6 -> met
    assert by2["T01"].quantity == D("0.9") and by2["T01"].met is True
    assert by2["T02"].quantity == D("0.5") and by2["T02"].met is True
    assert "E01" not in by2  # cutoff rules don't run on later periods


def test_llm_extract_rejects_unverifiable_quote_then_accepts() -> None:
    doc = "Each receivable has a FICO score greater than or equal to 650 at origination."
    good = {
        "rules": [
            {
                "rule_id": "R1",
                "kind": "eligibility",
                "description": "fico",
                "field": "obligorCreditScore",
                "operator": ">=",
                "threshold": 650,
                "basis": "per_loan",
                "as_of": "cutoff",
                "citation": {
                    "file": "f",
                    "page": 1,
                    "quote": "FICO score greater than or equal to 650",
                },
            }
        ],
        "unstructured": [],
    }
    bad = {
        "rules": [
            {
                **good["rules"][0],
                "citation": {"file": "f", "page": 1, "quote": "FICO score of at least 650 points"},
            }
        ],
        "unstructured": [],
    }
    fake = FakeLLM({"extract_rules.v1": [bad, good]})
    rs, usage = llm_extract(fake, _chunks([doc]), doc, "f")
    assert usage.attempts == 2 and rs.rules[0].threshold == 650
    fake2 = FakeLLM({"extract_rules.v1": [bad, bad, bad]})
    with pytest.raises(LLMValidationError):
        llm_extract(fake2, _chunks([doc]), doc, "f")


def test_registry_versions_and_approval(tmp_path: Path) -> None:
    rs = RuleSet(rules=[rule("A", "obligorCreditScore", ">=", 650)])
    v = save_ruleset(tmp_path, "d", rs, "test")
    assert v == ruleset_version(rs) and len(v) == 12
    approve(tmp_path, "d", v, "keshav")
    loaded, lv = load_ruleset(tmp_path, "d")
    assert lv == v and loaded == rs
    with pytest.raises(FileNotFoundError):
        approve(tmp_path, "d", "nope", "x")
