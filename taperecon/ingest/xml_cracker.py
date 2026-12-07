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
import pyarrow.compute as pc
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
    names: dict[str, str] = {}  # tag -> local name cache (avoids 4M removeprefix calls)
    for _, el in etree.iterparse(str(path), events=("end",), tag=ASSET_TAG, huge_tree=True):
        rec: dict[str, list[str]] = {}
        for child in el:
            tag = child.tag
            if not isinstance(tag, str):
                continue  # comments / processing instructions
            name = names.get(tag)
            if name is None:
                name = names[tag] = tag.removeprefix(_NS_PREFIX)
            if name in rec:
                rec[name].append(child.text or "")
            else:
                rec[name] = [child.text or ""]
        yield rec
        el.clear()
        while el.getprevious() is not None:
            parent = el.getparent()
            assert parent is not None
            del parent[0]


def _convert_python(
    raw: list[str | None], spec: FieldSpec, rows: list[int], assets: list[str], res: CrackResult
) -> list[Any]:
    """Reference conversion, one value at a time with ``parse_value``; records every failure."""
    out: list[Any] = []
    for v, row, asset in zip(raw, rows, assets, strict=True):
        if v is None:
            out.append(None)
            continue
        try:
            out.append(parse_value(v, spec.kind))
        except ValueError as e:
            out.append(None)
            res.issues.append(ParseIssue(row, asset, spec.name, v, str(e)))
    return out


def _convert_column(
    raw: list[str | None], spec: FieldSpec, rows: list[int], assets: list[str], res: CrackResult
) -> pa.Array:
    """Vectorized conversion with Arrow compute kernels (C++). If the column contains anything
    the fast path can't parse exactly, fall back to ``_convert_python`` for that column, so
    invalid values still become nulls *and* ParseIssues (identical semantics, tested)."""
    target = spec.arrow_type
    arr = pc.utf8_trim_whitespace(pa.array(raw, pa.string()))
    try:
        if spec.kind in ("code", "string"):
            return arr
        if spec.kind == "decimal":
            return pc.cast(arr, target)
        if spec.kind == "integer":
            if not pc.all(
                pc.match_substring_regex(arr, r"^[+-]?\d+$")
            ).as_py() and arr.null_count < len(arr):
                raise ValueError("non-integer text")
            return pc.cast(arr, target)
        if spec.kind == "bool":
            ok = pc.is_in(arr, value_set=pa.array(["true", "false"]))
            if not pc.all(pc.or_kleene(ok, pc.is_null(arr))).as_py():
                raise ValueError("non-boolean text")
            return pc.equal(arr, "true")
        if spec.kind == "date":  # MM-DD-YYYY, 1-2 digit month/day
            if not pc.all(
                pc.match_substring_regex(arr, r"^\d{1,2}-\d{1,2}-\d{4}$")
            ).as_py() and arr.null_count < len(arr):
                raise ValueError("not MM-DD-YYYY")
            parts = pc.split_pattern(arr, "-")
            iso = pc.binary_join_element_wise(
                pc.list_element(parts, 2),
                pc.utf8_lpad(pc.list_element(parts, 0), 2, "0"),
                pc.utf8_lpad(pc.list_element(parts, 1), 2, "0"),
                "-",
            )
            return pc.cast(pc.cast(iso, pa.timestamp("s")), pa.date32())
        if spec.kind == "month":  # MM/YYYY -> first of month
            if not pc.all(
                pc.match_substring_regex(arr, r"^\d{2}/\d{4}$")
            ).as_py() and arr.null_count < len(arr):
                raise ValueError("not MM/YYYY")
            parts = pc.split_pattern(arr, "/")
            iso = pc.binary_join_element_wise(
                pc.list_element(parts, 1), pc.list_element(parts, 0), "01", "-"
            )
            return pc.cast(pc.cast(iso, pa.timestamp("s")), pa.date32())
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError, ValueError):
        pass
    return pa.array(_convert_python(raw, spec, rows, assets, res), target)


def crack_tape(path: Path, source_file: str | None = None, chunk_size: int = 20_000) -> CrackResult:
    """Parse one EX-102 file into a typed Arrow table with provenance columns.

    Records are streamed with ``iterparse``; every ``chunk_size`` records the raw text is
    converted column by column with Arrow kernels (see ``_convert_column``).

    ``period`` is each record's ``reportingPeriodEndingDate``. A file whose records disagree
    on the period is still loaded; ``periods_seen`` lets the DQ report flag it. Records with
    no period are skipped and reported.
    """
    specs = load_fields()
    schema = arrow_schema()
    known = {s.name for s in specs}
    src = source_file or str(path)
    res = CrackResult(table=schema.empty_table(), source_file=src)
    batches: list[pa.RecordBatch] = []
    cols: dict[str, list[Any]] = {s.name: [] for s in specs}
    rows: list[int] = []

    def flush() -> None:
        if not rows:
            return
        assets = [a or "" for a in cols["assetNumber"]]
        arrays: dict[str, pa.Array] = {}
        for spec in specs:
            raw = cols[spec.name]
            arrays[spec.name] = (
                pa.array(raw, spec.arrow_type)
                if spec.multi
                else _convert_column(raw, spec, rows, assets, res)
            )
        period = arrays["reportingPeriodEndingDate"]
        keep = pc.is_valid(period)
        for i in pc.indices_nonzero(pc.invert(keep)).to_pylist():
            res.issues.append(ParseIssue(rows[i], assets[i], "period", "", "no period end"))
        data = [period, pa.array([src] * len(rows), pa.string()), pa.array(rows, pa.int64())] + [
            arrays[s.name] for s in specs
        ]
        batch = pa.RecordBatch.from_arrays(data, schema=schema).filter(keep)
        if batch.num_rows:
            for vc in pc.value_counts(batch.column("period")).to_pylist():
                res.periods_seen[vc["values"]] += vc["counts"]
            batches.append(batch)
        for v in cols.values():
            v.clear()
        rows.clear()

    for row, rec in enumerate(iter_raw_assets(path)):
        rows.append(row)
        for spec in specs:
            raws = rec.get(spec.name)
            if not raws:
                cols[spec.name].append(None)
            elif spec.multi:
                cols[spec.name].append([r.strip() for r in raws])
            else:
                if len(raws) > 1:
                    res.issues.append(
                        ParseIssue(
                            row,
                            raws[0]
                            if spec.name == "assetNumber"
                            else (rec.get("assetNumber") or [""])[0],
                            spec.name,
                            "|".join(raws),
                            "repeated",
                        )
                    )
                cols[spec.name].append(raws[0])
        if len(rec) > len(known) or not rec.keys() <= known:
            for name in rec.keys() - known:
                res.unknown_elements[name] += 1
        if len(rows) >= chunk_size:
            flush()
    flush()
    res.table = pa.Table.from_batches(batches, schema=schema) if batches else schema.empty_table()
    return res
