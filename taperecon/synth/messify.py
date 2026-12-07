"""Turn a clean cracked tape into a realistic, seeded "servicer CSV" with ground truth.

Mess applied (each choice drawn from ``random.Random(seed)``):
* header renames in one of several styles (abbreviated, verbose, snake, ALL CAPS, and
  *opaque* ``Col_17`` names that only value fingerprints can resolve);
* column order shuffled; junk columns added (batch ids, notes, constants, row numbers);
* dates in mixed formats (MM/DD/YYYY, YYYY-MM-DD, DD-Mon-YY, YYYYMM for month fields);
* money as "$1,234.50" strings; rates as "5.20%" strings or percent numbers (5.2) or decimals;
* a split field (origination date -> month + year columns) and a merged field
  (make + model -> "Vehicle").

Ground truth: ``MessyTape.truth`` maps each messy column to its canonical field (or None for
junk), plus the transform needed to recover canonical values.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pandas as pd

# Canonical fields carried into the messy tape, with the kind of mess they can receive.
FIELDS: dict[str, str] = {
    "assetNumber": "id",
    "originationDate": "month",
    "originalLoanAmount": "money",
    "originalLoanTerm": "int",
    "loanMaturityDate": "month",
    "originalInterestRatePercentage": "rate",
    "reportingPeriodInterestRatePercentage": "rate",
    "vehicleNewUsedCode": "code",
    "vehicleModelYear": "text",
    "vehicleValueAmount": "money",
    "obligorCreditScore": "text",
    "obligorGeographicLocation": "text",
    "paymentToIncomePercentage": "rate",
    "remainingTermToMaturityNumber": "int",
    "reportingPeriodBeginningLoanBalanceAmount": "money",
    "reportingPeriodActualEndBalanceAmount": "money",
    "actualPrincipalCollectedAmount": "money",
    "actualInterestCollectedAmount": "money",
    "scheduledPrincipalAmount": "money",
    "currentDelinquencyStatus": "int",
    "coObligorIndicator": "bool",
    "interestPaidThroughDate": "date",
}

# Header vocabularies per style. Several plausible servicer spellings per field.
STYLES: dict[str, dict[str, list[str]]] = {
    "abbrev": {
        "assetNumber": ["Loan ID", "Acct No", "LoanNum"],
        "originationDate": ["Orig Dt", "Orig Date"],
        "originalLoanAmount": ["Orig Amt", "Orig Bal"],
        "originalLoanTerm": ["Orig Term", "Term"],
        "loanMaturityDate": ["Mat Dt", "Maturity"],
        "originalInterestRatePercentage": ["Orig Rate", "Orig APR"],
        "reportingPeriodInterestRatePercentage": ["Curr Rate", "APR"],
        "vehicleNewUsedCode": ["N/U", "New/Used"],
        "vehicleModelYear": ["Yr", "MY"],
        "vehicleValueAmount": ["Veh Val", "Sale Price"],
        "obligorCreditScore": ["FICO", "Score"],
        "obligorGeographicLocation": ["St", "State"],
        "paymentToIncomePercentage": ["PTI", "PTI %"],
        "remainingTermToMaturityNumber": ["Rem Term", "RemTerm"],
        "reportingPeriodBeginningLoanBalanceAmount": ["Beg Bal", "BOP Bal"],
        "reportingPeriodActualEndBalanceAmount": ["End Bal", "EOP Bal", "Curr Bal"],
        "actualPrincipalCollectedAmount": ["Prin Coll", "Prin Pd"],
        "actualInterestCollectedAmount": ["Int Coll", "Int Pd"],
        "scheduledPrincipalAmount": ["Sched Prin", "Sch Prin"],
        "currentDelinquencyStatus": ["DPD", "Days Dlq"],
        "coObligorIndicator": ["CoBorr", "Co-Obl"],
        "interestPaidThroughDate": ["Paid Thru", "PTD"],
    },
    "verbose": {
        "assetNumber": ["Account Number"],
        "originationDate": ["Contract Origination Date"],
        "originalLoanAmount": ["Amount Financed"],
        "originalLoanTerm": ["Original Term (Months)"],
        "loanMaturityDate": ["Final Payment Date"],
        "originalInterestRatePercentage": ["Original Contract Rate"],
        "reportingPeriodInterestRatePercentage": ["Current Annual Percentage Rate"],
        "vehicleNewUsedCode": ["Vehicle Condition"],
        "vehicleModelYear": ["Vehicle Model Year"],
        "vehicleValueAmount": ["Vehicle Sales Price"],
        "obligorCreditScore": ["Borrower Credit Score"],
        "obligorGeographicLocation": ["Borrower State"],
        "paymentToIncomePercentage": ["Payment to Income Ratio"],
        "remainingTermToMaturityNumber": ["Months Remaining"],
        "reportingPeriodBeginningLoanBalanceAmount": ["Principal Balance - Beginning"],
        "reportingPeriodActualEndBalanceAmount": ["Principal Balance - Ending"],
        "actualPrincipalCollectedAmount": ["Principal Received"],
        "actualInterestCollectedAmount": ["Interest Received"],
        "scheduledPrincipalAmount": ["Scheduled Principal Due"],
        "currentDelinquencyStatus": ["Days Past Due"],
        "coObligorIndicator": ["Co-Borrower Flag"],
        "interestPaidThroughDate": ["Interest Paid-Through Date"],
    },
}

JUNK = ["Batch ID", "Notes", "Servicer Code", "Row #", "Extract Timestamp", "Branch", "Pool Tag"]


@dataclass
class ColumnTruth:
    canonical: str | None  # None = junk
    transform: str  # e.g. "money_str", "rate_pct_str", "date:%m/%d/%Y", "split_month", "merge_make_model", "none"


@dataclass
class MessyTape:
    df: pd.DataFrame  # all values as strings, like a CSV
    truth: dict[str, ColumnTruth] = field(default_factory=dict)
    seed: int = 0


def _fmt_money(v: Any, rng: random.Random) -> str:
    if v is None or v is pd.NA:
        return ""
    d = Decimal(str(v)).quantize(Decimal("0.01"))
    return f"${d:,.2f}" if rng.random() < 0.9 else f"{d:.2f}"


def _fmt_date(d: Any, fmt: str) -> str:
    if d is None or d is pd.NA or (isinstance(d, float) and d != d):
        return ""
    return str(pd.Timestamp(d).strftime(fmt))


def _junk_value(kind: str, i: int, seed: int, rng: random.Random) -> str:
    if kind == "Batch ID":
        return f"B{seed:04d}"
    if kind == "Notes":
        return rng.choice(["", "", "call back", "paid via ACH"])
    if kind == "Row #":
        return str(i + 1)
    if kind == "Branch":
        return rng.choice(["East", "West", "Central"])
    return {
        "Servicer Code": "SVC01",
        "Extract Timestamp": "2026-11-05 02:13:00",
        "Pool Tag": "POOL-A",
    }[kind]


def messify(
    clean: pd.DataFrame, seed: int, n_rows: int | None = None, opaque_rate: float = 0.25
) -> MessyTape:
    rng = random.Random(seed)
    df = clean.sample(n=min(n_rows or len(clean), len(clean)), random_state=seed).reset_index(
        drop=True
    )
    out: dict[str, list[str]] = {}
    truth: dict[str, ColumnTruth] = {}
    used: set[str] = set()
    opaque_i = rng.randint(3, 20)

    def header(canonical: str) -> str:
        nonlocal opaque_i
        if rng.random() < opaque_rate:
            opaque_i += 1
            name = f"Col_{opaque_i}"
        else:
            style = rng.choice(list(STYLES))
            base = rng.choice(STYLES[style][canonical])
            name = rng.choice(
                [
                    base,
                    base.upper(),
                    base.lower().replace(" ", "_").replace("-", "_").replace("/", "_"),
                ]
            )
        while name in used:
            name += "_"
        used.add(name)
        return name

    for canonical, kind in FIELDS.items():
        col = df[canonical]
        if canonical == "originationDate" and rng.random() < 0.3:  # split field
            m, y = header(canonical) + " Mo", header(canonical) + " Yr"
            out[m] = [_fmt_date(v, "%m") for v in col]
            out[y] = [_fmt_date(v, "%Y") for v in col]
            truth[m] = ColumnTruth(canonical, "split_month")
            truth[y] = ColumnTruth(canonical, "split_year")
            continue
        h = header(canonical)
        if kind == "money":
            out[h], tr = [_fmt_money(v, rng) for v in col], "money_str"
        elif kind == "rate":
            style = rng.choice(["pct_str", "pct_num", "decimal"])
            if style == "pct_str":
                out[h] = [
                    "" if v is None or v is pd.NA else f"{Decimal(str(v)) * 100:.2f}%" for v in col
                ]
            elif style == "pct_num":
                out[h] = [
                    "" if v is None or v is pd.NA else f"{Decimal(str(v)) * 100:.2f}" for v in col
                ]
            else:
                out[h] = ["" if v is None or v is pd.NA else str(v) for v in col]
            tr = f"rate_{style}"
        elif kind in ("date", "month"):
            fmt = rng.choice(
                ["%m/%d/%Y", "%Y-%m-%d", "%d-%b-%y"]
                if kind == "date"
                else ["%m/%Y", "%Y%m", "%Y-%m-%d", "%b %Y"]
            )
            out[h], tr = [_fmt_date(v, fmt) for v in col], f"date:{fmt}"
        elif kind == "bool":
            yes, no = rng.choice([("Y", "N"), ("TRUE", "FALSE"), ("1", "0"), ("Yes", "No")])
            out[h], tr = (
                ["" if v is None or v is pd.NA else (yes if bool(v) else no) for v in col],
                f"bool:{yes}/{no}",
            )
        elif kind == "code" and canonical == "vehicleNewUsedCode" and rng.random() < 0.5:
            out[h], tr = (
                [{"1": "NEW", "2": "USED"}.get(str(v), "") for v in col],
                "code_map:NEW=1,USED=2",
            )
        else:
            out[h], tr = (
                [
                    "" if v is None or v is pd.NA or (isinstance(v, float) and v != v) else str(v)
                    for v in col
                ],
                "none",
            )
        truth[h] = ColumnTruth(canonical, tr)

    for j in rng.sample(JUNK, k=rng.randint(2, 4)):  # junk columns
        out[j] = [_junk_value(j, i, seed, rng) for i in range(len(df))]
        truth[j] = ColumnTruth(None, "drop")

    cols = list(out)
    rng.shuffle(cols)
    return MessyTape(
        df=pd.DataFrame({c: out[c] for c in cols}), truth={c: truth[c] for c in cols}, seed=seed
    )
