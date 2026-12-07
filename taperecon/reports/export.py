"""Monthly reconciliation pack: Excel workbook + PDF summary.

Sheets / sections: Summary, Metrics, Reconciliation, Breaks & investigations, Rules, Approval,
Audit log. Everything comes from the pipeline state; nothing is recomputed here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

HEADER_FILL = PatternFill("solid", fgColor="DDE7F0")


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list[Any]]) -> None:
    ws = wb.create_sheet(title)
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = HEADER_FILL
    for r in rows:
        ws.append([("" if v is None else v) for v in r])
    for i, h in enumerate(header, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200] if i - 1 < len(r)])
        ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 80)
    ws.freeze_panes = "A2"


def _inv_counts(invs: list[dict[str, Any]]) -> str:
    if not invs:
        return "none"
    k = {
        p: [i["metric"] for i in invs if i["conclusion"].startswith(p)]
        for p in ("EXPLAINED", "PARTLY", "UNEXPLAINED")
    }
    return f"{len(invs)} metrics investigated: {len(k['EXPLAINED'])} explained ({', '.join(k['EXPLAINED']) or '-'}), {len(k['PARTLY'])} partly explained ({', '.join(k['PARTLY']) or '-'}), {len(k['UNEXPLAINED'])} unexplained"


def summary_lines(state: dict[str, Any]) -> list[tuple[str, str]]:
    recon = state.get("recon_rows", [])
    breaks = [r for r in recon if r["status"] == "break"]
    review = state.get("review") or {}
    return [
        ("Deal", state["deal_name"]),
        ("Period", state["period"]),
        ("Run id", state["run_id"]),
        ("Rule set version", state.get("rule_version", "")),
        ("Figures reconciled", str(len(recon))),
        ("Matches", str(len(recon) - len(breaks))),
        ("Breaks", f"{len(breaks)} ({sum(r['severity'] == 'major' for r in breaks)} major)"),
        ("Investigations", _inv_counts(state.get("investigations", []))),
        (
            "Review",
            f"{review.get('action', 'pending')} by {review.get('reviewer', '-')}: {review.get('comment', '')}",
        ),
    ]


def export_excel(state: dict[str, Any], audit_events: list[dict[str, Any]], path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Summary"
    for k, v in summary_lines(state):
        ws.append([k, v])
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 120
    _sheet(
        wb,
        "Metrics",
        ["metric", "value", "unit", "group", "formula"],
        [
            [m["metric"], m["value"], m["unit"], m["group"], m["formula"]]
            for m in state.get("metrics", [])
        ],
    )
    _sheet(
        wb,
        "Reconciliation",
        [
            "metric",
            "ours",
            "reported",
            "diff",
            "diff_pct",
            "tolerance",
            "status",
            "severity",
            "citation",
            "raw_text",
        ],
        [
            [
                r["metric"],
                r["ours"],
                r["reported"],
                r["diff"],
                r["diff_pct"],
                r["tolerance"],
                r["status"],
                r["severity"],
                r["evidence"]["location"],
                r["evidence"]["raw_text"],
            ]
            for r in state.get("recon_rows", [])
        ],
    )
    inv_rows = []
    for i in state.get("investigations", []):
        if not i["hypotheses"]:
            inv_rows.append([i["metric"], i["conclusion"], "", "", "", ""])
        for h in i["hypotheses"]:
            for res in h["results"]:
                inv_rows.append(
                    [
                        i["metric"],
                        i["conclusion"],
                        h["statement"],
                        h["check"]["variant"],
                        res["period"],
                        f"verified={h['verified']} residual={res['residual']} explained={res['explained_fraction']}",
                    ]
                )
    _sheet(
        wb,
        "Investigations",
        ["metric", "conclusion", "hypothesis", "check", "period", "result"],
        inv_rows,
    )
    _sheet(
        wb,
        "Rules",
        [
            "rule_id",
            "kind",
            "description",
            "in_scope",
            "passed",
            "failed",
            "unknown",
            "quantity",
            "met",
        ],
        [
            [
                r["rule_id"],
                r["kind"],
                r["description"],
                r["in_scope"],
                r["passed"],
                r["failed"],
                r["unknown"],
                r.get("quantity"),
                r.get("met"),
            ]
            for r in state.get("rule_results", [])
        ],
    )
    rv = state.get("review") or {}
    _sheet(
        wb,
        "Approval",
        ["action", "reviewer", "comment", "at"],
        [[rv.get("action"), rv.get("reviewer"), rv.get("comment"), rv.get("at")]],
    )
    _sheet(
        wb,
        "Audit log",
        ["seq", "ts", "actor", "step", "event", "model", "rule_version", "hash"],
        [
            [
                e["seq"],
                e["ts"],
                e["actor"],
                e["step"],
                e["event"],
                e.get("model"),
                e.get("rule_version"),
                e["hash"][:16],
            ]
            for e in audit_events
        ],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _latin1(s: str) -> str:
    return (
        s.replace("−", "-")
        .replace("Σ", "sum ")
        .replace("×", "x")
        .replace("≥", ">=")
        .replace("≤", "<=")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )


def export_pdf(state: dict[str, Any], path: Path) -> Path:
    pdf = FPDF(orientation="L")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(
        0,
        10,
        _latin1(f"Reconciliation pack - {state['deal_name']} - {state['period']}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 9)
    for k, v in summary_lines(state):
        pdf.multi_cell(0, 5, _latin1(f"{k}: {v}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, "Reconciliation", new_x="LMARGIN", new_y="NEXT")
    widths = [62, 38, 38, 34, 22, 20, 60]
    pdf.set_font("Helvetica", "B", 8)
    for w, h in zip(
        widths,
        ["Metric", "Ours", "Reported", "Diff", "Status", "Severity", "Citation"],
        strict=True,
    ):
        pdf.cell(w, 6, h, border=1)
    pdf.ln()
    pdf.set_font("Helvetica", "", 8)
    for r in state.get("recon_rows", []):
        for w, v in zip(
            widths,
            [
                r["metric"],
                r["ours"],
                r["reported"],
                r["diff"],
                r["status"],
                r["severity"],
                r["evidence"]["location"],
            ],
            strict=True,
        ):
            pdf.cell(w, 5, _latin1(str(v))[:48], border=1)
        pdf.ln()
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(
        0,
        7,
        "Break investigations (verified = checked by code in every period)",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font("Helvetica", "", 8)
    for i in state.get("investigations", []):
        pdf.multi_cell(
            0, 5, _latin1(f"- {i['metric']}: {i['conclusion']}"), new_x="LMARGIN", new_y="NEXT"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path
