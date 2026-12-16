"""Locate tapes for a deal, and persist cracked tapes to Parquet and Postgres."""

from __future__ import annotations

import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from taperecon.schema.loan import arrow_schema, load_fields


@dataclass(frozen=True)
class TapeFile:
    period: date  # reporting period end, from the filing metadata
    path: Path
    source: str  # human-traceable source: SEC URL (raw) or sample-relative path


def find_tapes(
    data_dir: Path, deal_slug: str, cik: str, use_sample: bool, exclude: tuple[str, ...] = ()
) -> list[TapeFile]:
    """EX-102 files for a deal, oldest period first.

    Raw mode reads ``data/raw/manifest.jsonl`` (written by fetch_edgar.py); sample mode reads
    ``data/sample/<deal>/SAMPLE.json`` (written by build_sample.py).
    """
    out: list[TapeFile] = []
    if use_sample:
        root = data_dir / "sample" / deal_slug
        meta = json.loads((root / "SAMPLE.json").read_text(encoding="utf-8"))
        for period, info in meta["periods"].items():
            f = info.get("files", {}).get("EX-102")
            if f:
                p = root / period / f["file"]
                period_end = _period_end_from_xml(p)
                out.append(TapeFile(period_end, p, f["source_url"] + " (sampled)"))
    else:
        manifest = data_dir / "raw" / "manifest.jsonl"
        for line in manifest.read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if (
                e.get("doc_type") == "EX-102"
                and e["path"].startswith(cik + "/")
                and e["path"].split("/")[1] not in exclude
            ):
                out.append(
                    TapeFile(
                        date.fromisoformat(e["report_date"]), data_dir / "raw" / e["path"], e["url"]
                    )
                )
    return sorted(out, key=lambda t: t.period)


@dataclass(frozen=True)
class DealDocument:
    period: date
    doc_type: str
    path: Path
    source: str


def find_documents(
    data_dir: Path,
    deal_slug: str,
    cik: str,
    use_sample: bool,
    doc_prefix: str,
    exclude: tuple[str, ...] = (),
) -> list[DealDocument]:
    """Documents of a type (prefix match on the EDGAR exhibit type, e.g. 'EX-99', '424B') for a
    deal, oldest period first. Prospectus-type documents have period ``date.min``."""
    out: list[DealDocument] = []
    if use_sample:
        root = data_dir / "sample" / deal_slug
        meta = json.loads((root / "SAMPLE.json").read_text(encoding="utf-8"))
        tapes = {t.path.parent.name: t.period for t in find_tapes(data_dir, deal_slug, cik, True)}
        for folder, info in meta["periods"].items():
            for dtype, f in info.get("files", {}).items():
                if dtype.startswith(doc_prefix):
                    period = tapes.get(folder, date.min)
                    out.append(
                        DealDocument(period, dtype, root / folder / f["file"], f["source_url"])
                    )
    else:
        for line in (data_dir / "raw" / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
            e = json.loads(line)
            if (
                e["path"].startswith(cik + "/")
                and str(e.get("doc_type") or "").startswith(doc_prefix)
                and e["path"].split("/")[1] not in exclude
            ):
                period = date.fromisoformat(e["report_date"]) if e.get("report_date") else date.min
                out.append(
                    DealDocument(period, e["doc_type"], data_dir / "raw" / e["path"], e["url"])
                )
    return sorted(out, key=lambda d: d.period)


def _period_end_from_xml(path: Path) -> date:
    import re

    head = path.read_bytes()[:4000].decode("ascii", "replace")
    m = re.search(r"<reportingPeriodEndingDate>(\d{1,2})-(\d{1,2})-(\d{4})<", head)
    if not m:
        raise ValueError(f"{path}: cannot find reportingPeriodEndingDate")
    return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))


def parquet_path(processed_dir: Path, deal_slug: str, period: date) -> Path:
    return processed_dir / deal_slug / "tape" / f"{period.isoformat()}.parquet"


def write_parquet(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression="zstd")


def read_parquet(path: Path, columns: Sequence[str] | None = None) -> pa.Table:
    return pq.read_table(
        path, schema=arrow_schema(), columns=None if columns is None else list(columns)
    )


# ------------------------------------------------------------------------------------------
# Postgres
# ------------------------------------------------------------------------------------------

_PG_TYPES = {
    "decimal": "NUMERIC(20, 8)",
    "integer": "BIGINT",
    "date": "DATE",
    "month": "DATE",
    "bool": "BOOLEAN",
    "code": "TEXT",
    "string": "TEXT",
}


def loan_tape_columns() -> list[tuple[str, str]]:
    """(column name, Postgres type) for the ``loan_tape`` table, in schema order."""
    cols = [
        ("period", "DATE NOT NULL"),
        ("source_file", "TEXT NOT NULL"),
        ("source_row", "BIGINT NOT NULL"),
    ]
    for f in load_fields():
        cols.append((f.name, "TEXT[]" if f.multi else _PG_TYPES[f.kind]))
    return cols


def _pg_csv(table: pa.Table, deal_slug: str) -> bytes:
    """Table -> CSV bytes for COPY, written by Arrow's C++ CSV writer. List columns become
    Postgres array literals ({1,4}); codes are digits, so no quoting is needed inside them."""
    import pyarrow.compute as pc
    import pyarrow.csv as pacsv

    cols = {"deal": pa.array([deal_slug] * table.num_rows, pa.string())}
    for name in table.column_names:
        col = table.column(name)
        if pa.types.is_list(col.type):
            joined = pc.binary_join(col, ",")
            col = pc.binary_join_element_wise(pa.scalar("{"), joined, pa.scalar("}"), "")
        cols[name] = col
    buf = io.BytesIO()
    pacsv.write_csv(
        pa.table(cols), buf, pacsv.WriteOptions(include_header=False, quoting_style="needed")
    )
    return buf.getvalue()


def load_postgres(table: pa.Table, database_url: str, deal_slug: str) -> int:
    """Replace this deal+period's rows in ``loan_tape`` with ``table`` using COPY (CSV).

    Idempotent per (deal, period): re-loading a period deletes its old rows first, inside the
    same transaction.
    """
    import psycopg

    url = database_url.replace("postgresql+psycopg://", "postgresql://")
    names = ["deal", *table.column_names]
    periods = sorted({p.as_py() for p in table.column("period").unique()})
    data = _pg_csv(table, deal_slug)
    # Without a timeout, a database that isn't running can block for minutes on Windows.
    with psycopg.connect(url, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM loan_tape WHERE deal = %s AND period = ANY(%s)", (deal_slug, periods)
        )
        cols = ", ".join(f'"{n}"' for n in names)
        with cur.copy(f"COPY loan_tape ({cols}) FROM STDIN WITH (FORMAT csv)") as copy:
            copy.write(data)
        conn.commit()
    return int(table.num_rows)


def load_processed_tapes(
    processed_dir: Path,
    deal_slug: str,
    columns: Sequence[str] | None = None,
    periods: Sequence[date] | None = None,
) -> dict[date, Any]:
    """Cracked periods for a deal as pandas DataFrames (numpy dtypes), oldest first.

    ``columns`` and ``periods`` default to everything. One full month is 79,000 loans x 75
    columns, about 250 MB of Python objects, so steps that run in several processes should ask
    only for what they use.
    """
    out: dict[date, Any] = {}
    for p in sorted((processed_dir / deal_slug / "tape").glob("*.parquet")):
        period = date.fromisoformat(p.stem)
        if periods is None or period in periods:
            out[period] = read_parquet(p, columns).to_pandas()
    return out
