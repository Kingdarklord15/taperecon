"""Reference solution - parse_value (M1). Copied verbatim from taperecon/ingest/xml_cracker.py.

Exercise: delete the body in the package, make
tests/unit/test_xml_cracker.py::TestParseValue pass, then diff against this file.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from taperecon.schema.loan import Kind

_DATE_RE = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$")
_MONTH_RE = re.compile(r"^(\d{2})/(\d{4})$")
_DEC_Q = Decimal("1e-8")


def parse_value(text: str, kind: Kind) -> Any:
    """Convert one raw Schedule AL text value to its Python value.

    TODO(keshav): exercise (docs/notes/M1.md). Delete the body, re-implement until
    tests/unit/test_xml_cracker.py::TestParseValue passes, then compare with
    docs/solutions/M1_parse_value.py.

    Rules (from the XSD types, see docs/data_dictionary.md):
      decimal  -> ``Decimal``; must have at most 8 fractional digits (DECIMAL_TYPE20_8)
      integer  -> ``int`` (optional leading +/-)
      date     -> ``datetime.date`` from ``M-D-YYYY`` / ``MM-DD-YYYY``
      month    -> ``datetime.date`` for the 1st of the month, from ``MM/YYYY``
      bool     -> ``True`` for ``"true"``, ``False`` for ``"false"`` (nothing else)
      code, string -> the stripped text
    Leading/trailing whitespace is ignored. Anything else raises ``ValueError``.
    """
    t = text.strip()
    if kind in ("code", "string"):
        return t
    if kind == "decimal":
        try:
            d = Decimal(t)
        except InvalidOperation as e:
            raise ValueError(f"not a decimal: {text!r}") from e
        if not d.is_finite() or d.quantize(_DEC_Q) != d:
            raise ValueError(f"decimal with more than 8 fractional digits: {text!r}")
        return d
    if kind == "integer":
        if not re.fullmatch(r"[+-]?\d+", t):
            raise ValueError(f"not an integer: {text!r}")
        return int(t)
    if kind == "date":
        m = _DATE_RE.match(t)
        if not m:
            raise ValueError(f"not MM-DD-YYYY: {text!r}")
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    if kind == "month":
        m = _MONTH_RE.match(t)
        if not m:
            raise ValueError(f"not MM/YYYY: {text!r}")
        return date(int(m.group(2)), int(m.group(1)), 1)
    if kind == "bool":
        if t == "true":
            return True
        if t == "false":
            return False
        raise ValueError(f"not true/false: {text!r}")
    raise ValueError(f"unknown kind {kind!r}")
