"""Pool metrics against hand-computed values. Every expected number is worked out in a comment."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from typing import Any

import pandas as pd
import pyarrow as pa
import pytest

from taperecon.analytics import metrics as m
from taperecon.schema.loan import arrow_schema


def tape(rows: list[dict[str, Any]], arrow_dtypes: bool = True) -> pd.DataFrame:
    full = []
    for i, r in enumerate(rows):
        base: dict[str, Any] = {f.name: None for f in arrow_schema()}
        base.update(
            {
                "period": date(2026, 10, 31),
                "source_file": "t",
                "source_row": i,
                "assetTypeNumber": "X",
                "assetNumber": f"L{i}",
            }
        )
        base.update(r)
        full.append(base)
    t = pa.Table.from_pylist(full, schema=arrow_schema())
    df: pd.DataFrame = t.to_pandas(types_mapper=pd.ArrowDtype) if arrow_dtypes else t.to_pandas()
    return df


def L(begin: str, end: str, **kw: Any) -> dict[str, Any]:
    return {
        "reportingPeriodBeginningLoanBalanceAmount": D(begin),
        "reportingPeriodActualEndBalanceAmount": D(end),
        **kw,
    }


# Hand-built pool used by most tests:
#   A: begin 10000, end 9000, rate 0.05, term 60, rem 40, dpd 0,  prin 1000, sched 800, int 41.67, CA, score 700
#   B: begin  5000, end 4500, rate 0.10, term 72, rem 50, dpd 45, prin  500, sched 600, int 41.67, TX, score 650
#   C: begin  3000, end    0, rate 0.08, term 48, rem --, dpd -- (paid off), prin 3000, sched 100, CA, zb 1
#   D: begin  2000, end    0, chargeoff 2000, rate 0.12, dpd 125 -> not active at end, zb 4
#   E: begin     0, end    0, recovered 300, repo proceeds 1200 (previously charged off)
#   F: begin     0, end -1.50 (credit balance)
#   G: begin  1000, end  950, rate 0.20, term 36, rem 10, dpd 95, prin 50, sched 50, TX, score NONE, extended 2
POOL = [
    L(
        "10000",
        "9000",
        reportingPeriodInterestRatePercentage=D("0.05"),
        originalLoanTerm=60,
        remainingTermToMaturityNumber=40,
        currentDelinquencyStatus=0,
        actualPrincipalCollectedAmount=D("1000"),
        scheduledPrincipalAmount=D("800"),
        actualInterestCollectedAmount=D("41.67"),
        obligorGeographicLocation="CA",
        obligorCreditScore="700",
    ),
    L(
        "5000",
        "4500",
        reportingPeriodInterestRatePercentage=D("0.10"),
        originalLoanTerm=72,
        remainingTermToMaturityNumber=50,
        currentDelinquencyStatus=45,
        actualPrincipalCollectedAmount=D("500"),
        scheduledPrincipalAmount=D("600"),
        actualInterestCollectedAmount=D("41.67"),
        obligorGeographicLocation="TX",
        obligorCreditScore="650",
    ),
    L(
        "3000",
        "0",
        reportingPeriodInterestRatePercentage=D("0.08"),
        originalLoanTerm=48,
        actualPrincipalCollectedAmount=D("3000"),
        scheduledPrincipalAmount=D("100"),
        obligorGeographicLocation="CA",
        zeroBalanceCode=["1"],
    ),
    L(
        "2000",
        "0",
        reportingPeriodInterestRatePercentage=D("0.12"),
        chargedoffPrincipalAmount=D("2000"),
        currentDelinquencyStatus=125,
        zeroBalanceCode=["4"],
    ),
    L(
        "0",
        "0",
        recoveredAmount=D("300"),
        repossessedProceedsAmount=D("1200"),
        zeroBalanceCode=["4"],
    ),
    L("0", "-1.50"),
    L(
        "1000",
        "950",
        reportingPeriodInterestRatePercentage=D("0.20"),
        originalLoanTerm=36,
        remainingTermToMaturityNumber=10,
        currentDelinquencyStatus=95,
        actualPrincipalCollectedAmount=D("50"),
        scheduledPrincipalAmount=D("50"),
        obligorGeographicLocation="TX",
        obligorCreditScore="NONE",
        paymentExtendedNumber=2,
    ),
]


@pytest.fixture(params=[True, False], ids=["arrow-dtypes", "numpy-dtypes"])
def df(request: pytest.FixtureRequest) -> pd.DataFrame:
    return tape(POOL, arrow_dtypes=request.param)


class TestWeightedAverage:
    def test_basic(self) -> None:
        # (0.05*10 + 0.10*30) / 40 = 3.5/40 = 0.0875
        assert m.weighted_average([D("0.05"), D("0.10")], [D("10"), D("30")]) == D("0.0875")

    def test_missing_values_excluded_from_numerator_and_denominator(self) -> None:
        # only (40, w=9000) and (50, w=4500): (360000+225000)/13500 = 43.333...
        got = m.weighted_average([D(40), None, D(50)], [D(9000), D(1000), D(4500)])
        assert got == D("43.3333333333")

    def test_nonpositive_weights_excluded(self) -> None:
        assert m.weighted_average([D(1), D(100), D(100)], [D(5), D(0), D(-3)]) == D(1)

    def test_empty_and_all_excluded_give_zero(self) -> None:
        assert m.weighted_average([], []) == D(0)
        assert m.weighted_average([None], [D(10)]) == D(0)

    def test_length_mismatch(self) -> None:
        with pytest.raises(ValueError):
            m.weighted_average([D(1)], [D(1), D(2)])

    def test_rounds_half_even_to_10dp(self) -> None:
        # 1/3 = 0.3333333333...
        assert m.weighted_average([D(1), D(0), D(0)], [D(1), D(1), D(1)]) == D("0.3333333333")


class TestDelinquencyBuckets:
    def test_carmax_buckets_inclusive_bounds(self) -> None:
        dpd = [0, 30, 31, 60, 61, 90, 91, 120, 121, 400, None]
        bal = [D(1)] * 11
        got = {(b.label, b.count, b.balance) for b in m.delinquency_buckets(dpd, bal)}
        assert got == {
            ("31-60", 2, D(2)),
            ("61-90", 2, D(2)),
            ("91-120", 2, D(2)),
            ("121+", 2, D(2)),
        }

    def test_zero_and_negative_balance_loans_ignored(self) -> None:
        got = m.delinquency_buckets([45, 45, 45], [D("100"), D("0"), D("-1")])
        assert (got[0].count, got[0].balance) == (1, D("100"))

    def test_custom_buckets_keep_order(self) -> None:
        b = [m.Bucket("60+", 60, None), m.Bucket("1-59", 1, 59)]
        got = m.delinquency_buckets([5, 70, 0], [D(10), D(20), D(30)], b)
        assert [(r.label, r.count, r.balance) for r in got] == [
            ("60+", 1, D(20)),
            ("1-59", 1, D(10)),
        ]

    def test_overlapping_buckets_rejected(self) -> None:
        with pytest.raises(ValueError):
            m.delinquency_buckets([1], [D(1)], [m.Bucket("a", 1, 30), m.Bucket("b", 30, 60)])
        with pytest.raises(ValueError):
            m.delinquency_buckets([1], [D(1)], [m.Bucket("a", 1, None), m.Bucket("b", 30, 60)])

    def test_length_mismatch(self) -> None:
        with pytest.raises(ValueError):
            m.delinquency_buckets([1, 2], [D(1)])


def test_balances_and_counts(df: pd.DataFrame) -> None:
    # begin: 10000+5000+3000+2000+0+0+1000 = 21000
    assert m.pool_balance_begin(df) == D("21000")
    # end: 9000+4500+0+0+0-1.50+950 = 14448.50 ; positive only 14450
    assert m.pool_balance_end(df) == D("14448.50")
    assert m.pool_balance_end_positive(df) == D("14450")
    assert m.loan_count_active_begin(df) == 5  # A B C D G
    assert m.loan_count_active_end(df) == 3  # A B G


def test_collections(df: pd.DataFrame) -> None:
    assert m.principal_collected(df) == D("4550")  # 1000+500+3000+50
    # scheduled over begin>0: 800+600+100+0+50 = 1550
    assert m.scheduled_principal(df) == D("1550")
    # excess: A 200, B 0 (paid less), C 2900, G 0 -> 3100
    assert m.unscheduled_principal(df) == D("3100")
    assert m.interest_collected(df) == D("83.34")
    assert m.other_collected(df) == D("0")
    assert m.other_principal_adjustments(df) == D("0")


def test_losses(df: pd.DataFrame) -> None:
    assert m.charged_off_principal(df) == (1, D("2000"))
    assert m.recoveries(df) == (1, D("300"))
    assert m.repossession_proceeds(df) == D("1200")
    assert m.net_losses(df) == D("1700")


def test_weighted_averages(df: pd.DataFrame) -> None:
    # end-weighted over A, B, G (end > 0): W = 9000+4500+950 = 14450
    # WAC = (0.05*9000 + 0.10*4500 + 0.20*950)/14450 = (450+450+190)/14450 = 1090/14450
    assert m.wac(df) == D("0.0754325260")
    # WAOT = (60*9000 + 72*4500 + 36*950)/14450 = (540000+324000+34200)/14450 = 898200/14450
    assert m.wa_original_term(df) == D("62.1591695502")
    # WAM = (40*9000 + 50*4500 + 10*950)/14450 = (360000+225000+9500)/14450 = 594500/14450
    assert m.wa_remaining_term(df) == D("41.1418685121")
    # score: G is "NONE" -> excluded: (700*9000 + 650*4500)/13500 = (6300000+2925000)/13500
    assert m.wa_credit_score(df) == D("683.3333333333")
    # begin-weighted WAC over A,B,C,D,G: (500+500+240+240+200)/21000 = 1680/21000 = 0.08
    assert m.wac(df, weight=m.BEGIN) == D("0.08")


def test_delinquency_on_tape(df: pd.DataFrame) -> None:
    got = {b.label: (b.count, b.balance) for b in m.delinquency(df)}
    # B 45 dpd (4500) -> 31-60 ; G 95 dpd (950) -> 91-120 ; D 125 dpd but end 0 -> excluded
    assert got == {
        "31-60": (1, D("4500")),
        "61-90": (0, D(0)),
        "91-120": (1, D("950")),
        "121+": (0, D(0)),
    }


def test_concentration_and_largest_loan(df: pd.DataFrame) -> None:
    # active end: CA 9000 (A), TX 4500+950=5450 (B, G); pool 14450
    assert m.concentration(df, "obligorGeographicLocation", 5) == [
        ("CA", 1, D("9000"), D("0.6228373702")),
        ("TX", 2, D("5450"), D("0.3771626298")),
    ]
    assert m.largest_loan_share(df) == D("0.6228373702")


def test_extended(df: pd.DataFrame) -> None:
    assert m.extended_balance(df) == (1, D("1000"))


def test_compute_pool_metrics_names_and_values(df: pd.DataFrame) -> None:
    out = {x.metric: x for x in m.compute_pool_metrics(df)}
    assert out["pool_balance_end"].value == D("14448.50")
    assert out["dpd_total_count"].value == D(2)
    assert out["dpd_total_balance"].value == D("5450")
    # 5450 / 14448.50
    assert out["dpd_total_pct_of_pool_end"].value == D("0.3772017857")
    # net losses 1700 / begin 21000
    assert out["net_loss_ratio_begin"].value == D("0.0809523810")
    assert out["state_top1_share"].group == "concentration:CA"
    assert all(x.formula for x in out.values())
    assert len(out) == len(m.compute_pool_metrics(df))  # unique names


def test_ratio_zero_denominator() -> None:
    assert m.ratio(D(5), D(0)) == D(0)


def test_num_handles_unparseable() -> None:
    assert m.num(["700", "NONE", None, float("nan")]) == [D(700), None, None, None]


def test_metric_columns_is_complete(df: pd.DataFrame) -> None:
    """Scripts load only METRIC_COLUMNS, so a metric that reads another column must list it."""
    assert m.compute_pool_metrics(df[list(m.METRIC_COLUMNS)]) == m.compute_pool_metrics(df)
