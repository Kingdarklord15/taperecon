"""The committed sample must exist, parse, and track the same loans across months."""

from __future__ import annotations

import json
from pathlib import Path

from lxml import etree

SAMPLE = Path(__file__).parents[2] / "data" / "sample" / "carmax-2025-2"
NS = "{http://www.sec.gov/edgar/document/absee/autoloan/assetdata}"


def asset_numbers(path: Path) -> list[str]:
    root = etree.parse(str(path)).getroot()
    return [a.findtext(f"{NS}assetNumber") or "" for a in root.iter(f"{NS}assets")]


def test_sample_metadata() -> None:
    meta = json.loads((SAMPLE / "SAMPLE.json").read_text(encoding="utf-8"))
    assert meta["cik"] == "0002063979"
    assert set(meta["periods"]) == {"2025-03", "2026-08", "2026-09", "2026-10", "prospectus"}
    for p in ("2026-08", "2026-09", "2026-10"):
        assert {"EX-102", "EX-103", "EX-99.1", "10-D", "ABS-EE"} <= set(meta["periods"][p]["files"])
    # cutoff month: the pool actually sold to the trust (no 10-D exists for it)
    assert meta["periods"]["2025-03"]["files"]["EX-102"]["file"] == "cart20252u.xml"


def test_same_loans_every_month_and_no_duplicates() -> None:
    months = [
        asset_numbers(SAMPLE / m / "cart20252.xml") for m in ("2026-08", "2026-09", "2026-10")
    ]
    months.append(asset_numbers(SAMPLE / "2025-03" / "cart20252u.xml"))
    assert all(150 <= len(m) <= 300 for m in months)
    assert all(len(set(m)) == len(m) for m in months)
    assert set(months[0]) == set(months[1]) == set(months[2]) == set(months[3])
