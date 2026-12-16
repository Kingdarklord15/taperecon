"""Pool metrics: small, pure, exact functions over one period's cracked tape.

Conventions (see docs/notes/M2.md):

* Money and rates are ``Decimal`` end to end; a missing amount counts as 0.
* "Active at end" means ``reportingPeriodActualEndBalanceAmount > 0``; "active at start"
  means ``reportingPeriodBeginningLoanBalanceAmount > 0``. The CarMax tape keeps paid-off and
  charged-off loans as zero-balance records (docs/data_dictionary.md F1), so record counts are
  never loan counts.
* Ratios are returned as fractions (0.0952, not 9.52) with 10 decimal places.
* Every metric function has a docstring with its formula and is unit-tested against
  hand-computed values (tests/unit/test_metrics.py).
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

import pandas as pd
from pydantic import BaseModel

ZERO = Decimal(0)
RATIO_Q = Decimal("1e-10")

BEGIN = "reportingPeriodBeginningLoanBalanceAmount"
END = "reportingPeriodActualEndBalanceAmount"

# Every tape column ``compute_pool_metrics`` reads, so callers can load just these
# (test_metrics.py checks that the list is complete).
METRIC_COLUMNS: tuple[str, ...] = (
    BEGIN,
    END,
    "actualInterestCollectedAmount",
    "actualOtherCollectedAmount",
    "actualPrincipalCollectedAmount",
    "chargedoffPrincipalAmount",
    "currentDelinquencyStatus",
    "obligorCreditScore",
    "obligorGeographicLocation",
    "originalLoanTerm",
    "otherPrincipalAdjustmentAmount",
    "paymentExtendedNumber",
    "recoveredAmount",
    "remainingTermToMaturityNumber",
    "reportingPeriodInterestRatePercentage",
    "repossessedProceedsAmount",
    "scheduledPrincipalAmount",
)


def _missing(v: Any) -> bool:
    """True for None / pd.NA / NaN scalars (works for any pandas dtype backend)."""
    return v is None or v is pd.NA or (isinstance(v, float) and v != v)


def dec(values: Iterable[Any]) -> list[Decimal]:
    """Column -> list of Decimal, with null/NA as 0."""
    out: list[Decimal] = []
    for v in values:
        if type(v) is Decimal:  # the usual case, so it is checked first
            out.append(v)
        elif _missing(v):
            out.append(ZERO)
        else:
            out.append(Decimal(v))
    return out


def num(values: Iterable[Any]) -> list[Decimal | None]:
    """Column -> list of Decimal, keeping null as None (for fields where 'missing' != 0)."""
    out: list[Decimal | None] = []
    for v in values:
        if type(v) is Decimal:
            out.append(v)
        elif _missing(v):
            out.append(None)
        else:
            try:
                out.append(Decimal(str(v)))
            except ArithmeticError:
                out.append(None)
    return out


def ratio(a: Decimal, b: Decimal) -> Decimal:
    """a / b rounded half-even to 10 places; 0 when b == 0."""
    return ZERO if b == ZERO else (a / b).quantize(RATIO_Q, rounding=ROUND_HALF_EVEN)


# ------------------------------------------------------------------------------------------
# Generic building blocks
# ------------------------------------------------------------------------------------------


def weighted_average(values: Sequence[Decimal | None], weights: Sequence[Decimal]) -> Decimal:
    """sum(v_i * w_i) / sum(w_i) over pairs where v_i is not None and w_i > 0.

    TODO(keshav): exercise (docs/notes/M2.md). Delete the body, re-implement until
    tests/unit/test_metrics.py::TestWeightedAverage passes, then compare with
    docs/solutions/M2_weighted_average.py.

    Pairs with a missing value or a non-positive weight are excluded from *both* numerator and
    denominator (a loan with no remaining term must not dilute WAM). Returns 0 if nothing
    qualifies. Raises ValueError if the sequences differ in length. Result rounded half-even to
    10 decimal places.
    """
    if len(values) != len(weights):
        raise ValueError("values and weights must have the same length")
    num_ = ZERO
    den = ZERO
    for v, w in zip(values, weights, strict=True):
        if v is None or w <= ZERO:
            continue
        num_ += v * w
        den += w
    return ratio(num_, den)


@dataclass(frozen=True)
class Bucket:
    label: str
    lo: int  # inclusive days past due
    hi: int | None  # inclusive; None = no upper bound


# CarMax's Monthly Servicer's Certificate, line 74 a-d.
CARMAX_DPD_BUCKETS: tuple[Bucket, ...] = (
    Bucket("31-60", 31, 60),
    Bucket("61-90", 61, 90),
    Bucket("91-120", 91, 120),
    Bucket("121+", 121, None),
)


@dataclass(frozen=True)
class BucketResult:
    label: str
    count: int
    balance: Decimal


def delinquency_buckets(
    days_past_due: Sequence[int | None],
    balances: Sequence[Decimal],
    buckets: Sequence[Bucket] = CARMAX_DPD_BUCKETS,
) -> list[BucketResult]:
    """Count and balance of loans per days-past-due bucket.

    TODO(keshav): exercise (docs/notes/M2.md). Delete the body, re-implement until
    tests/unit/test_metrics.py::TestDelinquencyBuckets passes, then compare with
    docs/solutions/M2_delinquency_buckets.py.

    Only loans with balance > 0 are counted. A loan with missing days-past-due is in no bucket.
    Bucket bounds are inclusive. Buckets must not overlap (ValueError otherwise). Output keeps
    the order of ``buckets``.
    """
    if len(days_past_due) != len(balances):
        raise ValueError("days_past_due and balances must have the same length")
    ordered = sorted(buckets, key=lambda b: b.lo)
    for a, b in itertools.pairwise(ordered):
        if a.hi is None or a.hi >= b.lo:
            raise ValueError(f"buckets {a.label} and {b.label} overlap")
    counts = {b.label: 0 for b in buckets}
    sums = {b.label: ZERO for b in buckets}
    for d, bal in zip(days_past_due, balances, strict=True):
        if d is None or bal <= ZERO:
            continue
        for b in buckets:
            if d >= b.lo and (b.hi is None or d <= b.hi):
                counts[b.label] += 1
                sums[b.label] += bal
                break
    return [BucketResult(b.label, counts[b.label], sums[b.label]) for b in buckets]


# ------------------------------------------------------------------------------------------
# Named pool metrics (one function each)
# ------------------------------------------------------------------------------------------


def pool_balance_begin(df: pd.DataFrame) -> Decimal:
    """Σ reportingPeriodBeginningLoanBalanceAmount over all records (credit balances included)."""
    return sum(dec(df[BEGIN]), ZERO)


def pool_balance_end(df: pd.DataFrame) -> Decimal:
    """Σ reportingPeriodActualEndBalanceAmount over all records (credit balances included)."""
    return sum(dec(df[END]), ZERO)


def pool_balance_end_positive(df: pd.DataFrame) -> Decimal:
    """Σ max(end balance, 0): ending pool balance excluding credit balances."""
    return sum((b for b in dec(df[END]) if b > ZERO), ZERO)


def loan_count_active_end(df: pd.DataFrame) -> int:
    """Number of records with end balance > 0."""
    return sum(1 for b in dec(df[END]) if b > ZERO)


def loan_count_active_begin(df: pd.DataFrame) -> int:
    """Number of records with beginning balance > 0."""
    return sum(1 for b in dec(df[BEGIN]) if b > ZERO)


def principal_collected(df: pd.DataFrame) -> Decimal:
    """Σ actualPrincipalCollectedAmount (EX-103: net of reversals; includes some non-cash reductions)."""
    return sum(dec(df["actualPrincipalCollectedAmount"]), ZERO)


def interest_collected(df: pd.DataFrame) -> Decimal:
    """Σ actualInterestCollectedAmount."""
    return sum(dec(df["actualInterestCollectedAmount"]), ZERO)


def other_collected(df: pd.DataFrame) -> Decimal:
    """Σ actualOtherCollectedAmount (fees etc.)."""
    return sum(dec(df["actualOtherCollectedAmount"]), ZERO)


def scheduled_principal(df: pd.DataFrame) -> Decimal:
    """Σ scheduledPrincipalAmount over loans active at start (EX-103: from the *initial*
    amortization schedule, unaffected by actual payments)."""
    return sum(
        (
            s
            for s, b in zip(dec(df["scheduledPrincipalAmount"]), dec(df[BEGIN]), strict=True)
            if b > ZERO
        ),
        ZERO,
    )


def unscheduled_principal(df: pd.DataFrame) -> Decimal:
    """Σ max(principal collected − scheduled principal, 0) over loans active at start.

    A per-loan prepayment proxy: anything collected beyond the scheduled amount. Loans that
    paid less than scheduled contribute 0 (they don't offset other loans' prepayments).
    """
    total = ZERO
    for p, s, b in zip(
        dec(df["actualPrincipalCollectedAmount"]),
        dec(df["scheduledPrincipalAmount"]),
        dec(df[BEGIN]),
        strict=True,
    ):
        if b > ZERO and p > s:
            total += p - s
    return total


def other_principal_adjustments(df: pd.DataFrame) -> Decimal:
    """Σ otherPrincipalAdjustmentAmount (CarMax: only net increases, reported negative)."""
    return sum(dec(df["otherPrincipalAdjustmentAmount"]), ZERO)


def charged_off_principal(df: pd.DataFrame) -> tuple[int, Decimal]:
    """(count of loans with chargedoffPrincipalAmount > 0, Σ chargedoffPrincipalAmount)."""
    vals = [v for v in dec(df["chargedoffPrincipalAmount"]) if v != ZERO]
    return sum(1 for v in vals if v > ZERO), sum(vals, ZERO)


def recoveries(df: pd.DataFrame) -> tuple[int, Decimal]:
    """(count of loans with recoveredAmount > 0, Σ recoveredAmount): amounts received after a
    loan was previously charged off (Item 3(i)(2))."""
    vals = [v for v in dec(df["recoveredAmount"]) if v != ZERO]
    return sum(1 for v in vals if v > ZERO), sum(vals, ZERO)


def repossession_proceeds(df: pd.DataFrame) -> Decimal:
    """Σ repossessedProceedsAmount (net of repossession fees, Item 3(k)(1))."""
    return sum(dec(df["repossessedProceedsAmount"]), ZERO)


def net_losses(df: pd.DataFrame) -> Decimal:
    """charged-off principal − recoveries (both as defined above)."""
    return charged_off_principal(df)[1] - recoveries(df)[1]


def _active_end_mask(df: pd.DataFrame) -> list[bool]:
    return [b > ZERO for b in dec(df[END])]


def wac(df: pd.DataFrame, weight: str = END) -> Decimal:
    """Weighted average coupon = Σ(rate_i × w_i) / Σ w_i, rate = reportingPeriodInterestRatePercentage,
    w = ``weight`` balance column (default end balance), over loans with w > 0."""
    return weighted_average(num(df["reportingPeriodInterestRatePercentage"]), dec(df[weight]))


def wa_original_term(df: pd.DataFrame, weight: str = END) -> Decimal:
    """Σ(originalLoanTerm_i × w_i) / Σ w_i over loans with w > 0 (months)."""
    return weighted_average(num(df["originalLoanTerm"]), dec(df[weight]))


def wa_remaining_term(df: pd.DataFrame, weight: str = END) -> Decimal:
    """WAM: Σ(remainingTermToMaturityNumber_i × w_i) / Σ w_i over loans with w > 0 and a
    reported remaining term (months)."""
    return weighted_average(num(df["remainingTermToMaturityNumber"]), dec(df[weight]))


def wa_credit_score(df: pd.DataFrame) -> Decimal:
    """Σ(score_i × end_i) / Σ end_i over active loans with a numeric obligorCreditScore
    ("NONE" and other non-numeric values excluded)."""
    return weighted_average(num(df["obligorCreditScore"]), dec(df[END]))


def delinquency(
    df: pd.DataFrame, buckets: Sequence[Bucket] = CARMAX_DPD_BUCKETS
) -> list[BucketResult]:
    """Delinquency buckets on currentDelinquencyStatus (days past due), end balance, active loans."""
    dpd = [None if _missing(v) else int(v) for v in df["currentDelinquencyStatus"]]
    return delinquency_buckets(dpd, dec(df[END]), buckets)


def concentration(
    df: pd.DataFrame, field: str, top_n: int = 5
) -> list[tuple[str, int, Decimal, Decimal]]:
    """Top-N values of ``field`` by end balance among active loans:
    (value, loan count, balance, share of active end balance). Ties broken by value."""
    totals: dict[str, tuple[int, Decimal]] = {}
    pool = ZERO
    for v, b in zip(df[field], dec(df[END]), strict=True):
        if b <= ZERO:
            continue
        key = "(missing)" if _missing(v) else str(v)
        c, s = totals.get(key, (0, ZERO))
        totals[key] = (c + 1, s + b)
        pool += b
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1][1], kv[0]))[:top_n]
    return [(k, c, s, ratio(s, pool)) for k, (c, s) in ranked]


def largest_loan_share(df: pd.DataFrame) -> Decimal:
    """Largest single loan's end balance / active end balance. (The tape has no obligor ID,
    so obligor concentration can only be measured per loan.)"""
    bals = [b for b in dec(df[END]) if b > ZERO]
    return ratio(max(bals, default=ZERO), sum(bals, ZERO))


def extended_balance(df: pd.DataFrame) -> tuple[int, Decimal]:
    """(count, Σ beginning balance) of loans with paymentExtendedNumber > 0 this period."""
    n, s = 0, ZERO
    for e, b in zip(df["paymentExtendedNumber"], dec(df[BEGIN]), strict=True):
        if not _missing(e) and int(e) > 0:
            n += 1
            s += b
    return n, s


# ------------------------------------------------------------------------------------------
# All metrics for one period
# ------------------------------------------------------------------------------------------


class MetricValue(BaseModel):
    metric: str
    value: Decimal
    unit: str  # USD | count | ratio | months | score
    formula: str
    group: str = ""


def compute_pool_metrics(df: pd.DataFrame) -> list[MetricValue]:
    """Every metric for one period's tape, in a stable order. Metric names are the canonical
    names the reconciler (M3) maps servicer-report lines onto."""
    out: list[MetricValue] = []

    def add(metric: str, value: Decimal | int, unit: str, fn: Any, group: str) -> None:
        doc = (fn.__doc__ or "").strip().split("\n\n")[0]
        out.append(
            MetricValue(
                metric=metric,
                value=Decimal(value),
                unit=unit,
                formula=" ".join(doc.split()),
                group=group,
            )
        )

    add("pool_balance_begin", pool_balance_begin(df), "USD", pool_balance_begin, "balance")
    add("pool_balance_end", pool_balance_end(df), "USD", pool_balance_end, "balance")
    add(
        "pool_balance_end_positive",
        pool_balance_end_positive(df),
        "USD",
        pool_balance_end_positive,
        "balance",
    )
    add(
        "loan_count_active_begin",
        loan_count_active_begin(df),
        "count",
        loan_count_active_begin,
        "balance",
    )
    add(
        "loan_count_active_end",
        loan_count_active_end(df),
        "count",
        loan_count_active_end,
        "balance",
    )
    add("principal_collected", principal_collected(df), "USD", principal_collected, "collections")
    add("scheduled_principal", scheduled_principal(df), "USD", scheduled_principal, "collections")
    add(
        "unscheduled_principal",
        unscheduled_principal(df),
        "USD",
        unscheduled_principal,
        "collections",
    )
    add("interest_collected", interest_collected(df), "USD", interest_collected, "collections")
    add("other_collected", other_collected(df), "USD", other_collected, "collections")
    add(
        "other_principal_adjustments",
        other_principal_adjustments(df),
        "USD",
        other_principal_adjustments,
        "collections",
    )
    n_co, co = charged_off_principal(df)
    add("charged_off_principal", co, "USD", charged_off_principal, "losses")
    add("charged_off_count", n_co, "count", charged_off_principal, "losses")
    n_rec, rec = recoveries(df)
    add("recoveries", rec, "USD", recoveries, "losses")
    add("recoveries_count", n_rec, "count", recoveries, "losses")
    add("repossession_proceeds", repossession_proceeds(df), "USD", repossession_proceeds, "losses")
    add("net_losses", net_losses(df), "USD", net_losses, "losses")
    add(
        "net_loss_ratio_begin",
        ratio(net_losses(df), pool_balance_begin(df)),
        "ratio",
        net_losses,
        "losses",
    )
    total_cnt, total_bal = 0, ZERO
    for b in delinquency(df):
        key = b.label.replace("-", "_").replace("+", "_plus")
        add(f"dpd_{key}_count", b.count, "count", delinquency, "delinquency")
        add(f"dpd_{key}_balance", b.balance, "USD", delinquency, "delinquency")
        total_cnt += b.count
        total_bal += b.balance
    add("dpd_total_count", total_cnt, "count", delinquency, "delinquency")
    add("dpd_total_balance", total_bal, "USD", delinquency, "delinquency")
    add(
        "dpd_total_pct_of_pool_end",
        ratio(total_bal, pool_balance_end(df)),
        "ratio",
        delinquency,
        "delinquency",
    )
    add("wac", wac(df), "ratio", wac, "weighted_averages")
    add("wa_original_term", wa_original_term(df), "months", wa_original_term, "weighted_averages")
    add(
        "wa_remaining_term", wa_remaining_term(df), "months", wa_remaining_term, "weighted_averages"
    )
    add("wa_credit_score", wa_credit_score(df), "score", wa_credit_score, "weighted_averages")
    n_ext, ext = extended_balance(df)
    add("extended_count", n_ext, "count", extended_balance, "servicing")
    add("extended_balance", ext, "USD", extended_balance, "servicing")
    add("largest_loan_share", largest_loan_share(df), "ratio", largest_loan_share, "concentration")
    for i, (state, _c, _s, share) in enumerate(
        concentration(df, "obligorGeographicLocation", 5), 1
    ):
        add(f"state_top{i}_share", share, "ratio", concentration, f"concentration:{state}")
    return out
