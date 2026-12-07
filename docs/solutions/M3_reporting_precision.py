"""Reference solution - reporting_precision (M3). Copied verbatim from taperecon/recon/reconcile.py.

Exercise: delete the body in the package, make
tests/unit/test_reconcile.py::TestReportingPrecision pass, then diff against this file.
"""

from __future__ import annotations

from decimal import Decimal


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
