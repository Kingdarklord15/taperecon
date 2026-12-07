"""Deterministic extraction of a servicer report (10-D EX-99) into cited line items.

The CarMax Monthly Servicer's Certificate is an HTML document of tables whose rows carry a
line number ("5."), or a sub-letter ("a.") under the most recent line number, a label, and
one or two values (beginning / end of period). We parse every row into a ``ReportLine`` with
its exact location (table index, row index) and the raw row text, so each reported figure can
be cited.

Which line means which canonical metric is a separate step (``labels.py``).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import html
from pydantic import BaseModel

_LINE_NO = re.compile(r"^(\d{1,3})\.$")
_SUB = re.compile(r"^([a-z])\.\s*(.*)$", re.S)
_NUM = re.compile(r"^\(?-?\$?\s*[\d,]+(\.\d+)?\)?$")


class ReportLine(BaseModel):
    line_id: str  # "5", "74a", "8i"
    label: str
    values: list[Decimal]  # numeric cells in reading order ($ and % markers removed)
    units: list[str]  # "USD" | "pct" | "number", one per value
    text_values: list[str]  # non-numeric value cells (e.g. "No")
    table: int
    row: int
    raw_text: str


class ReportedFigure(BaseModel):
    """A reported number mapped to a canonical metric, with its citation."""

    metric: str
    value: Decimal
    period: date
    source_file: str
    location: str  # "table 5, row 7, line 74a, value 2 of 2"
    raw_text: str
    line_id: str
    label: str


def _cell_text(td: html.HtmlElement) -> str:
    return " ".join("".join(str(t) for t in td.itertext()).split())


def parse_number(text: str) -> Decimal | None:
    """'$ 1,234.50' -> 1234.50 ; '(12.00)' -> -12.00 ; '2.2682' -> 2.2682 ; else None."""
    t = text.replace("$", "").replace(",", "").replace("\xa0", "").strip()
    if not t or not _NUM.match(text.replace(" ", "").replace("\xa0", "")):
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").strip()
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if neg else d


def parse_certificate(path: Path) -> list[ReportLine]:
    doc = html.fromstring(path.read_bytes())
    lines: list[ReportLine] = []
    current_no: str | None = None
    for t_idx, table in enumerate(doc.iter("table")):
        for r_idx, tr in enumerate(table.iter("tr")):
            cells = [_cell_text(td) for td in tr if td.tag in ("td", "th")]
            cells = [c for c in cells if c]
            if not cells:
                continue
            raw = " | ".join(cells)
            m_no = _LINE_NO.match(cells[0])
            m_sub = _SUB.match(cells[0])
            if m_no:
                current_no = m_no.group(1)
                line_id, rest = current_no, cells[1:]
            elif m_sub and current_no is not None:
                line_id = current_no + m_sub.group(1)
                rest = ([m_sub.group(2)] if m_sub.group(2) else []) + cells[1:]
            else:
                continue
            label_parts: list[str] = []
            values: list[Decimal] = []
            units: list[str] = []
            texts: list[str] = []
            pending_unit = "number"
            for i, c in enumerate(rest):
                if c == "$":
                    pending_unit = "USD"
                    continue
                if c == "%":
                    if units:
                        units[-1] = "pct"
                    continue
                if c == "months":
                    continue
                if c in ("Yes", "No"):
                    texts.append(c)
                    continue
                n = parse_number(c)
                if n is not None and (values or label_parts):
                    values.append(n)
                    units.append(pending_unit)
                    pending_unit = "number"
                elif not values:
                    label_parts.append(c)
                elif i == len(rest) - 1:
                    texts.append(c)
                else:
                    label_parts.append(c)
            n_seen = sum(1 for x in lines if x.line_id.split("#")[0] == line_id)
            if n_seen:  # the document itself repeats an id (CarMax: two "29r." rows)
                line_id = f"{line_id}#{n_seen + 1}"
            lines.append(
                ReportLine(
                    line_id=line_id,
                    label=" ".join(label_parts),
                    values=values,
                    units=units,
                    text_values=texts,
                    table=t_idx,
                    row=r_idx,
                    raw_text=raw,
                )
            )
    return lines


def collection_period(path: Path) -> tuple[date, date]:
    """(start, end) from the 'Collection Period | MM/DD/YY-MM/DD/YY' header row."""
    text = " ".join("".join(str(t) for t in html.fromstring(path.read_bytes()).itertext()).split())
    m = re.search(
        r"Collection Period\s*\|?\s*(\d{1,2})/(\d{1,2})/(\d{2})\s*-\s*(\d{1,2})/(\d{1,2})/(\d{2})",
        text,
    )
    if not m:
        raise ValueError(f"{path}: no 'Collection Period' header")
    a = date(2000 + int(m.group(3)), int(m.group(1)), int(m.group(2)))
    b = date(2000 + int(m.group(6)), int(m.group(4)), int(m.group(5)))
    return a, b
