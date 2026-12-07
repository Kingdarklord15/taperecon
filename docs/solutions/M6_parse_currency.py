"""Reference solution - parse_currency (M6). Copied verbatim from taperecon/ingest/column_mapper.py.

Exercise: make tests/unit/test_mapping.py::TestParseCurrency pass, then diff against this file.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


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
