"""Seeded corruptor: inject realistic, labelled errors into a clean tape (and its report).

Every injection returns a ground-truth ``ErrorLabel`` {error_id, type, loan_ids, field,
original, corrupted}. Injections only touch *active* loans (end balance > 0) unless the error
type needs otherwise, and never reuse a loan, so labels are unambiguous.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

import pandas as pd
from pydantic import BaseModel

ErrorType = Literal[
    "status_flip",  # delinquent loan reported as current (dpd -> 0)
    "balance_typo",  # two adjacent digits of the end balance transposed
    "duplicate_row",  # a loan's record appears twice
    "missing_loan",  # an active loan's record removed from this month
    "chargeoff_not_removed",  # charge-off recorded but end balance left at begin balance
    "rate_as_percent",  # 0.0649 entered as 6.49
]
ERROR_TYPES: tuple[ErrorType, ...] = (
    "status_flip",
    "balance_typo",
    "duplicate_row",
    "missing_loan",
    "chargeoff_not_removed",
    "rate_as_percent",
)

END = "reportingPeriodActualEndBalanceAmount"
BEGIN = "reportingPeriodBeginningLoanBalanceAmount"


class ErrorLabel(BaseModel):
    error_id: str
    type: str
    loan_ids: list[str]
    field: str | None
    original: str | None
    corrupted: str | None


@dataclass
class Corrupted:
    df: pd.DataFrame
    labels: list[ErrorLabel]
    seed: int


def _get(df: pd.DataFrame, i: int, col: str) -> Any:
    return df.at[i, col]


def _set(df: pd.DataFrame, i: int, col: str, value: Any) -> None:
    df.loc[i, col] = value


def _dpd(df: pd.DataFrame, i: int) -> int:
    v = _get(df, i, "currentDelinquencyStatus")
    return -1 if v is None or pd.isna(v) else int(v)


def _transpose_digits(d: Decimal, rng: random.Random) -> Decimal | None:
    s = f"{d:.2f}"
    idx = [
        i for i in range(len(s) - 1) if s[i].isdigit() and s[i + 1].isdigit() and s[i] != s[i + 1]
    ]
    if not idx:
        return None
    i = rng.choice(idx)
    t = s[:i] + s[i + 1] + s[i] + s[i + 2 :]
    return Decimal(t)


def corrupt(
    clean: pd.DataFrame, seed: int, n_errors: int = 6, types: tuple[ErrorType, ...] = ERROR_TYPES
) -> Corrupted:
    """Inject ``n_errors`` errors, cycling through ``types`` in a seeded order."""
    rng = random.Random(seed)
    df = clean.copy().reset_index(drop=True)
    active = [
        i for i, b in enumerate(df[END]) if b is not None and b is not pd.NA and Decimal(b) > 0
    ]
    delinquent = [
        i
        for i in active
        if _get(df, i, "currentDelinquencyStatus") is not None
        and not pd.isna(_get(df, i, "currentDelinquencyStatus"))
        and int(_get(df, i, "currentDelinquencyStatus")) >= 31
    ]
    used: set[int] = set()
    labels: list[ErrorLabel] = []
    drop_rows: list[int] = []
    dup_rows: list[int] = []
    order = [types[i % len(types)] for i in range(n_errors)]
    rng.shuffle(order)

    def pick(pool: list[int]) -> int | None:
        cand = [i for i in pool if i not in used]
        if not cand:
            return None
        i = rng.choice(cand)
        used.add(i)
        return i

    for k, et in enumerate(order):
        eid = f"E{seed}-{k}"
        i = pick(delinquent if et == "status_flip" else active)
        if i is None:
            continue
        a = str(_get(df, i, "assetNumber"))
        if et == "status_flip":
            orig = _get(df, i, "currentDelinquencyStatus")
            _set(df, i, "currentDelinquencyStatus", 0)
            labels.append(
                ErrorLabel(
                    error_id=eid,
                    type=et,
                    loan_ids=[a],
                    field="currentDelinquencyStatus",
                    original=str(orig),
                    corrupted="0",
                )
            )
        elif et == "balance_typo":
            orig_b = Decimal(_get(df, i, END))
            new = _transpose_digits(orig_b, rng)
            if new is None:
                continue
            _set(df, i, END, new)
            labels.append(
                ErrorLabel(
                    error_id=eid,
                    type=et,
                    loan_ids=[a],
                    field=END,
                    original=str(orig_b),
                    corrupted=str(new),
                )
            )
        elif et == "duplicate_row":
            dup_rows.append(i)
            labels.append(
                ErrorLabel(
                    error_id=eid, type=et, loan_ids=[a], field=None, original=None, corrupted=None
                )
            )
        elif et == "missing_loan":
            drop_rows.append(i)
            labels.append(
                ErrorLabel(
                    error_id=eid, type=et, loan_ids=[a], field=None, original=None, corrupted=None
                )
            )
        elif et == "chargeoff_not_removed":
            begin = Decimal(_get(df, i, BEGIN)) if _get(df, i, BEGIN) is not None else Decimal(0)
            orig_end = _get(df, i, END)
            _set(df, i, "chargedoffPrincipalAmount", begin)
            _set(df, i, "actualPrincipalCollectedAmount", Decimal(0))
            _set(df, i, "otherPrincipalAdjustmentAmount", Decimal(0))
            _set(df, i, END, begin)
            labels.append(
                ErrorLabel(
                    error_id=eid,
                    type=et,
                    loan_ids=[a],
                    field=END,
                    original=str(orig_end),
                    corrupted=str(begin),
                )
            )
        elif et == "rate_as_percent":
            orig_r = Decimal(_get(df, i, "reportingPeriodInterestRatePercentage"))
            _set(df, i, "reportingPeriodInterestRatePercentage", orig_r * 100)
            labels.append(
                ErrorLabel(
                    error_id=eid,
                    type=et,
                    loan_ids=[a],
                    field="reportingPeriodInterestRatePercentage",
                    original=str(orig_r),
                    corrupted=str(orig_r * 100),
                )
            )
    if dup_rows:
        df = pd.concat([df, df.loc[dup_rows]], ignore_index=True)
    if drop_rows:
        df = df.drop(index=drop_rows).reset_index(drop=True)
    df = df.sample(frac=1.0, random_state=seed).reset_index(drop=True)  # hide positions
    return Corrupted(df=df, labels=labels, seed=seed)


def corrupt_report_figure(
    reported: Decimal, active_balances: dict[str, Decimal], seed: int, n_loans: int = 3
) -> tuple[Decimal, ErrorLabel]:
    """Shift a reported pool balance by the balance of ``n_loans`` random active loans
    (e.g. loans the servicer still counts after payoff). Returns the corrupted figure and label."""
    rng = random.Random(seed)
    ids = rng.sample(sorted(active_balances), n_loans)
    delta = sum((active_balances[i] for i in ids), Decimal(0))
    return reported + delta, ErrorLabel(
        error_id=f"R{seed}",
        type="report_off_by_loans",
        loan_ids=sorted(ids),
        field="pool_balance_end",
        original=str(reported),
        corrupted=str(reported + delta),
    )


def to_records(labels: list[ErrorLabel]) -> list[dict[str, Any]]:
    return [x.model_dump() for x in labels]
