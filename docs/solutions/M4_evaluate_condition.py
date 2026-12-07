"""Reference solution - evaluate_condition (M4). Copied verbatim from taperecon/rules/engine.py.

Exercise: make tests/unit/test_rules.py::TestEvaluateCondition pass, then diff against this file.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from taperecon.rules.engine import _coerce, _missing


def evaluate_condition(value: Any, operator: str, threshold: Any) -> bool | None:
    """Evaluate ``value <operator> threshold``. Returns None when the comparison is impossible
    (missing value, or a non-numeric value with an ordering operator).

    TODO(keshav): exercise (docs/notes/M4.md). Delete the body, re-implement until
    tests/unit/test_rules.py::TestEvaluateCondition passes, then compare with
    docs/solutions/M4_evaluate_condition.py.

    Numbers compare as Decimal (so 650 == Decimal("650.0")); strings and booleans compare as
    lower-case strings ("false" == False). ``in``/``not_in`` take a list; ``between`` takes
    [low, high], inclusive.
    """
    if _missing(value):
        return None
    v = _coerce(value)
    if operator in ("in", "not_in"):
        opts = {_coerce(t) for t in threshold}
        return (v in opts) if operator == "in" else (v not in opts)
    if operator == "between":
        lo, hi = (_coerce(t) for t in threshold)
        if not all(isinstance(x, Decimal) for x in (v, lo, hi)):
            return None
        return bool(lo <= v <= hi)  # type: ignore[operator]
    t = _coerce(threshold)
    if operator == "==":
        return v == t
    if not (isinstance(v, Decimal) and isinstance(t, Decimal)):
        return None
    return {"<=": v <= t, ">=": v >= t, "<": v < t, ">": v > t}[operator]
