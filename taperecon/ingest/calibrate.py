"""Turn raw mapper confidence into a calibrated probability of being correct.

The baseline mapper's confidence is a similarity score, not a probability: a 0.8 does not mean
"right 80% of the time". Isotonic regression learns a monotone (never decreasing) map from score
to observed accuracy on labelled dev data, so that a threshold like 0.99 means what it says.
Monotone matters: a higher raw score must never get a lower calibrated probability.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass


def pool_adjacent_violators(ys: Sequence[float], ws: Sequence[float] | None = None) -> list[float]:
    """Weighted least-squares non-decreasing fit to ``ys`` (already ordered by score).

    TODO(keshav): exercise (docs/notes/applied_ai.md). Delete the body, re-implement until
    tests/unit/test_calibrate.py passes, then compare with docs/solutions/AI_pool_adjacent_violators.py.

    Algorithm: keep a stack of blocks (mean, weight, size). Push each point as its own block; while
    the last block's mean is below the one before it, merge the two (weighted mean, summed
    weight and size). At the end, expand every block back to ``size`` copies of its mean.
    Output has the same length as ``ys`` and is non-decreasing. ``ws`` defaults to all 1.
    """
    w = list(ws) if ws is not None else [1.0] * len(ys)
    if len(w) != len(ys):
        raise ValueError("ys and ws must have the same length")
    blocks: list[list[float]] = []  # [mean, weight, size]
    for y, wi in zip(ys, w, strict=True):
        blocks.append([float(y), float(wi), 1.0])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            m2, w2, n2 = blocks.pop()
            m1, w1, n1 = blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    out: list[float] = []
    for m, _, n in blocks:
        out += [m] * int(n)
    return out


@dataclass
class IsotonicCalibrator:
    """Step function from raw score to calibrated probability, fitted with PAV."""

    xs: list[float]
    ps: list[float]

    @classmethod
    def fit(cls, scores: Sequence[float], correct: Sequence[bool]) -> IsotonicCalibrator:
        if not scores:
            raise ValueError("need at least one example")
        pairs = sorted(zip(scores, correct, strict=True))
        # group equal scores first so ties get one value
        xs: list[float] = []
        ys: list[float] = []
        ws: list[float] = []
        for s, c in pairs:
            if xs and xs[-1] == s:
                ys[-1] = (ys[-1] * ws[-1] + c) / (ws[-1] + 1)
                ws[-1] += 1
            else:
                xs.append(float(s))
                ys.append(float(c))
                ws.append(1.0)
        fitted = pool_adjacent_violators(ys, ws)
        return cls(xs, fitted)

    def predict(self, score: float) -> float:
        """Probability for ``score``: the fitted value of the largest training score <= score
        (scores below the smallest training score get the first value)."""
        i = bisect.bisect_right(self.xs, score) - 1
        return self.ps[max(i, 0)]
