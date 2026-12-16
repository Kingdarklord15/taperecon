"""Map parsed servicer-report lines onto canonical metrics, producing cited ``ReportedFigure``s.

Two labelers share one validator:

* ``curated_labels(servicer)`` - a reviewed JSON map per servicer (``label_maps/*.json``).
* ``llm_labels(client, lines, metrics)`` - the LLM proposes (line_id, value_index, metric,
  scale) with a confidence and reason; it never supplies numbers. Values are always read by
  code from the parsed line.

``validate_labels`` rejects any label whose line doesn't exist, whose value index is out of
range, whose metric isn't canonical, or whose ``label_contains`` text isn't actually in the
line's label (the anti-hallucination check for this step).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from taperecon.llm.client import LLMClient, Prompt, Usage, structured_call
from taperecon.reports.servicer import ReportedFigure, ReportLine

MAPS = Path(__file__).with_name("label_maps")


class LineLabel(BaseModel):
    line_id: str
    value_index: int = Field(ge=0)
    metric: str
    scale: Literal["1", "0.01"] = "1"  # 0.01 converts a reported percent to a ratio
    label_contains: str
    confidence: float = Field(default=1.0, ge=0, le=1)
    reason: str = ""


class LabelSet(BaseModel):
    labels: list[LineLabel]


def curated_labels(servicer: str) -> list[LineLabel]:
    data = json.loads((MAPS / f"{servicer}.json").read_text(encoding="utf-8"))
    return [LineLabel.model_validate(x) for x in data["labels"]]


def validate_labels(
    labels: list[LineLabel], lines: list[ReportLine], metrics: set[str]
) -> list[str]:
    """Return a list of problems (empty = valid)."""
    by_id = {line.line_id: line for line in lines}
    problems = []
    seen: set[str] = set()
    for lab in labels:
        line = by_id.get(lab.line_id)
        if line is None:
            problems.append(f"{lab.line_id}: no such line in the report")
            continue
        if lab.value_index >= len(line.values):
            problems.append(
                f"{lab.line_id}: value_index {lab.value_index} but line has {len(line.values)} values"
            )
        if lab.metric not in metrics:
            problems.append(f"{lab.line_id}: unknown metric {lab.metric!r}")
        if lab.label_contains.lower() not in line.label.lower():
            problems.append(
                f"{lab.line_id}: label text {lab.label_contains!r} not found in {line.label!r}"
            )
        if lab.metric in seen:
            problems.append(f"{lab.metric}: mapped more than once")
        seen.add(lab.metric)
    return problems


def apply_labels(
    labels: list[LineLabel], lines: list[ReportLine], period: date, source_file: str
) -> list[ReportedFigure]:
    by_id = {line.line_id: line for line in lines}
    out = []
    for lab in labels:
        line = by_id[lab.line_id]
        out.append(
            ReportedFigure(
                metric=lab.metric,
                value=line.values[lab.value_index] * Decimal(lab.scale),
                period=period,
                source_file=source_file,
                location=f"table {line.table}, row {line.row}, line {line.line_id}, value {lab.value_index + 1} of {len(line.values)}",
                raw_text=line.raw_text,
                line_id=line.line_id,
                label=line.label,
            )
        )
    return out


def llm_labels(
    client: LLMClient, lines: list[ReportLine], metrics: dict[str, str]
) -> tuple[list[LineLabel], Usage]:
    """Ask the model to label report lines. ``metrics`` maps canonical name -> formula text."""
    prompt = Prompt.load("label_report_lines", 1)
    lines_txt = "\n".join(
        f"{x.line_id} | {x.label} | values={[str(v) for v in x.values]} units={x.units}"
        for x in lines
        if x.values
    )
    metrics_txt = "\n".join(f"- {k}: {v}" for k, v in metrics.items())

    def check(ls: LabelSet) -> None:
        problems = validate_labels(ls.labels, lines, set(metrics))
        if problems:
            raise ValueError("; ".join(problems[:10]))

    result, usage = structured_call(
        client, prompt, LabelSet, extra_validator=check, lines=lines_txt, metrics=metrics_txt
    )
    return result.labels, usage
