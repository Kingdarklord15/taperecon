from __future__ import annotations

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from taperecon.analytics.metrics import MetricValue
from taperecon.llm.client import CachedLLM, FakeLLM, LLMValidationError
from taperecon.recon.reconcile import classify, reconcile, report_continuity, reporting_precision
from taperecon.reports.labels import (
    LineLabel,
    apply_labels,
    curated_labels,
    llm_labels,
    validate_labels,
)
from taperecon.reports.servicer import (
    ReportedFigure,
    collection_period,
    parse_certificate,
    parse_number,
)

CERT = Path(__file__).parents[2] / "data/sample/carmax-2025-2/2026-10/a2025-2ex991111626.htm"
OCT = date(2026, 10, 31)


@pytest.fixture(scope="module")
def lines():  # type: ignore[no-untyped-def]
    return parse_certificate(CERT)


def test_parse_number() -> None:
    assert parse_number("715582019.31") == D("715582019.31")
    assert parse_number("1,234.50") == D("1234.50")
    assert parse_number("(12.00)") == D("-12.00")
    assert parse_number("2.2682") == D("2.2682")
    assert parse_number("No") is None
    assert parse_number("Ln 74e / Ln 5") is None


def test_certificate_lines_from_real_report(lines) -> None:  # type: ignore[no-untyped-def]
    by = {x.line_id: x for x in lines}
    assert collection_period(CERT) == (date(2026, 10, 1), OCT)
    assert by["5"].values == [D("688360090.96")] and by["5"].units == ["USD"]
    assert by["6"].values == [D("43989")]
    assert by["12"].values == [D("9.52")] and by["12"].units == ["pct"]
    assert by["74a"].values == [D("599"), D("10092188.31")]
    assert by["8i"].values == [D("705002597.57"), D("677780669.22")]
    assert by["75"].text_values == ["No"]
    assert (by["5"].table, by["5"].row) == (1, 6)
    assert "29r#2" in by  # the certificate itself repeats sub-line "r." under line 29


def test_curated_labels_validate_and_cite(lines) -> None:  # type: ignore[no-untyped-def]
    labs = curated_labels("carmax")
    metrics = {lab.metric for lab in labs}
    assert validate_labels(labs, lines, metrics) == []
    figs = {f.metric: f for f in apply_labels(labs, lines, OCT, "src")}
    assert figs["wac"].value == D("0.0952")
    assert figs["dpd_31_60_balance"].value == D("10092188.31")
    assert figs["dpd_31_60_balance"].location == "table 5, row 4, line 74a, value 2 of 2"
    assert "10,092,188.31" in figs["dpd_31_60_balance"].raw_text


def test_validate_labels_catches_hallucinations(lines) -> None:  # type: ignore[no-untyped-def]
    bad = [
        LineLabel(line_id="999", value_index=0, metric="wac", label_contains="x"),
        LineLabel(
            line_id="12", value_index=3, metric="wac", label_contains="Weighted Average Coupon"
        ),
        LineLabel(
            line_id="12", value_index=0, metric="nope", label_contains="Weighted Average Coupon"
        ),
        LineLabel(line_id="13", value_index=0, metric="wa_original_term", label_contains="Coupon"),
    ]
    problems = validate_labels(bad, lines, {"wac", "wa_original_term"})
    assert len(problems) == 4
    assert any("no such line" in p for p in problems)
    assert any("not found in" in p for p in problems)


def _llm_answer(*labels: dict[str, Any]) -> dict[str, Any]:
    return {"labels": list(labels)}


GOOD = {
    "line_id": "12",
    "value_index": 0,
    "metric": "wac",
    "scale": "0.01",
    "label_contains": "Weighted Average Coupon",
    "confidence": 0.95,
    "reason": "WAC",
}


def test_llm_labeler_retries_after_hallucinated_label(lines, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    hallucinated = {**GOOD, "label_contains": "Average Interest Rate"}  # not in the document
    fake = FakeLLM({"label_report_lines.v1": [_llm_answer(hallucinated), _llm_answer(GOOD)]})
    labels, usage = llm_labels(fake, lines, {"wac": "weighted average coupon"})
    assert [lab.metric for lab in labels] == ["wac"]
    assert usage.attempts == 2
    assert "previous answer was invalid" in fake.calls[1][2]


def test_llm_labeler_gives_up_after_max_retries(lines) -> None:  # type: ignore[no-untyped-def]
    bad = {**GOOD, "line_id": "999"}
    fake = FakeLLM({"label_report_lines.v1": [_llm_answer(bad)] * 3})
    with pytest.raises(LLMValidationError):
        llm_labels(fake, lines, {"wac": "weighted average coupon"})
    assert len(fake.calls) == 3  # 1 + max_retries(2)


def test_cached_llm_calls_model_once(lines, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    fake = FakeLLM({"label_report_lines.v1": [_llm_answer(GOOD)]})
    cached = CachedLLM(fake, tmp_path)
    llm_labels(cached, lines, {"wac": "w"})
    _, usage = llm_labels(cached, lines, {"wac": "w"})
    assert len(fake.calls) == 1 and usage.cached
    assert len(list(tmp_path.glob("*.json"))) == 1
    assert json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))[
        "output"
    ] == _llm_answer(GOOD)


class TestReportingPrecision:
    def test_examples(self) -> None:
        assert reporting_precision(D("9.52"), D("0.01")) == D("0.00005")
        assert reporting_precision(D("688360090.96"), D(1)) == D("0.005")
        assert reporting_precision(D("43989"), D(1)) == D("0.5")
        assert reporting_precision(D("67.01"), D(1)) == D("0.005")

    def test_trailing_zeros_count(self) -> None:
        assert reporting_precision(D("1.50"), D(1)) == D("0.005")
        assert reporting_precision(D("1.5"), D(1)) == D("0.05")


def test_classify() -> None:
    assert classify(D("0.004"), D("100"), D("0.005")) == ("match", "none")
    assert classify(D("-645.21"), D("744970764.16"), D("0.01")) == ("break", "minor")
    assert classify(D("1"), D("550"), D("0.5")) == ("break", "major")
    assert classify(D("1"), D("0"), D("0")) == ("break", "major")


def _mv(metric: str, value: str, unit: str = "USD") -> MetricValue:
    return MetricValue(metric=metric, value=D(value), unit=unit, formula="f")


def _fig(metric: str, value: str, period: date = OCT) -> ReportedFigure:
    return ReportedFigure(
        metric=metric,
        value=D(value),
        period=period,
        source_file="s",
        location="loc",
        raw_text="raw",
        line_id="1",
        label="l",
    )


def test_reconcile_rows() -> None:
    rows = reconcile(
        [
            _mv("pool_balance_end", "688359257.04"),
            _mv("wac", "0.0952203153", "ratio"),
            _mv("loan_count_active_end", "43989", "count"),
            _mv("unreported", "1"),
        ],
        [
            _fig("pool_balance_end", "688360090.96"),
            _fig("wac", "0.0952"),
            _fig("loan_count_active_end", "43989"),
            _fig("not_computed", "5"),
        ],
        {"wac": D("0.01")},
    )
    by = {r.metric: r for r in rows}
    assert set(by) == {"pool_balance_end", "wac", "loan_count_active_end"}
    assert (
        by["pool_balance_end"].diff == D("-833.92") and by["pool_balance_end"].severity == "minor"
    )
    assert by["wac"].status == "match" and by["wac"].tolerance == D("0.00005")
    assert by["loan_count_active_end"].status == "match"
    assert by["pool_balance_end"].evidence.location == "loc"


def test_report_continuity() -> None:
    sep, oct_ = date(2026, 9, 30), OCT
    rows = report_continuity(
        {sep: [_fig("pool_balance_end", "100", sep)], oct_: [_fig("pool_balance_begin", "100.01")]}
    )
    assert len(rows) == 1 and rows[0].diff == D("0.01") and rows[0].status == "break"
