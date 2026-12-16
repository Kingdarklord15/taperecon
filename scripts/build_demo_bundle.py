"""Collect the real, script-generated results into demo/bundle/ (committed) so the API and UI
can show full-data numbers without the ~950 MB of raw EDGAR files.

    uv run python scripts/build_demo_bundle.py --deal carmax-2025-2
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taperecon.config import Settings
from taperecon.deals import get_deal

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--deal", default="carmax-2025-2")
    a = p.parse_args()
    s = Settings()
    deal = get_deal(a.deal)
    src = s.processed_dir / deal.slug
    out = ROOT / "demo" / "bundle" / deal.slug
    out.mkdir(parents=True, exist_ok=True)
    for name in ("metrics.json", "recon.json", "rule_results.json", "investigations.json"):
        shutil.copyfile(src / name, out / name)
    if (src / "investigations_llm.json").exists():  # only after an LLM investigator run
        shutil.copyfile(src / "investigations_llm.json", out / "investigations_llm.json")
    for name in ("calibration.json", "eval_baseline.json", "investigator_ablation.json"):
        if (ROOT / "results" / name).exists():
            shutil.copyfile(ROOT / "results" / name, out / name)
    dq = json.loads((src / "dq" / "dq_report.json").read_text(encoding="utf-8"))
    (out / "dq_report.json").write_text(json.dumps(dq, indent=1), encoding="utf-8")
    for name in ("leaderboard.json", "rule_extraction.json", "column_mapping.json"):
        shutil.copyfile(ROOT / "results" / name, out / name)
    (out / "deal.json").write_text(
        json.dumps(
            {
                "slug": deal.slug,
                "name": deal.name,
                "cik": deal.cik,
                "cutoff_date": str(deal.cutoff_date),
                "periods": sorted(dq_p["period"] for dq_p in dq["periods"]),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    shutil.copyfile(
        ROOT / "docs" / "reports" / "packs" / "demo_2026-10-31_audit.jsonl",
        out / "demo_audit.jsonl",
    )
    total = sum(f.stat().st_size for f in out.iterdir())
    print(
        f"bundle: {len(list(out.iterdir()))} files, {total / 1e3:.0f} kB -> {out.relative_to(ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
