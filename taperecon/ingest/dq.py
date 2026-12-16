"""Data-quality checks for cracked Schedule AL tapes.

Two kinds of checks:

* **Hard schema validation** (``validate_schema``): types, required fields, official code
  lists, unique (period, assetNumber). Failing these means the tape can't be trusted at all.
* **Soft DQ findings** (``run_dq``): things worth a human's attention but not fatal — nulls,
  sanity-range violations, balance-identity residuals, zero-balance retention, loans that
  appear/disappear between months, and month-to-month roll-forward breaks.

Sanity ranges below are *our* plausibility bounds, not SEC rules; each is named and
documented so a reviewer can disagree with it.

The loan-level balance identity used here was established empirically on CarMax 2025-2
(see docs/data_dictionary.md, "Findings"):

    end = beginning - actualPrincipalCollected - chargedoffPrincipal - otherPrincipalAdjustment
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pandas as pd
import pandera.pandas as pa
from pydantic import BaseModel, Field

from taperecon.schema.loan import load_fields

ZERO = Decimal(0)
CENT = Decimal("0.01")
MAX_EXAMPLES = 5

BEGIN = "reportingPeriodBeginningLoanBalanceAmount"
END = "reportingPeriodActualEndBalanceAmount"
PRIN = "actualPrincipalCollectedAmount"
CHGOFF = "chargedoffPrincipalAmount"
ADJ = "otherPrincipalAdjustmentAmount"
ZB_CODE = "zeroBalanceCode"


# ------------------------------------------------------------------------------------------
# Hard schema validation (Pandera)
# ------------------------------------------------------------------------------------------


def _codes_ok(allowed: frozenset[str], multi: bool) -> Callable[[pd.Series], pd.Series]:
    def check(s: pd.Series) -> pd.Series:
        if multi:
            return s.map(lambda v: v is None or all(x in allowed for x in v)).astype(bool)
        return (s.isna() | s.isin(allowed)).astype(bool)

    return check


def loan_tape_schema() -> pa.DataFrameSchema:
    """Pandera schema built from the official field specs.

    Arrow already enforces physical types when the table is built, so here we check what
    types can't express: required fields present, codes within the SEC code lists, and a
    unique (period, assetNumber) key.
    """
    cols: dict[str, pa.Column] = {
        "period": pa.Column(nullable=False),
        "source_file": pa.Column(nullable=False),
        "source_row": pa.Column(nullable=False, unique=True),
    }
    for f in load_fields():
        checks = []
        if f.codes:
            checks.append(
                pa.Check(
                    _codes_ok(frozenset(f.codes), f.multi),
                    element_wise=False,
                    name=f"{f.name}_in_sec_code_list",
                )
            )
        cols[f.name] = pa.Column(nullable=not f.required, checks=checks, required=True)
    return pa.DataFrameSchema(cols, unique=["period", "assetNumber"], strict=True, coerce=False)


def validate_schema(df: pd.DataFrame) -> None:
    """Raise ``pandera.errors.SchemaErrors`` listing every violation (lazy validation)."""
    loan_tape_schema().validate(df, lazy=True)


# ------------------------------------------------------------------------------------------
# Report model
# ------------------------------------------------------------------------------------------


class Finding(BaseModel):
    check: str
    description: str
    count: int
    denominator: int
    examples: list[str] = Field(default_factory=list)  # assetNumbers
    severity: str = "info"  # info | warn | error

    @property
    def pct(self) -> float:
        return 100.0 * self.count / self.denominator if self.denominator else 0.0


class PeriodDQ(BaseModel):
    period: date
    source_file: str
    rows: int
    active_loans: int  # end balance > 0
    zero_balance_records: int  # end balance == 0
    credit_balance_records: int  # end balance < 0
    total_begin_balance: Decimal
    total_end_balance: Decimal
    nulls: dict[str, int]
    findings: list[Finding]


class TransitionDQ(BaseModel):
    prev_period: date
    period: date
    findings: list[Finding]


class DQReport(BaseModel):
    deal: str
    periods: list[PeriodDQ]
    transitions: list[TransitionDQ]
    parse_issues: dict[str, int]  # period -> count, from the cracker
    unknown_elements: dict[str, int]


# ------------------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------------------


def _dec(s: pd.Series) -> pd.Series:
    """Decimal column with nulls treated as 0 (amount not reported => nothing happened)."""
    if isinstance(s.dtype, pd.ArrowDtype):
        # The whole column at once in C++, and still exact decimals.
        return s.fillna(ZERO)  # type: ignore[arg-type]
    return s.map(lambda v: ZERO if v is None or v is pd.NA else Decimal(v))


def _values(s: pd.Series) -> list[Any]:
    """Column -> plain Python list. Much faster than looping over an Arrow column directly."""
    return s.to_numpy(dtype=object).tolist()


def _isna(v: Any) -> bool:
    return v is None or v is pd.NA or (isinstance(v, float) and v != v)


def _has_zb_code(df: pd.DataFrame) -> pd.Series:
    return df[ZB_CODE].map(lambda v: v is not None and v is not pd.NA and len(v) > 0).astype(bool)


def _finding(
    check: str,
    desc: str,
    mask: pd.Series,
    df: pd.DataFrame,
    denom: int | None = None,
    severity: str = "warn",
) -> Finding:
    hits = df.loc[mask.astype(bool), "assetNumber"]
    return Finding(
        check=check,
        description=desc,
        count=int(mask.sum()),
        denominator=len(df) if denom is None else denom,
        examples=[str(x) for x in hits.head(MAX_EXAMPLES)],
        severity=severity if int(mask.sum()) else "info",
    )


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(
        s.astype("object").map(lambda v: None if v is None or v is pd.NA else float(v))
    )


# ------------------------------------------------------------------------------------------
# Single-period checks
# ------------------------------------------------------------------------------------------


def balance_identity_residual(df: pd.DataFrame) -> pd.Series:
    """beginning - principal - charge-off - otherPrincipalAdjustment - end, per loan (Decimal)."""
    return _dec(df[BEGIN]) - _dec(df[PRIN]) - _dec(df[CHGOFF]) - _dec(df[ADJ]) - _dec(df[END])


def period_checks(df: pd.DataFrame, tol: Decimal = CENT) -> PeriodDQ:
    n = len(df)
    begin, end = _dec(df[BEGIN]), _dec(df[END])
    has_code = _has_zb_code(df)
    active = end > ZERO
    findings: list[Finding] = []

    findings.append(
        _finding(
            "duplicate_asset_number",
            "assetNumber appears more than once",
            df["assetNumber"].duplicated(keep=False),
            df,
            severity="error",
        )
    )

    resid = balance_identity_residual(df)
    in_scope = begin > ZERO
    findings.append(
        _finding(
            "balance_identity",
            f"|begin - principal - charge-off - other adj - end| > {tol} (loans with begin > 0)",
            in_scope & (resid.abs() > tol),
            df,
            denom=int(in_scope.sum()),
            severity="error",
        )
    )

    # Zero-balance consistency
    findings.append(
        _finding(
            "zero_end_without_zb_code",
            "end balance exactly 0 but no zeroBalanceCode",
            (end == ZERO) & (~has_code),
            df,
        )
    )
    findings.append(
        _finding(
            "credit_balance",
            "end balance < 0 (credit balance, e.g. overpayment on a matured loan)",
            end < ZERO,
            df,
        )
    )
    findings.append(
        _finding(
            "nonzero_end_with_zb_code",
            "end balance > 0 but has a zeroBalanceCode",
            active & has_code,
            df,
            severity="error",
        )
    )

    # Sanity ranges (our bounds; see module docstring)
    rate = _num(df["reportingPeriodInterestRatePercentage"])
    findings.append(
        _finding(
            "rate_outside_0_1",
            "reporting-period rate not in [0, 1] (rates are decimal fractions in this tape)",
            rate.notna() & ((rate < 0) | (rate > 1)),
            df,
            severity="error",
        )
    )
    findings.append(
        _finding(
            "negative_original_amount",
            "originalLoanAmount < 0",
            _dec(df["originalLoanAmount"]) < ZERO,
            df,
            severity="error",
        )
    )
    orig = _dec(df["originalLoanAmount"])
    findings.append(
        _finding("end_above_original", "end balance > original loan amount", end > orig, df)
    )
    rem = _num(df["remainingTermToMaturityNumber"])
    term = _num(df["originalLoanTerm"])
    findings.append(
        _finding(
            "remaining_term_above_original",
            "remainingTermToMaturityNumber > originalLoanTerm",
            rem.notna() & term.notna() & (rem > term),
            df,
        )
    )
    score = pd.to_numeric(df["obligorCreditScore"].astype("object"), errors="coerce")
    findings.append(
        _finding(
            "credit_score_non_numeric",
            "obligorCreditScore not a number (field is a free string in the XSD)",
            df["obligorCreditScore"].notna() & score.isna(),
            df,
            severity="info",
        )
    )
    findings.append(
        _finding(
            "credit_score_outside_300_900",
            "numeric credit score outside 300-900",
            score.notna() & ((score < 300) | (score > 900)),
            df,
        )
    )
    pti = _num(df["paymentToIncomePercentage"])
    findings.append(
        _finding(
            "pti_outside_0_1",
            "paymentToIncomePercentage not in [0, 1]",
            pti.notna() & ((pti < 0) | (pti > 1)),
            df,
        )
    )
    dpd = _num(df["currentDelinquencyStatus"])
    findings.append(
        _finding(
            "negative_days_delinquent",
            "currentDelinquencyStatus < 0",
            dpd.notna() & (dpd < 0),
            df,
            severity="error",
        )
    )
    findings.append(
        _finding(
            "active_missing_delinquency",
            "active loan (end > 0) with no currentDelinquencyStatus",
            active & dpd.isna(),
            df,
        )
    )

    nulls = {
        c: int(df[c].isna().sum())
        for c in df.columns
        if c not in ("period", "source_file", "source_row")
    }
    return PeriodDQ(
        period=df["period"].iloc[0],
        source_file=str(df["source_file"].iloc[0]),
        rows=n,
        active_loans=int(active.sum()),
        zero_balance_records=int((end == ZERO).sum()),
        credit_balance_records=int((end < ZERO).sum()),
        total_begin_balance=sum(_values(begin), ZERO),
        total_end_balance=sum(_values(end), ZERO),
        nulls=nulls,
        findings=findings,
    )


# ------------------------------------------------------------------------------------------
# Cross-period checks
# ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RollForwardBreak:
    asset_number: str
    prev_end: Decimal
    curr_begin: Decimal

    @property
    def diff(self) -> Decimal:
        return self.curr_begin - self.prev_end


def roll_forward_breaks(
    prev: Mapping[str, Decimal | None], curr: Mapping[str, Decimal | None], tol: Decimal = CENT
) -> list[RollForwardBreak]:
    """Loans present in both months whose ending balance last month differs from their
    beginning balance this month by more than ``tol``.

    TODO(keshav): exercise (docs/notes/M1.md). Delete the body, re-implement until
    tests/unit/test_dq.py::TestRollForwardBreaks passes, then compare with
    docs/solutions/M1_roll_forward_breaks.py.

    ``prev`` maps assetNumber -> previous period's end balance; ``curr`` maps assetNumber ->
    this period's beginning balance. ``None`` means "not reported" and is treated as 0.
    Loans in only one of the two maps are ignored here (they're reported separately as
    appeared / disappeared). Result is sorted by asset number.
    """
    out = []
    for asset in sorted(prev.keys() & curr.keys()):
        p = prev[asset] if prev[asset] is not None else ZERO
        c = curr[asset] if curr[asset] is not None else ZERO
        assert p is not None and c is not None
        if abs(c - p) > tol:
            out.append(RollForwardBreak(asset, p, c))
    return out


def transition_checks(prev: pd.DataFrame, curr: pd.DataFrame, tol: Decimal = CENT) -> TransitionDQ:
    # Plain dicts keyed by assetNumber: O(1) lookups instead of per-loan pandas indexing.
    p_ids_l = [str(a) for a in _values(prev["assetNumber"])]
    c_ids_l = [str(a) for a in _values(curr["assetNumber"])]
    p_ids, c_ids = set(p_ids_l), set(c_ids_l)
    p_end_d = dict(zip(p_ids_l, _values(_dec(prev[END])), strict=True))
    c_end_d = dict(zip(c_ids_l, _values(_dec(curr[END])), strict=True))
    p_code_d = dict(zip(p_ids_l, _has_zb_code(prev), strict=True))
    c_code_d = dict(zip(c_ids_l, _has_zb_code(curr), strict=True))
    findings: list[Finding] = []

    gone = sorted(p_ids - c_ids)
    gone_active = [a for a in gone if p_end_d[a] > ZERO]
    findings.append(
        Finding(
            check="disappeared",
            description="in previous tape, not in this one",
            count=len(gone),
            denominator=len(p_ids),
            examples=gone[:MAX_EXAMPLES],
            severity="warn" if gone else "info",
        )
    )
    findings.append(
        Finding(
            check="disappeared_with_balance",
            description="disappeared while previous end balance > 0 (no payoff/charge-off recorded)",
            count=len(gone_active),
            denominator=len(p_ids),
            examples=gone_active[:MAX_EXAMPLES],
            severity="error" if gone_active else "info",
        )
    )

    new = sorted(c_ids - p_ids)
    findings.append(
        Finding(
            check="appeared",
            description="in this tape, not in previous one",
            count=len(new),
            denominator=len(c_ids),
            examples=new[:MAX_EXAMPLES],
            severity="warn" if new else "info",
        )
    )

    prev_end: dict[str, Decimal | None] = dict(
        zip(p_ids_l, [None if _isna(v) else Decimal(v) for v in _values(prev[END])], strict=True)
    )
    curr_begin: dict[str, Decimal | None] = dict(
        zip(c_ids_l, [None if _isna(v) else Decimal(v) for v in _values(curr[BEGIN])], strict=True)
    )
    breaks = roll_forward_breaks(prev_end, curr_begin, tol)
    findings.append(
        Finding(
            check="roll_forward",
            description=f"|this begin - previous end| > {tol}",
            count=len(breaks),
            denominator=len(p_ids & c_ids),
            examples=[b.asset_number for b in breaks[:MAX_EXAMPLES]],
            severity="error" if breaks else "info",
        )
    )

    both = sorted(p_ids & c_ids)
    p_zero = {a: p_end_d[a] <= ZERO for a in both}
    c_active = {a: c_end_d[a] > ZERO for a in both}
    revived = [a for a in both if p_zero[a] and c_active[a]]
    findings.append(
        Finding(
            check="reactivated",
            description="end balance <= 0 last month, > 0 this month",
            count=len(revived),
            denominator=len(both),
            examples=revived[:MAX_EXAMPLES],
            severity="warn" if revived else "info",
        )
    )

    late = [a for a in both if p_zero[a] and not p_code_d[a] and c_code_d[a]]
    findings.append(
        Finding(
            check="zb_code_reported_next_month",
            description="zero balance with no code last month; code appears this month",
            count=len(late),
            denominator=len(both),
            examples=late[:MAX_EXAMPLES],
        )
    )
    newly_zero = [a for a in both if not p_zero[a] and not c_active[a]]
    findings.append(
        Finding(
            check="newly_zero_balance",
            description="end balance > 0 last month, 0 this month",
            count=len(newly_zero),
            denominator=len(both),
            examples=newly_zero[:MAX_EXAMPLES],
        )
    )

    return TransitionDQ(
        prev_period=prev["period"].iloc[0], period=curr["period"].iloc[0], findings=findings
    )


def run_dq(
    deal: str,
    tapes: Mapping[date, pd.DataFrame],
    parse_issues: Mapping[date, int] | None = None,
    unknown_elements: Mapping[str, int] | None = None,
) -> DQReport:
    periods = sorted(tapes)
    return DQReport(
        deal=deal,
        periods=[period_checks(tapes[p]) for p in periods],
        transitions=[
            transition_checks(tapes[a], tapes[b])
            for a, b in itertools.pairwise(periods)
            if (b.year * 12 + b.month) - (a.year * 12 + a.month) == 1  # consecutive months only
        ],
        parse_issues={p.isoformat(): n for p, n in (parse_issues or {}).items()},
        unknown_elements=dict(unknown_elements or {}),
    )


# ------------------------------------------------------------------------------------------
# Rendering
# ------------------------------------------------------------------------------------------


def _money(d: Decimal) -> str:
    return f"${d:,.2f}"


def render_markdown(r: DQReport, title_note: str = "") -> str:
    lines = [f"# Data quality report — {r.deal}", ""]
    if title_note:
        lines += [title_note, ""]
    lines += [
        "Generated by `scripts/crack_tapes.py`. Every number below is computed from the cracked tapes.",
        "",
    ]
    lines += [
        "## Overview",
        "",
        "| Period | Records | Active (end > 0) | Zero balance (= 0) | Credit balance (< 0) | Σ begin balance | Σ end balance | Parse issues |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in r.periods:
        lines.append(
            f"| {p.period} | {p.rows:,} | {p.active_loans:,} | {p.zero_balance_records:,} | {p.credit_balance_records:,} | {_money(p.total_begin_balance)} | {_money(p.total_end_balance)} | {r.parse_issues.get(p.period.isoformat(), 0)} |"
        )
    lines += ["", f"Elements not in the SEC XSD: {r.unknown_elements or 'none'}", ""]

    def table(findings: list[Finding]) -> list[str]:
        out = [
            "| Check | Severity | Count | Of | % | Examples (assetNumber) | Description |",
            "|---|---|---|---|---|---|---|",
        ]
        for f in findings:
            ex = ", ".join(f"`{e}`" for e in f.examples)
            out.append(
                f"| `{f.check}` | {f.severity} | {f.count:,} | {f.denominator:,} | {f.pct:.3f}% | {ex} | {f.description} |"
            )
        return out

    for p in r.periods:
        lines += [f"## Period {p.period}", "", f"Source: {p.source_file}", ""]
        lines += table(p.findings)
        always_null = [c for c, n in p.nulls.items() if n == p.rows]
        partly = {c: n for c, n in p.nulls.items() if 0 < n < p.rows}
        lines += [
            "",
            f"Fields never populated ({len(always_null)}): "
            + ", ".join(f"`{c}`" for c in always_null),
            "",
        ]
        lines += [
            "Partly populated fields (null count): "
            + ", ".join(f"`{c}` {n:,}" for c, n in sorted(partly.items())),
            "",
        ]
    for t in r.transitions:
        lines += [f"## Transition {t.prev_period} → {t.period}", ""]
        lines += table(t.findings)
        lines.append("")
    return "\n".join(lines)


def report_to_json(r: DQReport) -> dict[str, Any]:
    return r.model_dump(mode="json")
