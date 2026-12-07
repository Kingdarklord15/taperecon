"""Tape Cracker: stream a Schedule AL EX-102 XML into a typed Arrow table / DataFrame.

* Streams with ``lxml.etree.iterparse`` and frees each ``<assets>`` element after use, so a
  240 MB file never sits in memory as a tree.
* Converts in chunks of ``chunk_size`` records into Arrow record batches, so Python-object
  memory stays bounded.
* Never drops data silently: an unparseable value becomes null *and* a ``ParseIssue``; an
  element that is not in the XSD is counted in ``unknown_elements``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
from lxml import etree

from taperecon.schema.loan import FieldSpec, Kind, arrow_schema, load_fields

NS = "http://www.sec.gov/edgar/document/absee/autoloan/assetdata"
ASSET_TAG = f"{{{NS}}}assets"
_NS_PREFIX = f"{{{NS}}}"

_DATE_RE = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$")  # XSD DATE_TYPE
_MONTH_RE = re.compile(r"^(\d{2})/(\d{4})$")  # XSD DATE_MM_YYYY_TYPE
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


@dataclass(frozen=True)
class ParseIssue:
    source_row: int
    asset_number: str
    field: str
    raw: str
    error: str


@dataclass
class CrackResult:
    table: pa.Table
    source_file: str
    issues: list[ParseIssue] = field(default_factory=list)
    unknown_elements: Counter[str] = field(default_factory=Counter)
    periods_seen: Counter[date] = field(default_factory=Counter)

    @property
    def n_rows(self) -> int:
        return int(self.table.num_rows)

    def to_pandas(self) -> pd.DataFrame:
        df: pd.DataFrame = self.table.to_pandas(types_mapper=pd.ArrowDtype)
        return df


def iter_raw_assets(path: Path) -> Iterator[dict[str, list[str]]]:
    """Yield each ``<assets>`` record as {local element name: [text, ...]} (lists because
    some elements repeat)."""
    for _, el in etree.iterparse(str(path), events=("end",), tag=ASSET_TAG, huge_tree=True):
        rec: dict[str, list[str]] = {}
        for child in el:
            if not isinstance(child.tag, str):
                continue  # comments / processing instructions
            name = child.tag.removeprefix(_NS_PREFIX)
            rec.setdefault(name, []).append(child.text or "")
        yield rec
        el.clear()
        while el.getprevious() is not None:
            parent = el.getparent()
            assert parent is not None
            del parent[0]


def _convert(
    rec: dict[str, list[str]], row: int, specs: tuple[FieldSpec, ...], res: CrackResult
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    asset = (rec.get("assetNumber") or [""])[0]
    for spec in specs:
        raws = rec.get(spec.name)
        if not raws:
            out[spec.name] = None
            continue
        if spec.multi:
            out[spec.name] = [r.strip() for r in raws]
            continue
        if len(raws) > 1:
            res.issues.append(ParseIssue(row, asset, spec.name, "|".join(raws), "repeated"))
        try:
            out[spec.name] = parse_value(raws[0], spec.kind)
        except ValueError as e:
            out[spec.name] = None
            res.issues.append(ParseIssue(row, asset, spec.name, raws[0], str(e)))
    for name in rec.keys() - {s.name for s in specs}:
        res.unknown_elements[name] += 1
    return out


def crack_tape(path: Path, source_file: str | None = None, chunk_size: int = 10_000) -> CrackResult:
    """Parse one EX-102 file into a typed Arrow table with provenance columns.

    ``period`` is each record's ``reportingPeriodEndingDate``. A file whose records disagree
    on the period is still loaded; ``periods_seen`` lets the DQ report flag it.
    """
    specs = load_fields()
    schema = arrow_schema()
    src = source_file or str(path)
    res = CrackResult(table=schema.empty_table(), source_file=src)
    batches: list[pa.RecordBatch] = []
    buf: list[dict[str, Any]] = []

    def flush() -> None:
        if buf:
            batches.append(pa.RecordBatch.from_pylist(buf, schema=schema))
            buf.clear()

    for row, rec in enumerate(iter_raw_assets(path)):
        conv = _convert(rec, row, specs, res)
        period = conv.get("reportingPeriodEndingDate")
        if period is None:
            res.issues.append(
                ParseIssue(row, conv.get("assetNumber") or "", "period", "", "no period end")
            )
            continue
        res.periods_seen[period] += 1
        buf.append({"period": period, "source_file": src, "source_row": row, **conv})
        if len(buf) >= chunk_size:
            flush()
    flush()
    res.table = pa.Table.from_batches(batches, schema=schema) if batches else schema.empty_table()
    return res
