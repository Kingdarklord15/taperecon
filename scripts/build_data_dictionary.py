"""Generate the Schedule AL auto-loan field dictionary from the official SEC XSD.

Inputs (vendored, unmodified, from SEC "EDGAR ABS XML Technical Specification" v3.1,
https://www.sec.gov/files/absxml-31.zip):
    taperecon/schema/sec/eis_ABS_AutoLoanAssetData.xsd
    taperecon/schema/sec/eis_Common.xsd
    taperecon/schema/sec/eis_ABS_Common.xsd

Outputs:
    taperecon/schema/autoloan_fields.json   machine-readable, used by the cracker
    docs/data_dictionary.md                 the generated table between AUTO-GENERATED markers;
                                            hand-written sections outside the markers are kept

Nothing here is typed from memory: element names, item numbers, descriptions, types and code
lists all come from the XSD (the item/description text is the XML comment directly before
each element; code labels are the xs:documentation of each enumerated type).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
SEC = ROOT / "taperecon" / "schema" / "sec"
OUT_JSON = ROOT / "taperecon" / "schema" / "autoloan_fields.json"
OUT_MD = ROOT / "docs" / "data_dictionary.md"
XS = "{http://www.w3.org/2001/XMLSchema}"
SOURCE = "SEC EDGAR ABS XML Technical Specification v3.1 (absxml-31.zip, 2023-09-18)"

BEGIN = "<!-- BEGIN AUTO-GENERATED: scripts/build_data_dictionary.py -->"
END = "<!-- END AUTO-GENERATED -->"


def simple_types(path: Path) -> dict[str, etree._Element]:
    tree = etree.parse(str(path))
    return {
        str(el.get("name")): el for el in tree.getroot().iter(f"{XS}simpleType") if el.get("name")
    }


def parse_code_labels(doc: str, codes: list[str]) -> dict[str, str]:
    """Split 'Item X - Enumerated values and descriptions: 1: A, 2: B, c, 98: C' into labels,
    using the known enumeration values as anchors (labels may themselves contain commas)."""
    body = doc.split("descriptions:", 1)[1] if "descriptions:" in doc else doc
    positions: list[tuple[int, str]] = []
    cursor = 0
    for code in codes:
        m = re.compile(rf"(?:^|,\s*|\s){re.escape(code)}:\s").search(body, cursor)
        if not m:
            return {}
        positions.append((m.start(), code))
        cursor = m.end()
    labels: dict[str, str] = {}
    for i, (_start, code) in enumerate(positions):
        label_start = body.index(f"{code}:", positions[i][0]) + len(code) + 1
        label_end = positions[i + 1][0] if i + 1 < len(positions) else len(body)
        labels[code] = body[label_start:label_end].strip().strip(",").strip()
    return labels


def kind_of(type_name: str, local: dict[str, etree._Element]) -> str:
    base = type_name.split(":", 1)[-1]
    if base in local:
        return "code"
    if base.startswith("DECIMAL"):
        return "decimal"
    if base.startswith("INTEGER"):
        return "integer"
    if base == "DATE_TYPE":
        return "date"  # MM-DD-YYYY (pattern \d{1,2}-\d{1,2}-\d{4})
    if base == "DATE_MM_YYYY_TYPE":
        return "month"  # MM/YYYY
    if base == "TRUE_FALSE_TYPE":
        return "bool"
    if base.startswith("STRING"):
        return "string"
    raise ValueError(f"unmapped XSD type {type_name}")


def build() -> list[dict[str, Any]]:
    xsd = SEC / "eis_ABS_AutoLoanAssetData.xsd"
    local = simple_types(xsd)
    common = {**simple_types(SEC / "eis_Common.xsd"), **simple_types(SEC / "eis_ABS_Common.xsd")}
    tree = etree.parse(str(xsd))
    asset_type = next(
        ct for ct in tree.getroot().iter(f"{XS}complexType") if ct.get("name") == "ASSET_TYPE"
    )
    seq = asset_type.find(f"{XS}sequence")
    assert seq is not None
    fields: list[dict[str, Any]] = []
    pending_comment = ""
    for node in seq:
        if isinstance(node, etree._Comment):
            pending_comment = (node.text or "").strip()
            continue
        if node.tag != f"{XS}element":
            continue
        name, type_name = node.get("name"), node.get("type")
        assert name and type_name
        m = re.match(r"(Item [^-]+?)\s*-\s*(.*)", pending_comment, re.S)
        item, desc = (m.group(1).strip(), " ".join(m.group(2).split())) if m else ("", "")
        kind = kind_of(type_name, local)
        spec: dict[str, Any] = {
            "name": name,
            "item": item,
            "description": desc,
            "xsd_type": type_name,
            "kind": kind,
            "required": node.get("minOccurs", "1") != "0",
            "multi": node.get("maxOccurs") == "unbounded",
        }
        base = type_name.split(":", 1)[-1]
        st = local.get(base) if kind == "code" else common.get(base)
        if st is not None:
            restr = st.find(f"{XS}restriction")
            if kind == "code" and restr is not None:
                codes = [e.get("value") for e in restr.findall(f"{XS}enumeration")]
                doc = " ".join(
                    " ".join("".join(str(t) for t in d.itertext()).split())
                    for d in st.iter(f"{XS}documentation")
                )
                spec["codes"] = parse_code_labels(doc, [c for c in codes if c]) or {
                    c: "" for c in codes if c
                }
            if restr is not None:
                for facet in ("minInclusive", "maxInclusive", "pattern", "maxLength"):
                    f = restr.find(f"{XS}{facet}")
                    if f is not None:
                        spec.setdefault("facets", {})[facet] = f.get("value")
        fields.append(spec)
        pending_comment = ""
    return fields


def render_md(fields: list[dict[str, Any]]) -> str:
    lines = [
        BEGIN,
        "",
        f"Source: {SOURCE}, `eis_ABS_AutoLoanAssetData.xsd`. {len(fields)} fields. "
        "Item numbers refer to Schedule AL, Item 3 (auto loans).",
        "",
        "| # | Field (XML element) | Item | Kind | Req | Description | Codes |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, f in enumerate(fields, 1):
        codes = "; ".join(f"`{k}` {v}" for k, v in f.get("codes", {}).items())
        kind = f["kind"] + (" (multi)" if f["multi"] else "")
        desc = f["description"].replace("|", "\\|")
        lines.append(
            f"| {i} | `{f['name']}` | {f['item']} | {kind} | {'Y' if f['required'] else ''} "
            f"| {desc} | {codes.replace('|', '/')} |"
        )
    lines += ["", END]
    return "\n".join(lines)


def main() -> int:
    fields = build()
    OUT_JSON.write_text(
        json.dumps({"source": SOURCE, "fields": fields}, indent=1) + "\n", encoding="utf-8"
    )
    table = render_md(fields)
    if OUT_MD.exists() and BEGIN in OUT_MD.read_text(encoding="utf-8"):
        text = OUT_MD.read_text(encoding="utf-8")
        pre, rest = text.split(BEGIN, 1)
        post = rest.split(END, 1)[1]
        OUT_MD.write_text(pre + table + post, encoding="utf-8")
    else:
        OUT_MD.write_text(
            "# Data dictionary — Schedule AL auto loans (Form ABS-EE, EX-102)\n\n"
            "## Fields (from the official SEC schema)\n\n" + table + "\n",
            encoding="utf-8",
        )
    print(f"{len(fields)} fields -> {OUT_JSON.relative_to(ROOT)}, {OUT_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
