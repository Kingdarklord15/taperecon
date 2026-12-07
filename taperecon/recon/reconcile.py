"""Deterministic reconciliation of computed pool metrics against reported figures.

Tolerance for each comparison is the largest of:
  * the configured absolute tolerance for the metric's unit (USD default $0.01),
  * the configured relative tolerance (default 0),
  * the *reporting precision* of the figure: half a unit in its last printed digit, after
    scaling. "9.52%" is only known to ±0.005% (= ±0.00005 as a ratio); demanding more would
    invent breaks that are just rounding.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from taperecon.analytics.metrics import MetricValue
from taperecon.reports.servicer import ReportedFigure

ZERO = Decimal(0)


class Tolerance(BaseModel):
    abs: Decimal = ZERO
    rel: Decimal = ZERO


DEFAULT_TOLERANCES: dict[str, Tolerance] = {
    "USD": Tolerance(abs=Decimal("0.01")),
    "count": Tolerance(),
    "ratio": Tolerance(),
    "months": Tolerance(),
    "score": Tolerance(),
}


class Evidence(BaseModel):
    source_file: str
    location: str
    raw_text: str
    formula: str


class ReconRow(BaseModel):
    period: date
    metric: str
    unit: str
    ours: Decimal
    reported: Decimal
    diff: Decimal  # ours - reported
    diff_pct: Decimal | None  # diff / |reported|, None if reported == 0
    tolerance: Decimal
    status: Literal["match", "break"]
    severity: Literal["none", "minor", "major"]
    evidence: Evidence


def reporting_precision(reported_raw: Decimal, scale: Decimal) -> Decimal:
    """Half a unit in the last printed digit of the raw reported number, times ``scale``.

    TODO(keshav): exercise (docs/notes/M3.md). Delete the body, re-implement until
    tests/unit/test_reconcile.py::TestReportingPrecision passes, then compare with
    docs/solutions/M3_reporting_precision.py.

    Examples: raw 9.52 (scale 0.01) -> 0.00005 ; raw 688360090.96 -> 0.005 ; raw 43989 -> 0.5 ;
    raw 67.01 -> 0.005. Uses the Decimal's exponent, so trailing zeros count ("1.50" -> 0.005).
    """
    exp = reported_raw.as_tuple().exponent
    assert isinstance(exp, int)
    return (Decimal(5) * Decimal(10) ** (exp - 1)) * scale


def classify(
    diff: Decimal, reported: Decimal, tol: Decimal
) -> tuple[Literal["match", "break"], Literal["none", "minor", "major"]]:
    """match if |diff| <= tol. Otherwise a break: minor if |diff| <= 0.01% of |reported|
    (or <= 1 unit for counts handled by caller), else major."""
    if abs(diff) <= tol:
        return "match", "none"
    if reported != ZERO and abs(diff) / abs(reported) <= Decimal("0.0001"):
        return "break", "minor"
    return "break", "major"


def reconcile(
    ours: Sequence[MetricValue],
    reported: Sequence[ReportedFigure],
    scales: Mapping[str, Decimal],
    tolerances: Mapping[str, Tolerance] | None = None,
) -> list[ReconRow]:
    """One row per reported figure that has a computed counterpart. ``scales`` maps metric ->
    the scale used to convert the raw reported value (needed for reporting precision)."""
    tolerances = {**DEFAULT_TOLERANCES, **(tolerances or {})}
    by_metric = {m.metric: m for m in ours}
    rows = []
    for fig in reported:
        mv = by_metric.get(fig.metric)
        if mv is None:
            continue
        scale = scales.get(fig.metric, Decimal(1))
        raw = fig.value / scale if scale != 1 else fig.value
        t = tolerances.get(mv.unit, Tolerance())
        tol = max(t.abs, t.rel * abs(fig.value), reporting_precision(raw, scale))
        diff = mv.value - fig.value
        status, severity = classify(diff, fig.value, tol)
        rows.append(
            ReconRow(
                period=fig.period,
                metric=fig.metric,
                unit=mv.unit,
                ours=mv.value,
                reported=fig.value,
                diff=diff,
                diff_pct=None
                if fig.value == ZERO
                else (diff / abs(fig.value)).quantize(Decimal("1e-8")),
                tolerance=tol,
                status=status,
                severity=severity,
                evidence=Evidence(
                    source_file=fig.source_file,
                    location=fig.location,
                    raw_text=fig.raw_text,
                    formula=mv.formula,
                ),
            )
        )
    return rows


class ContinuityRow(BaseModel):
    """Servicer self-consistency: this period's reported beginning balance vs last period's
    reported ending balance (both from the servicer's own reports)."""

    period: date
    prev_period: date
    reported_begin: Decimal
    prev_reported_end: Decimal
    diff: Decimal
    status: Literal["match", "break"]


def report_continuity(
    figures_by_period: Mapping[date, Sequence[ReportedFigure]],
) -> list[ContinuityRow]:
    periods = sorted(figures_by_period)
    out = []
    for a, b in itertools.pairwise(periods):
        end_a = next(
            (f.value for f in figures_by_period[a] if f.metric == "pool_balance_end"), None
        )
        beg_b = next(
            (f.value for f in figures_by_period[b] if f.metric == "pool_balance_begin"), None
        )
        if end_a is None or beg_b is None:
            continue
        out.append(
            ContinuityRow(
                period=b,
                prev_period=a,
                reported_begin=beg_b,
                prev_reported_end=end_a,
                diff=beg_b - end_a,
                status="match" if beg_b == end_a else "break",
            )
        )
    return out
