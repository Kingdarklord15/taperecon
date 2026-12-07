"""Reference solution - weighted_average (M2). Copied verbatim from taperecon/analytics/metrics.py.

Exercise: delete the body in the package, make
tests/unit/test_metrics.py::TestWeightedAverage pass, then diff against this file.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from taperecon.analytics.metrics import ZERO, ratio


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
