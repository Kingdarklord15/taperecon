"""Versioned rule sets: extracted -> (human) approved -> applied.

A rule set version is the sha256 of its canonical JSON, so the audit log can record exactly
which rules produced a result. ``approved.json`` for a deal points at the approved version.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from taperecon.rules.dsl import RuleSet


def ruleset_version(rs: RuleSet) -> str:
    blob = json.dumps(rs.model_dump(mode="json"), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def save_ruleset(
    root: Path, deal: str, rs: RuleSet, source: str, meta: dict[str, Any] | None = None
) -> str:
    v = ruleset_version(rs)
    d = root / deal
    d.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": v,
        "source": source,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "meta": meta or {},
        "ruleset": rs.model_dump(mode="json"),
    }
    (d / f"{v}.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return v


def approve(root: Path, deal: str, version: str, reviewer: str, comment: str = "") -> None:
    if not (root / deal / f"{version}.json").exists():
        raise FileNotFoundError(f"no rule set version {version} for {deal}")
    (root / deal / "approved.json").write_text(
        json.dumps(
            {
                "version": version,
                "reviewer": reviewer,
                "comment": comment,
                "approved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            indent=1,
        ),
        encoding="utf-8",
    )


def load_ruleset(root: Path, deal: str, version: str | None = None) -> tuple[RuleSet, str]:
    """Load a version, or the approved one when ``version`` is None."""
    if version is None:
        version = json.loads((root / deal / "approved.json").read_text(encoding="utf-8"))["version"]
    data = json.loads((root / deal / f"{version}.json").read_text(encoding="utf-8"))
    return RuleSet.model_validate(data["ruleset"]), version


def load_gold(path: Path) -> RuleSet:
    g = json.loads(path.read_text(encoding="utf-8"))
    return RuleSet.model_validate({"rules": g["rules"], "unstructured": g["unstructured"]})
