"""Reference solution - delinquency_buckets (M2). Copied verbatim from taperecon/analytics/metrics.py.

Exercise: delete the body in the package, make
tests/unit/test_metrics.py::TestDelinquencyBuckets pass, then diff against this file.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from decimal import Decimal

from taperecon.analytics.metrics import CARMAX_DPD_BUCKETS, ZERO, Bucket, BucketResult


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
