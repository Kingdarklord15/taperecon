from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from taperecon.ingest.xml_cracker import crack_tape, parse_value
from taperecon.schema.loan import arrow_schema, code_label, fields_by_name, load_fields

SAMPLE = Path(__file__).parents[2] / "data" / "sample" / "carmax-2025-2"
NS = "http://www.sec.gov/edgar/document/absee/autoloan/assetdata"


class TestParseValue:
    def test_decimal_exact(self) -> None:
        assert parse_value("28485.75", "decimal") == Decimal("28485.75")
        assert parse_value(" 0.0649 ", "decimal") == Decimal("0.0649")
        assert parse_value("-1.74", "decimal") == Decimal("-1.74")
        assert parse_value("0.00000001", "decimal") == Decimal("1E-8")

    @pytest.mark.parametrize(
        "bad", ["", "abc", "1,234.50", "$12", "0.000000001", "NaN", "Infinity"]
    )
    def test_decimal_rejects(self, bad: str) -> None:
        with pytest.raises(ValueError):
            parse_value(bad, "decimal")

    def test_integer(self) -> None:
        assert parse_value("72", "integer") == 72
        assert parse_value("-3", "integer") == -3
        assert parse_value("+5", "integer") == 5
        for bad in ("7.0", "", "x"):
            with pytest.raises(ValueError):
                parse_value(bad, "integer")

    def test_date_mm_dd_yyyy(self) -> None:
        assert parse_value("10-01-2026", "date") == date(2026, 10, 1)
        assert parse_value("2-6-2026", "date") == date(2026, 2, 6)
        for bad in ("2026-10-01", "10/01/2026", "13-01-2026", "02-30-2026"):
            with pytest.raises(ValueError):
                parse_value(bad, "date")

    def test_month_mm_yyyy(self) -> None:
        assert parse_value("11/2024", "month") == date(2024, 11, 1)
        for bad in ("1/2024", "11-2024", "13/2024", "2024/11"):
            with pytest.raises(ValueError):
                parse_value(bad, "month")

    def test_bool_strict(self) -> None:
        assert parse_value("true", "bool") is True
        assert parse_value("false", "bool") is False
        for bad in ("True", "1", "yes", ""):
            with pytest.raises(ValueError):
                parse_value(bad, "bool")

    def test_code_and_string_strip(self) -> None:
        assert parse_value(" 98 ", "code") == "98"
        assert parse_value("Toyota", "string") == "Toyota"


def test_field_dictionary_from_xsd() -> None:
    fields = load_fields()
    names = [f.name for f in fields]
    assert len(fields) == 72
    assert len(set(names)) == 72
    assert names[:2] == ["assetTypeNumber", "assetNumber"]
    by = fields_by_name()
    assert by["zeroBalanceCode"].multi and by["zeroBalanceCode"].item == "Item 3(f)(24)(ii)"
    assert code_label("zeroBalanceCode", "4") == "Charged-off"
    assert code_label("vehicleNewUsedCode", "2") == "Used"
    assert by["reportingPeriodBeginningDate"].kind == "date"
    assert by["originationDate"].kind == "month"
    assert all(f.item.startswith("Item 3(") for f in fields)


def test_crack_sample_month() -> None:
    res = crack_tape(SAMPLE / "2026-10" / "cart20252.xml", "sample")
    assert res.n_rows == 203
    assert res.issues == []
    assert not res.unknown_elements
    assert res.periods_seen == {date(2026, 10, 31): 203}
    assert res.table.schema == arrow_schema()
    df = res.to_pandas()
    assert list(df["source_row"]) == list(range(203))
    assert df["assetNumber"].is_unique


def _write_tape(tmp: Path, records: list[str]) -> Path:
    p = tmp / "tape.xml"
    body = "".join(f"<assets>{r}</assets>" for r in records)
    p.write_text(
        f'<?xml version="1.0"?><assetData xmlns="{NS}">{body}</assetData>', encoding="utf-8"
    )
    return p


def test_bad_values_become_null_plus_issue(tmp_path: Path) -> None:
    rec = (
        "<assetTypeNumber>X</assetTypeNumber><assetNumber>A1</assetNumber>"
        "<reportingPeriodEndingDate>10-31-2026</reportingPeriodEndingDate>"
        "<originalLoanAmount>$1,000.00</originalLoanAmount>"
        "<zeroBalanceCode>1</zeroBalanceCode><zeroBalanceCode>4</zeroBalanceCode>"
        "<madeUpField>1</madeUpField>"
    )
    res = crack_tape(_write_tape(tmp_path, [rec]))
    df = res.to_pandas()
    assert df.loc[0, "originalLoanAmount"] is None or df["originalLoanAmount"].isna().all()
    assert [i.field for i in res.issues] == ["originalLoanAmount"]
    assert res.unknown_elements == {"madeUpField": 1}
    assert list(df.loc[0, "zeroBalanceCode"]) == ["1", "4"]


def test_record_without_period_is_skipped_and_reported(tmp_path: Path) -> None:
    res = crack_tape(
        _write_tape(tmp_path, ["<assetTypeNumber>X</assetTypeNumber><assetNumber>A1</assetNumber>"])
    )
    assert res.n_rows == 0
    assert [i.error for i in res.issues] == ["no period end"]


def test_chunking_does_not_change_result(tmp_path: Path) -> None:
    a = crack_tape(SAMPLE / "2026-09" / "cart20252.xml", "s", chunk_size=7)
    b = crack_tape(SAMPLE / "2026-09" / "cart20252.xml", "s", chunk_size=10_000)
    assert a.table.equals(b.table)


def test_vectorized_conversion_matches_value_by_value_reference() -> None:
    """The Arrow fast path must give exactly what parse_value gives, field by field."""
    import pyarrow as pa

    from taperecon.ingest.xml_cracker import CrackResult, _convert_python, iter_raw_assets

    path = SAMPLE / "2025-03" / "cart20252u.xml"
    fast = crack_tape(path, "s").table
    recs = list(iter_raw_assets(path))
    res = CrackResult(table=fast, source_file="s")
    for spec in load_fields():
        if spec.multi:
            continue
        raw = [(r.get(spec.name) or [None])[0] for r in recs]
        ref = pa.array(
            _convert_python(raw, spec, list(range(len(raw))), [""] * len(raw), res), spec.arrow_type
        )
        assert fast.column(spec.name).combine_chunks().equals(ref), spec.name
    assert res.issues == []


def test_fallback_handles_single_digit_dates_and_bad_ints(tmp_path: Path) -> None:
    rec = (
        "<assetTypeNumber>X</assetTypeNumber><assetNumber>A1</assetNumber>"
        "<reportingPeriodEndingDate>2-6-2026</reportingPeriodEndingDate>"
        "<originalLoanTerm>7.5</originalLoanTerm><originationDate>11/2024</originationDate>"
    )
    res = crack_tape(_write_tape(tmp_path, [rec]))
    df = res.to_pandas()
    assert df.loc[0, "period"] == date(2026, 2, 6)
    assert df.loc[0, "originationDate"] == date(2024, 11, 1)
    assert [i.field for i in res.issues] == ["originalLoanTerm"]
