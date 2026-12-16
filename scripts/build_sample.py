"""Build the small committed sample in data/sample/ from cached raw EDGAR files.

Loan selection is a deterministic hash sample on ``assetNumber``: a loan is kept iff
``sha256(assetNumber) mod 10_000 < rate_bp``. Because selection depends only on the loan ID,
the *same* loans are kept in every month, so cross-month checks (balance roll-forward,
disappearing loans) still work on the sample. Records are copied byte-for-byte from the
original XML (same element order, same namespace), so the sample parses with the same code as
the full tape.

    uv run python scripts/build_sample.py --cik 0002063979 --name carmax-2025-2 --target 200
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.deals import DEALS
from taperecon.ingest.edgar import RawCache

NS = "http://www.sec.gov/edgar/document/absee/autoloan/assetdata"
ASSET_TAG = f"{{{NS}}}assets"
ASSET_NUMBER_TAG = f"{{{NS}}}assetNumber"


def keep(asset_number: str, rate_bp: int) -> bool:
    h = int.from_bytes(hashlib.sha256(asset_number.encode()).digest()[:8], "big")
    return h % 10_000 < rate_bp


def count_assets(path: Path) -> int:
    n = 0
    for _, el in etree.iterparse(str(path), events=("end",), tag=ASSET_TAG):
        n += 1
        el.clear()
        while el.getprevious() is not None:
            del el.getparent()[0]
    return n


def sample_tape(src: Path, dest: Path, rate_bp: int) -> int:
    kept = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        out.write(b'<?xml version="1.0" encoding="us-ascii"?>')
        out.write(
            b'<assetData xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            + f'xmlns="{NS}">'.encode()
        )
        for _, el in etree.iterparse(str(src), events=("end",), tag=ASSET_TAG):
            an = el.findtext(ASSET_NUMBER_TAG) or ""
            if keep(an, rate_bp):
                out.write(etree.tostring(el, encoding="us-ascii", with_tail=False))
                kept += 1
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]
        out.write(b"</assetData>")
    return kept


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--cik", required=True)
    p.add_argument("--name", required=True, help="sample folder name, e.g. carmax-2025-2")
    p.add_argument("--target", type=int, default=200, help="approx. loans per month")
    args = p.parse_args()

    s = Settings()
    cache = RawCache(s.raw_dir)
    cik = args.cik.zfill(10)
    exclude = next((d.excluded_accessions for d in DEALS.values() if d.cik == cik), ())
    entries = [
        e
        for e in cache.entries()
        if e["path"].startswith(cik + "/") and e["path"].split("/")[1] not in exclude
    ]
    tapes = sorted(
        (e for e in entries if e.get("doc_type") == "EX-102"), key=lambda e: e["report_date"]
    )
    if not tapes:
        raise SystemExit("no cached EX-102 for this CIK; run scripts/fetch_edgar.py first")

    total = count_assets(s.raw_dir / tapes[-1]["path"])
    rate_bp = max(1, round(10_000 * args.target / total))
    out_root = s.sample_dir / args.name
    if out_root.exists():
        shutil.rmtree(out_root)
    meta: dict[str, object] = {
        "cik": cik,
        "selection": "sha256(assetNumber) mod 10000 < rate_bp",
        "rate_bp": rate_bp,
        "loans_in_latest_full_tape": total,
        "periods": {},
    }
    periods: dict[str, dict[str, Any]] = {}
    for e in entries:
        if e.get("kind") == "index" or e.get("doc_type") is None:
            continue
        src = s.raw_dir / e["path"]
        period = e["report_date"][:7] if e.get("report_date") else "prospectus"
        dest = out_root / period / src.name
        if e["doc_type"] == "EX-102":
            n = sample_tape(src, dest, rate_bp)
            periods.setdefault(period, {})["loans"] = n
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        files = periods.setdefault(period, {}).setdefault("files", {})
        files[e["doc_type"]] = {"file": src.name, "source_url": e["url"], "sha256": e["sha256"]}
    meta["periods"] = periods
    (out_root / "SAMPLE.json").write_text(
        json.dumps(meta, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(json.dumps(meta, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
