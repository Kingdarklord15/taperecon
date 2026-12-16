"""Column Mapping Agent: map messy servicer columns onto canonical Schedule AL fields.

Pipeline (shared by the deterministic baseline and the LLM mapper):

1. **Fingerprint** every messy column: which parsers succeed (money, percent, number, date
   formats, booleans), value ranges after the implied transform, distinct counts, patterns.
2. **Propose** a mapping column -> (canonical field | None, transform, confidence, reason).
   Baseline: name similarity (generic finance abbreviations) + fingerprint compatibility with
   profiles learned from a clean tape, solved as an assignment problem (Hungarian).
   LLM: reads headers, sample values and fingerprints; returns a validated ``MappingSet``.
3. **Validate by code**: apply the transform and require a high parse rate and values inside
   the canonical field's observed range. Failures or low confidence go to a human.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from scipy.optimize import linear_sum_assignment

from taperecon.llm.client import LLMClient, Prompt, Usage, structured_call
from taperecon.synth.messify import FIELDS

DATE_FORMATS = ["%m/%d/%Y", "%Y-%m-%d", "%d-%b-%y", "%m/%Y", "%Y%m", "%b %Y", "%m-%d-%Y"]
Transform = str  # "none" | "money_str" | "rate_pct_str" | "rate_pct_num" | "rate_decimal" | "date:<fmt>" | "bool" | "code_map" | "split_month" | "split_year" | "drop"

# Generic finance/servicing abbreviations (industry-standard, not specific to any dataset).
ABBREV = {
    "amt": "amount",
    "bal": "balance",
    "orig": "original origination",
    "prin": "principal",
    "int": "interest",
    "dt": "date",
    "pd": "paid",
    "coll": "collected",
    "sched": "scheduled",
    "sch": "scheduled",
    "rem": "remaining",
    "curr": "current",
    "dlq": "delinquent delinquency",
    "veh": "vehicle",
    "st": "state geographic location",
    "yr": "year",
    "my": "model year",
    "pti": "payment income",
    "apr": "interest rate percentage",
    "fico": "credit score",
    "beg": "beginning",
    "bop": "beginning",
    "eop": "ending end",
    "end": "ending end",
    "mat": "maturity",
    "acct": "account asset number",
    "no": "number",
    "num": "number",
    "id": "number asset",
    "dpd": "days past due delinquency status",
    "n/u": "new used",
    "coborr": "co obligor",
    "obl": "obligor",
    "thru": "through",
    "ptd": "paid through date",
    "val": "value",
    "borrower": "obligor",
    "financed": "amount loan",
    "condition": "new used",
}


def parse_currency(text: str) -> Decimal | None:
    """'$1,234.50' -> Decimal('1234.50'); '1234.5' -> Decimal('1234.5'); '(12.00)' -> -12.00;
    '' or non-numeric -> None.

    TODO(keshav): exercise (docs/notes/M6.md). Delete the body, re-implement until
    tests/unit/test_mapping.py::TestParseCurrency passes, then compare with
    docs/solutions/M6_parse_currency.py.
    """
    t = text.strip().replace(",", "").replace("$", "").replace(" ", "")
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.startswith("-"):
        neg, t = True, t[1:]
    if not re.fullmatch(r"\d+(\.\d+)?", t):
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if neg else d


def _tokens(name: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    raw = re.split(r"[^A-Za-z/]+", s.lower())
    out: list[str] = []
    for t in raw:
        if not t:
            continue
        out += ABBREV.get(t, t).split()
    return out


def name_similarity(messy: str, canonical: str) -> float:
    """TODO(keshav): exercise (docs/notes/M6.md); solution in docs/solutions/M6_name_similarity.py.

    Similarity in [0, 1] between a messy header and a canonical field name: the max of
    token-set Jaccard (after abbreviation expansion) and character-sequence ratio."""
    a, b = set(_tokens(messy)), set(_tokens(canonical))
    jac = len(a & b) / len(a | b) if a | b else 0.0
    seq = SequenceMatcher(None, " ".join(sorted(a)), " ".join(sorted(b))).ratio()
    return max(jac, 0.8 * seq)


# ------------------------------------------------------------------------------------------
# Fingerprints
# ------------------------------------------------------------------------------------------


class Fingerprint(BaseModel):
    column: str
    n: int
    non_empty: float
    money_rate: float  # parsable as currency
    has_dollar: float
    has_percent: float
    numeric_rate: float
    int_like: float
    date_format: str | None
    date_rate: float
    bool_like: bool
    distinct: int
    median: float | None
    p01: float | None
    p99: float | None
    id_like: float  # long base64-ish tokens
    state_like: float  # two upper-case letters
    month_like: bool  # 1..12 only
    year_like: bool  # 4-digit 1980..2040 only
    samples: list[str]
    date_median_month: int | None = None  # year*12+month of the median parsed date
    value_set: list[str] = Field(default_factory=list)  # up to 6 distinct upper-cased values


def fingerprint(col: pd.Series, name: str) -> Fingerprint:
    vals = [str(v) for v in col.tolist()]
    ne = [v for v in vals if v.strip()]
    n = len(vals) or 1
    k = len(ne) or 1
    money = [parse_currency(v.rstrip("%")) for v in ne]
    nums = [float(m) for m in money if m is not None]
    date_fmt, date_rate = None, 0.0
    for fmt in DATE_FORMATS:
        r = _date_share(ne[:200], fmt)
        if r > date_rate:
            date_fmt, date_rate = fmt, r
    distinct = len(set(ne))
    up = {v.upper() for v in ne}
    dmm = None
    if date_fmt:
        months = sorted(
            d.year * 12 + d.month
            for d in (datetime.strptime(v, date_fmt) for v in ne[:500] if _parses(v, date_fmt))
        )
        dmm = months[len(months) // 2] if months else None
    arr = np.array(nums) if nums else None
    return Fingerprint(
        column=name,
        n=len(vals),
        non_empty=len(ne) / n,
        money_rate=len(nums) / k,
        has_dollar=sum("$" in v for v in ne) / k,
        has_percent=sum(v.endswith("%") for v in ne) / k,
        numeric_rate=len(nums) / k,
        int_like=sum(float(x).is_integer() for x in nums) / k if nums else 0.0,
        date_format=date_fmt,
        date_rate=date_rate,
        bool_like=0 < distinct <= 2 and up <= {"Y", "N", "TRUE", "FALSE", "1", "0", "YES", "NO"},
        distinct=distinct,
        median=float(np.median(arr)) if arr is not None else None,
        p01=float(np.quantile(arr, 0.01)) if arr is not None else None,
        p99=float(np.quantile(arr, 0.99)) if arr is not None else None,
        id_like=sum(bool(re.fullmatch(r"[A-Za-z0-9+/=]{16,}", v)) for v in ne) / k,
        state_like=sum(bool(re.fullmatch(r"[A-Z]{2}", v)) for v in ne) / k,
        month_like=bool(nums)
        and all(1 <= x <= 12 and float(x).is_integer() for x in nums)
        and len(ne[0]) <= 2,
        year_like=bool(nums)
        and all(1980 <= x <= 2040 and float(x).is_integer() for x in nums)
        and all(len(v) == 4 for v in ne[:50]),
        samples=ne[:5],
        date_median_month=dmm,
        value_set=sorted(up)[:6] if distinct <= 6 else [],
    )


def _parses(v: str, fmt: str) -> bool:
    try:
        datetime.strptime(v, fmt)
        return True
    except ValueError:
        return False


def _date_share(values: list[str], fmt: str) -> float:
    """Share of ``values`` that are dates in ``fmt``, or 0 if 90% or fewer are.

    It gives up as soon as 90% is out of reach. Most columns aren't dates, so trying every value
    against every format would be the slowest part of a fingerprint.
    """
    n = len(values)
    failed = 0
    for v in values:
        if not _parses(v, fmt):
            failed += 1
            if (n - failed) / n <= 0.9:
                return 0.0
    return (n - failed) / n if n else 0.0


class FieldProfile(BaseModel):
    field: str
    kind: str
    lo: float | None = None
    hi: float | None = None


def build_profiles(clean: pd.DataFrame) -> dict[str, FieldProfile]:
    """Observed value ranges (1st-99th percentile, widened 20%) per canonical field."""
    out = {}
    for f, kind in FIELDS.items():
        lo = hi = None
        if kind in ("date", "month"):
            d = [
                v
                for v in clean[f].tolist()
                if v is not None and v is not pd.NA and not (isinstance(v, float) and v != v)
            ]
            if d:
                mm = sorted(x.year * 12 + x.month for x in d)
                lo, hi = float(mm[len(mm) // 100]) - 6, float(mm[-1 - len(mm) // 100]) + 6
        if kind in ("money", "rate", "int"):
            x = pd.to_numeric(
                clean[f]
                .astype("object")
                .map(lambda v: None if v is None or v is pd.NA else float(v)),
                errors="coerce",
            ).dropna()
            if len(x):
                q1, q99 = float(x.quantile(0.01)), float(x.quantile(0.99))
                span = max(q99 - q1, abs(q99) * 0.1, 1e-6)
                lo, hi = q1 - 0.2 * span, q99 + 0.2 * span
        out[f] = FieldProfile(field=f, kind=kind, lo=lo, hi=hi)
    return out


def _infer_transform(fp: Fingerprint, prof: FieldProfile) -> tuple[Transform, float]:
    """Best transform for mapping ``fp`` onto ``prof`` and a compatibility score in [0, 1]."""
    k = prof.kind
    if fp.non_empty == 0:
        return "none", 0.0
    if k == "id":
        return "none", fp.id_like
    if k == "bool":
        return "bool", 1.0 if fp.bool_like else 0.0
    if k == "code":
        vs = set(fp.value_set)
        if vs and vs <= {"NEW", "USED"}:
            return "code_map", 0.9
        if vs and vs <= {"1", "2"} and fp.numeric_rate > 0.99:
            return "none", 0.8 if "2" in vs else 0.4
        return "none", 0.0
    if k in ("date", "month"):
        if fp.month_like:
            return "split_month", 0.7 if k == "month" else 0.0
        if fp.year_like and k == "month":
            return "split_year", 0.5
        if fp.date_format:
            day_fmt = "%d" in fp.date_format
            in_rng = 1.0
            if prof.lo is not None and prof.hi is not None and fp.date_median_month is not None:
                in_rng = 1.0 if prof.lo <= fp.date_median_month <= prof.hi else 0.1
            return f"date:{fp.date_format}", fp.date_rate * in_rng * (
                1.0 if day_fmt == (k == "date") else 0.6
            )
        return "none", 0.0
    if k == "text":
        if prof.field == "obligorGeographicLocation":
            return "none", fp.state_like
        if prof.field == "vehicleModelYear":
            return "none", 0.9 if fp.year_like else 0.0
        if prof.field == "obligorCreditScore":
            ok = fp.numeric_rate > 0.9 and fp.median is not None and 300 <= fp.median <= 900
            return "none", 0.9 if ok else 0.0
        return "none", 0.0
    if fp.numeric_rate < 0.9 or fp.median is None or prof.lo is None or prof.hi is None:
        return "none", 0.0
    lo, hi = prof.lo, prof.hi

    def in_range(scale: float) -> float:
        assert fp.p01 is not None and fp.p99 is not None and fp.median is not None
        pts = [fp.p01 * scale, fp.median * scale, fp.p99 * scale]
        return sum(lo <= p <= hi for p in pts) / 3

    if k == "money":
        return "money_str", in_range(1.0) * (
            1.0 if fp.int_like < 0.95 or fp.has_dollar > 0 else 0.5
        )
    if k == "int":
        return "none", in_range(1.0) * (1.0 if fp.int_like > 0.98 and fp.has_dollar == 0 else 0.2)
    if k == "rate":
        if fp.has_percent > 0.5:
            return "rate_pct_str", in_range(0.01)
        a, b = in_range(1.0), in_range(0.01)
        return ("rate_decimal", a) if a >= b else ("rate_pct_num", b * 0.9)
    return "none", 0.0


# ------------------------------------------------------------------------------------------
# Mapping
# ------------------------------------------------------------------------------------------


class ColumnMapping(BaseModel):
    source: str
    canonical: str | None
    transform: Transform = "none"
    confidence: float = Field(ge=0, le=1)
    reason: str = ""
    needs_review: bool = False


class MappingSet(BaseModel):
    mappings: list[ColumnMapping]


def baseline_map(
    messy: pd.DataFrame,
    profiles: dict[str, FieldProfile],
    mode: Literal["combined", "name", "fingerprint"] = "combined",
    accept: float = 0.45,
) -> list[ColumnMapping]:
    cols = list(messy.columns)
    fps = {c: fingerprint(messy[c], c) for c in cols}
    fields = list(profiles)
    # split date columns may share one canonical field: give originationDate two slots
    slots = [*fields, "originationDate"]
    score = np.zeros((len(cols), len(slots)))
    trans: dict[tuple[int, int], Transform] = {}
    for i, c in enumerate(cols):
        for j, f in enumerate(slots):
            tr, fp_s = _infer_transform(fps[c], profiles[f])
            nm = name_similarity(c, f)
            s = {
                "combined": 0.45 * nm + 0.55 * fp_s if fp_s > 0 else 0.0,
                "name": nm,
                "fingerprint": fp_s,
            }[mode]
            score[i, j] = s
            trans[(i, j)] = tr
    rows, cols_idx = linear_sum_assignment(-score)
    out = []
    assigned: dict[int, int] = {int(r): int(c_) for r, c_ in zip(rows, cols_idx, strict=True)}
    for i, c in enumerate(cols):
        j = assigned.get(i, -1)
        if j < 0 or score[i, j] < accept:
            out.append(
                ColumnMapping(
                    source=c,
                    canonical=None,
                    transform="drop",
                    confidence=round(1 - float(score[i].max()), 3),
                    reason="no field scored above the acceptance threshold",
                )
            )
            continue
        out.append(
            ColumnMapping(
                source=c,
                canonical=slots[j],
                transform=trans[(i, j)],
                confidence=round(float(score[i, j]), 3),
                reason=f"name {name_similarity(c, slots[j]):.2f}, fingerprint {_infer_transform(fps[c], profiles[slots[j]])[1]:.2f}",
            )
        )
    return out


def apply_transform(values: Sequence[str], transform: Transform) -> list[Any]:
    out: list[Any] = []
    for v in values:
        s = str(v).strip()
        if not s:
            out.append(None)
            continue
        try:
            if transform == "money_str":
                out.append(parse_currency(s))
            elif transform == "rate_pct_str":
                d = parse_currency(s.rstrip("%"))
                out.append(None if d is None else d / 100)
            elif transform == "rate_pct_num":
                d = parse_currency(s)
                out.append(None if d is None else d / 100)
            elif transform == "rate_decimal" or transform == "none":
                out.append(s)
            elif transform.startswith("date:"):
                out.append(datetime.strptime(s, transform[5:]).date())
            elif transform == "bool":
                out.append(s.upper() in ("Y", "TRUE", "1", "YES"))
            elif transform == "code_map":
                out.append({"NEW": "1", "USED": "2"}.get(s.upper(), s))
            elif transform in ("split_month", "split_year"):
                out.append(int(s))
            else:
                out.append(None)
        except ValueError:
            out.append(None)
    return out


def validate_mapping(
    m: ColumnMapping,
    messy: pd.DataFrame,
    profiles: dict[str, FieldProfile],
    min_parse: float = 0.95,
    min_conf: float = 0.6,
) -> ColumnMapping:
    """Code check of one proposed mapping: transform must parse >= ``min_parse`` of non-empty
    values, numeric results must sit in the field's observed range, confidence >= ``min_conf``.
    Anything else is flagged for human review (never silently accepted)."""
    if m.canonical is None:
        return m
    if m.canonical not in profiles:
        return m.model_copy(
            update={"needs_review": True, "reason": m.reason + "; unknown canonical field"}
        )
    vals = [v for v in messy[m.source].tolist() if str(v).strip()]
    conv = apply_transform(vals, m.transform)
    parsed = sum(x is not None for x in conv) / len(conv) if conv else 0.0
    problems = []
    if parsed < min_parse:
        problems.append(f"parse rate {parsed:.0%}")
    prof = profiles[m.canonical]
    if prof.lo is not None and prof.hi is not None:
        nums = []
        for x in conv:
            with contextlib.suppress(TypeError, ValueError):
                nums.append(float(x))
        if nums:
            inr = sum(prof.lo <= x <= prof.hi for x in nums) / len(nums)
            if inr < 0.9:
                problems.append(f"only {inr:.0%} of values in the field's range")
    if m.confidence < min_conf:
        problems.append(f"confidence {m.confidence:.2f}")
    return m.model_copy(
        update={
            "needs_review": bool(problems),
            "reason": m.reason + ("; " + "; ".join(problems) if problems else "; validated"),
        }
    )


def llm_map(
    client: LLMClient, messy: pd.DataFrame, profiles: dict[str, FieldProfile]
) -> tuple[list[ColumnMapping], Usage]:
    prompt = Prompt.load("map_columns", 1)
    fps = [fingerprint(messy[c], c) for c in messy.columns]
    cols_txt = "\n".join(
        f"- {f.column!r}: samples={f.samples} money={f.money_rate:.2f} pct_sign={f.has_percent:.2f} date_fmt={f.date_format} median={f.median} distinct={f.distinct}"
        for f in fps
    )
    fields_txt = "\n".join(
        f"- {p.field} ({p.kind}{f', typical range {p.lo:.4g}..{p.hi:.4g}' if p.lo is not None and p.hi is not None else ''})"
        for p in profiles.values()
    )
    allowed = {
        "none",
        "money_str",
        "rate_pct_str",
        "rate_pct_num",
        "rate_decimal",
        "bool",
        "code_map",
        "split_month",
        "split_year",
        "drop",
    }

    def check(ms: MappingSet) -> None:
        srcs = [m.source for m in ms.mappings]
        if sorted(srcs) != sorted(messy.columns):
            raise ValueError("map every source column exactly once")
        for m in ms.mappings:
            if m.canonical is not None and m.canonical not in profiles:
                raise ValueError(f"{m.source}: unknown canonical field {m.canonical}")
            if not (m.transform in allowed or m.transform.startswith("date:")):
                raise ValueError(f"{m.source}: transform {m.transform} not allowed")

    ms, usage = structured_call(
        client, prompt, MappingSet, extra_validator=check, columns=cols_txt, fields=fields_txt
    )
    return ms.mappings, usage


def mapping_accuracy(pred: Sequence[ColumnMapping], truth: dict[str, Any]) -> dict[str, float]:
    """Exact-match accuracy over messy columns (junk must map to None), plus the share flagged
    for review and accuracy among auto-accepted columns."""
    n = len(truth)
    correct = sum(1 for m in pred if truth[m.source].canonical == m.canonical)
    auto = [m for m in pred if not m.needs_review]
    auto_ok = sum(1 for m in auto if truth[m.source].canonical == m.canonical)
    return {
        "accuracy": correct / n,
        "review_rate": 1 - len(auto) / n,
        "auto_accept_accuracy": auto_ok / len(auto) if auto else 0.0,
    }
