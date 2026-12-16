from __future__ import annotations

import ast
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from taperecon.ingest.store import find_tapes, loan_tape_columns, read_parquet, write_parquet
from taperecon.ingest.xml_cracker import crack_tape

ROOT = Path(__file__).parents[2]


def test_find_sample_tapes() -> None:
    tapes = find_tapes(ROOT / "data", "carmax-2025-2", "0002063979", use_sample=True)
    assert [t.period for t in tapes] == [
        date(2025, 3, 31),
        date(2026, 8, 31),
        date(2026, 9, 30),
        date(2026, 10, 31),
    ]
    assert all(t.source.startswith("https://www.sec.gov/Archives/") for t in tapes)


def test_parquet_roundtrip_is_lossless(tmp_path: Path) -> None:
    res = crack_tape(ROOT / "data/sample/carmax-2025-2/2026-10/cart20252.xml", "s")
    p = tmp_path / "x.parquet"
    write_parquet(res.table, p)
    assert read_parquet(p).equals(res.table)


def test_migration_matches_schema() -> None:
    """The committed Alembic migration must list exactly the schema's columns, in order."""
    src = (ROOT / "migrations/versions/0001_loan_tape.py").read_text(encoding="utf-8")
    cols = [
        node.args[0].value
        for node in ast.walk(ast.parse(src))
        if isinstance(node, ast.Call)
        and getattr(node.func, "attr", "") == "Column"
        and isinstance(node.args[0], ast.Constant)
    ]
    assert cols == ["deal", *[c for c, _ in loan_tape_columns()]]


def test_data_dictionary_is_up_to_date(tmp_path: Path) -> None:
    """Regenerating from the vendored XSD must not change the committed JSON."""
    committed = (ROOT / "taperecon/schema/autoloan_fields.json").read_text(encoding="utf-8")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_data_dictionary.py")],
        check=True,
        cwd=ROOT,
        capture_output=True,
    )
    assert (ROOT / "taperecon/schema/autoloan_fields.json").read_text(encoding="utf-8") == committed


@pytest.mark.db
def test_postgres_load_is_idempotent() -> None:
    import psycopg

    from taperecon.config import Settings
    from taperecon.ingest.store import load_postgres

    url = os.environ.get("DATABASE_URL") or Settings().database_url
    res = crack_tape(ROOT / "data/sample/carmax-2025-2/2026-10/cart20252.xml", "s")
    for _ in range(2):
        assert load_postgres(res.table, url, "test-deal") == 203
    with psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://")) as c:
        n = c.execute("select count(*) from loan_tape where deal='test-deal'").fetchone()
        c.execute("delete from loan_tape where deal='test-deal'")
        c.commit()
    assert n == (203,)
