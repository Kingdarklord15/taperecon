"""DQ checks on hand-built frames (expected values computed by hand in comments) and on the
committed sample."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pandas as pd
import pandera.errors
import pytest

from taperecon.ingest.dq import (
    balance_identity_residual,
    period_checks,
    roll_forward_breaks,
    run_dq,
    transition_checks,
    validate_schema,
)
from taperecon.ingest.xml_cracker import crack_tape
from taperecon.schema.loan import arrow_schema

SAMPLE = Path(__file__).parents[2] / "data" / "sample" / "carmax-2025-2"


def frame(rows: list[dict[str, Any]], period: date = date(2026, 10, 31)) -> pd.DataFrame:
    """Typed DataFrame through the real Arrow schema; unspecified fields are null."""
    import pyarrow as pa

    full = []
    for i, r in enumerate(rows):
        base = {f.name: None for f in arrow_schema()}
        base.update({"period": period, "source_file": "t", "source_row": i, "assetTypeNumber": "X"})
        base.update(r)
        full.append(base)
    df: pd.DataFrame = pa.Table.from_pylist(full, schema=arrow_schema()).to_pandas(
        types_mapper=pd.ArrowDtype
    )
    return df


def loan(asset: str, begin: str, prin: str, end: str, **kw: Any) -> dict[str, Any]:
    return {
        "assetNumber": asset,
        "reportingPeriodBeginningLoanBalanceAmount": D(begin),
        "actualPrincipalCollectedAmount": D(prin),
        "reportingPeriodActualEndBalanceAmount": D(end),
        "originalLoanAmount": D("50000"),
        "currentDelinquencyStatus": 0,
        **kw,
    }


class TestRollForwardBreaks:
    def test_matching_balances_no_breaks(self) -> None:
        assert roll_forward_breaks({"a": D("10.00")}, {"a": D("10.00")}) == []

    def test_break_beyond_tolerance(self) -> None:
        got = roll_forward_breaks({"a": D("10.00"), "b": D("5")}, {"a": D("10.02"), "b": D("5")})
        assert [(b.asset_number, b.prev_end, b.curr_begin, b.diff) for b in got] == [
            ("a", D("10.00"), D("10.02"), D("0.02"))
        ]

    def test_within_tolerance_is_not_a_break(self) -> None:
        assert roll_forward_breaks({"a": D("10.00")}, {"a": D("10.01")}) == []

    def test_custom_tolerance(self) -> None:
        assert len(roll_forward_breaks({"a": D("10")}, {"a": D("11")}, tol=D("1"))) == 0
        assert len(roll_forward_breaks({"a": D("10")}, {"a": D("11")}, tol=D("0.5"))) == 1

    def test_none_means_zero(self) -> None:
        assert roll_forward_breaks({"a": None}, {"a": D("0")}) == []
        got = roll_forward_breaks({"a": None}, {"a": D("3")})
        assert got[0].prev_end == D("0") and got[0].diff == D("3")

    def test_loans_in_only_one_month_ignored_and_sorted_output(self) -> None:
        prev = {"z": D("1"), "m": D("1"), "only_prev": D("9")}
        curr = {"z": D("2"), "m": D("2"), "only_curr": D("9")}
        assert [b.asset_number for b in roll_forward_breaks(prev, curr)] == ["m", "z"]


def test_balance_identity_residual_by_hand() -> None:
    df = frame(
        [
            # 1000 - 100 - 0 - 0 = 900  -> residual 0
            loan("ok", "1000", "100", "900"),
            # 1000 - 100 - 200 (charge-off) - (-50 adj) = 750; reported 760 -> residual -10
            loan(
                "off",
                "1000",
                "100",
                "760",
                chargedoffPrincipalAmount=D("200"),
                otherPrincipalAdjustmentAmount=D("-50"),
            ),
        ]
    )
    assert list(balance_identity_residual(df)) == [D("0"), D("-10")]


def test_period_checks_flags_by_hand() -> None:
    df = frame(
        [
            loan("a", "1000", "100", "900"),
            loan("b", "500", "500", "0", zeroBalanceCode=["1"]),
            loan("c", "300", "300", "0"),  # zero, no code
            loan("d", "0", "0", "-1.74"),  # credit balance
            loan("e", "100", "10", "95"),  # identity break of -5
            loan("f", "200", "0", "200", zeroBalanceCode=["4"]),  # contradiction
            loan("g", "100", "0", "100", reportingPeriodInterestRatePercentage=D("6.49")),
        ]
    )
    p = period_checks(df)
    got = {f.check: f.count for f in p.findings}
    assert got["balance_identity"] == 1
    assert got["zero_end_without_zb_code"] == 1
    assert got["credit_balance"] == 1
    assert got["nonzero_end_with_zb_code"] == 1
    assert got["rate_outside_0_1"] == 1
    assert got["duplicate_asset_number"] == 0
    assert (p.active_loans, p.zero_balance_records, p.credit_balance_records) == (4, 2, 1)
    # 1000+500+300+0+100+200+100 = 2200 ; 900+0+0-1.74+95+200+100 = 1293.26
    assert p.total_begin_balance == D("2200") and p.total_end_balance == D("1293.26")


def test_transition_checks_by_hand() -> None:
    prev = frame(
        [
            loan("a", "1000", "100", "900"),
            loan("b", "500", "0", "500"),  # disappears with balance
            loan("c", "100", "100", "0"),  # zero with no code ...
            loan("r", "0", "0", "0", zeroBalanceCode=["4"]),  # charged off ...
        ],
        date(2026, 9, 30),
    )
    curr = frame(
        [
            loan("a", "905", "5", "900"),  # roll-forward break +5
            loan("c", "0", "0", "0", zeroBalanceCode=["1"]),  # ... code arrives next month
            loan("r", "0", "0", "70", otherPrincipalAdjustmentAmount=D("-70")),  # ... reinstated
            loan("n", "0", "0", "0"),  # appears
        ]
    )
    t = transition_checks(prev, curr)
    got = {f.check: f.count for f in t.findings}
    assert got == {
        "disappeared": 1,
        "disappeared_with_balance": 1,
        "appeared": 1,
        "roll_forward": 1,
        "reactivated": 1,
        "zb_code_reported_next_month": 1,
        "newly_zero_balance": 0,
    }


def test_schema_accepts_real_sample() -> None:
    df = crack_tape(SAMPLE / "2026-08" / "cart20252.xml", "s").to_pandas()
    validate_schema(df)


def test_schema_rejects_bad_code_and_duplicate_key() -> None:
    df = frame([loan("a", "1", "0", "1", vehicleNewUsedCode="7"), loan("a", "1", "0", "1")])
    with pytest.raises(pandera.errors.SchemaErrors) as e:
        validate_schema(df)
    msg = str(e.value)
    assert "vehicleNewUsedCode_in_sec_code_list" in msg
    assert "assetNumber" in msg


def test_sample_dq_report_runs_clean() -> None:
    tapes = {}
    for m in ("2026-08", "2026-09", "2026-10"):
        df = crack_tape(SAMPLE / m / "cart20252.xml", "s").to_pandas()
        tapes[df["period"].iloc[0]] = df
    r = run_dq("sample", tapes)
    assert [p.rows for p in r.periods] == [203, 203, 203]
    for p in r.periods:
        by = {f.check: f.count for f in p.findings}
        assert by["balance_identity"] == 0 and by["duplicate_asset_number"] == 0
    for t in r.transitions:
        by = {f.check: f.count for f in t.findings}
        assert by["roll_forward"] == 0 and by["disappeared"] == 0


def test_arrow_and_plain_python_columns_give_the_same_report() -> None:
    """Arrow columns take a faster path; it must never change a number."""
    names = {date(2026, 9, 30): "2026-09", date(2026, 10, 31): "2026-10"}
    tables = {p: crack_tape(SAMPLE / n / "cart20252.xml", "s").table for p, n in names.items()}
    fast = run_dq("d", {p: t.to_pandas(types_mapper=pd.ArrowDtype) for p, t in tables.items()})
    slow = run_dq("d", {p: t.to_pandas() for p, t in tables.items()})
    assert fast.model_dump_json() == slow.model_dump_json()
