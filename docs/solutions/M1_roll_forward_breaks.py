"""Reference solution - roll_forward_breaks (M1). Copied verbatim from taperecon/ingest/dq.py.

Exercise: delete the body in the package, make
tests/unit/test_dq.py::TestRollForwardBreaks pass, then diff against this file.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from taperecon.ingest.dq import CENT, ZERO, RollForwardBreak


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
