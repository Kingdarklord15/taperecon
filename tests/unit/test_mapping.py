from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pandas as pd
import pytest

from taperecon.ingest.column_mapper import (
    ColumnMapping,
    _date_share,
    apply_transform,
    baseline_map,
    build_profiles,
    fingerprint,
    llm_map,
    mapping_accuracy,
    name_similarity,
    parse_currency,
    validate_mapping,
)
from taperecon.ingest.xml_cracker import crack_tape
from taperecon.llm.client import FakeLLM, LLMValidationError
from taperecon.synth.messify import FIELDS, messify

SAMPLE = Path(__file__).parents[2] / "data/sample/carmax-2025-2"


@pytest.fixture(scope="module")
def clean() -> tuple[pd.DataFrame, pd.DataFrame]:
    def active(m: str) -> pd.DataFrame:
        df = crack_tape(SAMPLE / m / "cart20252.xml").to_pandas()
        return df[df["reportingPeriodActualEndBalanceAmount"].astype(float) > 0].reset_index(
            drop=True
        )

    return active("2026-09"), active("2026-10")


class TestParseCurrency:
    def test_values(self) -> None:
        assert parse_currency("$1,234.50") == D("1234.50")
        assert parse_currency("1234.5") == D("1234.5")
        assert parse_currency(" $ 12 ") == D("12")
        assert parse_currency("(12.00)") == D("-12.00")
        assert parse_currency("-3.10") == D("-3.10")

    @pytest.mark.parametrize("bad", ["", "abc", "1.2.3", "$", "12%", "1e5"])
    def test_rejects(self, bad: str) -> None:
        assert parse_currency(bad) is None


def test_name_similarity_uses_abbreviations() -> None:
    assert name_similarity("End Bal", "reportingPeriodActualEndBalanceAmount") > name_similarity(
        "End Bal", "originalLoanAmount"
    )
    assert name_similarity("FICO", "obligorCreditScore") > 0.5
    assert name_similarity("Col_12", "obligorCreditScore") < 0.3


def test_messify_is_deterministic_and_truth_is_complete(
    clean: tuple[pd.DataFrame, pd.DataFrame],
) -> None:
    _, src = clean
    a, b = messify(src, seed=7, n_rows=50), messify(src, seed=7, n_rows=50)
    assert a.df.equals(b.df) and a.truth == b.truth
    assert set(a.truth) == set(a.df.columns)
    mapped = {t.canonical for t in a.truth.values() if t.canonical}
    assert mapped == set(FIELDS)  # every canonical field present (split dates count once)
    assert any(t.canonical is None for t in a.truth.values())  # junk exists
    assert not messify(src, seed=8, n_rows=50).df.columns.equals(a.df.columns)


def test_fingerprint_detects_types() -> None:
    fp = fingerprint(pd.Series(["$1,000.00", "$250.10", ""]), "x")
    assert fp.money_rate == 1.0 and fp.has_dollar == 1.0 and fp.non_empty == pytest.approx(2 / 3)
    assert fingerprint(pd.Series(["5.20%", "11.89%"]), "r").has_percent == 1.0
    assert fingerprint(pd.Series(["Jul 2030", "Nov 2028"]), "d").date_format == "%b %Y"
    assert fingerprint(pd.Series(["CA", "TX", "NY"]), "s").state_like == 1.0
    assert fingerprint(pd.Series(["Y", "N", "Y"]), "b").bool_like


def test_apply_transform() -> None:
    assert apply_transform(["$1,234.50", ""], "money_str") == [D("1234.50"), None]
    assert apply_transform(["5.20%"], "rate_pct_str") == [D("0.052")]
    assert apply_transform(["5.2"], "rate_pct_num") == [D("0.052")]
    assert apply_transform(["11/2024"], "date:%m/%Y") == [date(2024, 11, 1)]
    assert apply_transform(["Y", "N"], "bool") == [True, False]
    assert apply_transform(["USED"], "code_map") == ["2"]
    assert apply_transform(["13/2024"], "date:%m/%Y") == [None]


def test_baseline_maps_messy_sample_well(clean: tuple[pd.DataFrame, pd.DataFrame]) -> None:
    prof_src, src = clean
    profiles = build_profiles(prof_src)
    accs = []
    for seed in (100, 101, 102):
        m = messify(src, seed=seed)
        pred = [validate_mapping(x, m.df, profiles) for x in baseline_map(m.df, profiles)]
        accs.append(mapping_accuracy(pred, m.truth)["accuracy"])
    assert sum(accs) / 3 >= 0.75  # sample has only ~110 active loans; full-data numbers in results/


def test_validation_gate_flags_bad_mapping(clean: tuple[pd.DataFrame, pd.DataFrame]) -> None:
    prof_src, src = clean
    profiles = build_profiles(prof_src)
    m = messify(src, seed=3)
    money_col = next(
        c for c, t in m.truth.items() if t.canonical == "reportingPeriodActualEndBalanceAmount"
    )
    wrong = ColumnMapping(
        source=money_col,
        canonical="currentDelinquencyStatus",
        transform="money_str",
        confidence=0.9,
    )
    assert validate_mapping(wrong, m.df, profiles).needs_review  # balances are out of the DPD range
    right = ColumnMapping(
        source=money_col,
        canonical="reportingPeriodActualEndBalanceAmount",
        transform="money_str",
        confidence=0.9,
    )
    assert not validate_mapping(right, m.df, profiles).needs_review


def test_llm_mapper_must_cover_every_column(clean: tuple[pd.DataFrame, pd.DataFrame]) -> None:
    prof_src, src = clean
    profiles = build_profiles(prof_src)
    m = messify(src, seed=5, n_rows=30)
    full = {
        "mappings": [
            {
                "source": c,
                "canonical": t.canonical,
                "transform": (
                    t.transform.split(":")[0]
                    if t.transform.startswith(("bool", "code_map"))
                    else t.transform
                )
                if t.canonical
                else "drop",
                "confidence": 0.9,
                "reason": "r",
            }
            for c, t in m.truth.items()
        ]
    }
    missing_one = {"mappings": full["mappings"][1:]}
    fake = FakeLLM({"map_columns.v1": [missing_one, full]})
    maps, usage = llm_map(fake, m.df, profiles)
    assert usage.attempts == 2 and mapping_accuracy(maps, m.truth)["accuracy"] == 1.0
    with pytest.raises(LLMValidationError):
        llm_map(FakeLLM({"map_columns.v1": [missing_one] * 3}), m.df, profiles)


def test_grammar_friendly_inlines_refs_and_drops_length_limits() -> None:
    from pydantic import BaseModel, Field

    from taperecon.llm.client import grammar_friendly

    class Inner(BaseModel):
        x: int

    class Outer(BaseModel):
        note: str = Field(max_length=500)
        inner: Inner | None = None

    g = grammar_friendly(Outer.model_json_schema())
    assert "$defs" not in g and "$ref" not in str(g) and "maxLength" not in str(g)
    assert g["properties"]["inner"]["anyOf"][0]["properties"]["x"]["type"] == "integer"


def test_date_share_by_hand() -> None:
    good, bad = "10/31/2026", "oops"
    assert _date_share([good] * 10, "%m/%d/%Y") == 1.0
    assert _date_share([good] * 19 + [bad], "%m/%d/%Y") == 0.95  # 19 of 20
    assert _date_share([good] * 9 + [bad], "%m/%d/%Y") == 0.0  # exactly 90% is not enough
    assert _date_share([], "%m/%d/%Y") == 0.0
