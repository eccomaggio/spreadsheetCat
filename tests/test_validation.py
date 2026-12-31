from pathlib import Path

import pytest

from ssc_app.domain.models import (
    AllPatterns,
    Columns,
    FieldValidationRule,
    ValidationSettings,
)
from ssc_app.domain.validation import (
    apply_special_functions,
    format_date_hint,
    format_field_hint,
    format_isbn_hint,
    is_record_ignored,
    validate_field_value,
    validate_record,
    validate_records,
    validate_unique_fields,
)

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"


@pytest.mark.parametrize(
    ("value", "expected_ok"),
    [
        ("0123456789", True),
        ("012345678X", True),
        ("9780123456789", True),
        ("978-0-12-345678-9", True),
        ("12345", False),
        ("978012345678X", False),
    ],
)
def test_validate_isbn(value: str, expected_ok: bool) -> None:
    err = validate_field_value(value, FieldValidationRule(kind="isbn"))
    assert (err is None) is expected_ok


@pytest.mark.parametrize(
    ("value", "expected_ok"),
    [
        ("300123456", True),
        ("600123456", True),
        ("700123456", True),
        ("100123456", False),
        ("30012345", False),
        ("3001234567", False),
        ("30012345A", False),
    ],
)
def test_validate_barcode(value: str, expected_ok: bool) -> None:
    err = validate_field_value(value, FieldValidationRule(kind="barcode"))
    assert (err is None) is expected_ok


@pytest.mark.parametrize(
    ("value", "expected_ok"),
    [
        ("2026", True),
        ("202", False),
        ("20261", False),
        ("202a", False),
    ],
)
def test_validate_year(value: str, expected_ok: bool) -> None:
    err = validate_field_value(value, FieldValidationRule(kind="year"))
    assert (err is None) is expected_ok


@pytest.mark.parametrize(
    ("value", "expected_ok"),
    [
        ("20261226", True),
        ("20260229", False),
        ("20261301", False),
        ("2026-12-26", False),
    ],
)
def test_validate_date(value: str, expected_ok: bool) -> None:
    err = validate_field_value(value, FieldValidationRule(kind="date"))
    assert (err is None) is expected_ok


def test_validate_multi_dates() -> None:
    rule = FieldValidationRule(kind="date", multi=True)
    assert validate_field_value("20261226 20261227", rule) is None
    assert validate_field_value("20261226, 20261227", rule) is None
    assert validate_field_value("20261226/20261227", rule) is None
    assert validate_field_value("20261226 / 20261227", rule) is None
    assert validate_field_value("20261226, 20261301", rule) is not None
    assert validate_field_value("20261226/", rule) is not None


def test_validate_int_and_unsure() -> None:
    int_rule = FieldValidationRule(kind="int")
    assert validate_field_value("24", int_rule) is None
    assert validate_field_value("236?", int_rule) is not None

    unsure_int_rule = FieldValidationRule(kind="int", unsure=True)
    assert validate_field_value("236?", unsure_int_rule) is None
    assert validate_field_value("236 ?", unsure_int_rule) is None
    assert validate_field_value("?", unsure_int_rule) is not None
    assert validate_field_value("abc?", unsure_int_rule) is not None


@pytest.mark.parametrize(
    ("value", "expected_ok"),
    [
        ("212345678", True),
        ("412345678", True),
        ("312345678", False),
        ("21234567", False),
        ("2123456789", False),
        ("21234567a", False),
    ],
)
def test_validate_ou_id(value: str, expected_ok: bool) -> None:
    err = validate_field_value(value, FieldValidationRule(kind="ou_id"))
    assert (err is None) is expected_ok


def test_validate_record_with_artcats_settings() -> None:
    art = AllPatterns.from_directory(PATTERN_DATA_DIR)["artcats"]
    valid_row = {
        "langs": "eng",
        "title": "Catalogue",
        "country_name": "UK",
        "place": "Oxford",
        "publisher": "OUP",
        "pub_year": "2026",
        "pagination": "236?",
        "size": "24",
        "illustrations": "Full",
        "sale_dates": "20261226, 20261227",
        "barcode": "300123456",
    }
    assert validate_record(valid_row, art.validation) == {}

    bad_row = dict(valid_row)
    bad_row["barcode"] = "100123456"
    bad_row["sale_dates"] = "20261226, bad"
    bad_row["title"] = ""

    errs = validate_record(bad_row, art.validation)
    assert set(errs.keys()) == {"title", "barcode", "sale_dates"}
    assert validate_records([valid_row, bad_row], art.validation) == {1: errs}


def test_validation_settings_rejects_invalid_trait_combinations() -> None:
    bad_multi = Columns([[1, 1, 0, 0, "line", "notes", "Notes", ["multi"]]])
    with pytest.raises(ValueError, match="without a validation type"):
        ValidationSettings.from_columns(bad_multi)

    bad_conflict = Columns([[1, 1, 0, 0, "line", "pub_year", "Year", ["year", "int"]]])
    with pytest.raises(ValueError, match="multiple validation types"):
        ValidationSettings.from_columns(bad_conflict)


def test_validate_unique_fields() -> None:
    others = [
        {"barcode": "300123456", "isbn": "9780123456789"},
        {"barcode": "600123456", "isbn": ""},
    ]

    assert (
        validate_unique_fields(
            {"barcode": "700123456", "isbn": ""}, others, ("barcode", "isbn")
        )
        == {}
    )
    assert validate_unique_fields(
        {"barcode": "300123456", "isbn": ""}, others, ("barcode", "isbn")
    ) == {"barcode": "Duplicate value; must be unique across records."}
    assert validate_unique_fields(
        {"barcode": "700123456", "isbn": "9780123456789"}, others, ("barcode", "isbn")
    ) == {"isbn": "Duplicate value; must be unique across records."}


@pytest.mark.parametrize(
    ("value", "multi", "expected"),
    [
        ("20261226", False, "26th December, 2026"),
        ("20260101", False, "1st January, 2026"),
        ("20260102", False, "2nd January, 2026"),
        ("20260103", False, "3rd January, 2026"),
        ("20260111", False, "11th January, 2026"),
        ("20261226, 20261227", True, "26th December, 2026"),
        ("20261301", False, None),
        ("", False, None),
    ],
)
def test_format_date_hint(value: str, multi: bool, expected: str | None) -> None:
    rule = FieldValidationRule(kind="date", multi=multi)
    assert format_date_hint(value, rule) == expected


def test_format_date_hint_ignores_non_date_rules() -> None:
    assert format_date_hint("2026", FieldValidationRule(kind="year")) is None


def test_apply_special_functions_send_to_pub_year() -> None:
    art = AllPatterns.from_directory(PATTERN_DATA_DIR)["artcats"]

    # Empty pub_year + valid multi sale_dates -> inserts first date's year into pub_year
    rec = {"pub_year": "", "sale_dates": "20261226, 20270105"}
    changed = apply_special_functions(rec, art.validation, source_field="sale_dates")
    assert changed == {"pub_year": "2026"}
    assert rec["pub_year"] == "2026"

    # Non-empty pub_year -> left untouched
    rec_filled = {"pub_year": "2025", "sale_dates": "20261226"}
    assert (
        apply_special_functions(rec_filled, art.validation, source_field="sale_dates")
        == {}
    )
    assert rec_filled["pub_year"] == "2025"

    # Invalid sale_dates -> pub_year left untouched
    rec_invalid = {"pub_year": "", "sale_dates": "20261399"}
    assert (
        apply_special_functions(rec_invalid, art.validation, source_field="sale_dates")
        == {}
    )
    assert rec_invalid["pub_year"] == ""


def test_format_isbn_hint() -> None:
    isbn_rule = FieldValidationRule(kind="isbn")
    assert format_isbn_hint("9780198500001", isbn_rule) == "978-0-19-850000-1"
    assert format_isbn_hint("978-0-19-850000-1", isbn_rule) == "978-0-19-850000-1"
    assert format_isbn_hint("019850000x", isbn_rule) == "0-19-850000-X"
    assert format_isbn_hint("9781843560289", isbn_rule) == "978-1-84356-028-9"
    assert format_isbn_hint("12345", isbn_rule) is None
    assert format_isbn_hint("", isbn_rule) is None

    assert format_field_hint("9780198500001", isbn_rule) == "978-0-19-850000-1"
    assert (
        format_field_hint("20250814", FieldValidationRule(kind="date"))
        == "14th August, 2025"
    )


def test_apply_special_functions_send_year_with_target_arg() -> None:
    cols = Columns(
        [
            [1, 1, 0, 0, "line", "sale_dates", "Sale dates", ["date", "multi", "fn_send_year:auction_year"]],
            [1, 1, 0, 1, "line", "auction_year", "Auction year", ["year"]],
        ]
    )
    settings = ValidationSettings.from_columns(cols)
    assert settings.special_functions == {"sale_dates": ("send_year:auction_year",)}

    rec = {"sale_dates": "20261226, 20270105", "auction_year": "", "pub_year": ""}
    changed = apply_special_functions(rec, settings, source_field="sale_dates")
    assert changed == {"auction_year": "2026"}
    assert rec["auction_year"] == "2026"
    assert rec["pub_year"] == ""

    # Already populated target column is left untouched
    rec_filled = {"sale_dates": "20261226", "auction_year": "2024"}
    assert apply_special_functions(rec_filled, settings, source_field="sale_dates") == {}
    assert rec_filled["auction_year"] == "2024"


@pytest.mark.parametrize(
    ("barcode_val", "expected"),
    [
        ("@@ignore", True),
        ("@@IGNORE check later", True),
        ("  @@Ignore: needs research", True),
        ("@@ignored", False),
        ("ignore check later", False),
        ("Please @@ignore", False),
        ("308241108", False),
        ("", False),
    ],
)
def test_is_record_ignored(barcode_val: str, expected: bool) -> None:
    cols = Columns([[1, 1, 0, 0, "line", "barcode", "Barcode", ["ignore", "barcode"]]])
    settings = ValidationSettings.from_columns(cols)
    assert is_record_ignored({"barcode": barcode_val}, settings) is expected
