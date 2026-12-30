from io import BytesIO
from pathlib import Path

import openpyxl
import pytest

from ssc_app.domain.models import AllPatterns, SessionConfig
from ssc_app.io.spreadsheet_loader import (
    append_deleted_record_csv,
    detect_matching_pattern_names,
    detect_pattern_name,
    load_spreadsheet_rows,
    save_records_csv_and_xlsx,
)

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"


def test_load_csv_tsv_and_txt() -> None:
    csv_bytes = b"col_a,col_b\n1,hello\n2,world\n"
    headers, records = load_spreadsheet_rows("sample.csv", csv_bytes)
    assert headers == ["col_a", "col_b"]
    assert records == [
        {"col_a": "1", "col_b": "hello"},
        {"col_a": "2", "col_b": "world"},
    ]

    tsv_bytes = b"col_a\tcol_b\n1\thello\n"
    headers, records = load_spreadsheet_rows("sample.tsv", tsv_bytes)
    assert headers == ["col_a", "col_b"]
    assert records == [{"col_a": "1", "col_b": "hello"}]

    txt_bytes = b"col_a\tcol_b\n1\tfrom txt\n"
    headers, records = load_spreadsheet_rows("sample.txt", txt_bytes)
    assert headers == ["col_a", "col_b"]
    assert records == [{"col_a": "1", "col_b": "from txt"}]


def test_load_xlsx() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Title", "Year"])
    ws.append(["Cataloguing Guide", 2026])
    buf = BytesIO()
    wb.save(buf)

    headers, records = load_spreadsheet_rows("sample.xlsx", buf.getvalue())
    assert headers == ["Title", "Year"]
    assert records == [{"Title": "Cataloguing Guide", "Year": "2026"}]


def test_unsupported_extension_raises() -> None:
    with pytest.raises(ValueError, match="Unsupported file type"):
        load_spreadsheet_rows("sample.pdf", b"%PDF-1.4")


def test_detect_pattern_name_ignores_case_and_extra_spaces() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    art = patterns["artcats"]

    headers = [col.title for col in art.gui.columns]
    # Modify the diagnostic columns with different casing and extra whitespace.
    for col in art.gui.columns:
        if col.name in art.validation.diagnostic_columns:
            headers[col.number] = f"  {col.title.upper().replace(' ', '   ')}  "

    assert detect_pattern_name(headers, patterns) == "artcats"


def test_detect_pattern_name_returns_unknown_on_mismatch() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    art = patterns["artcats"]
    headers = [col.title for col in art.gui.columns]

    # Wrong column count
    assert detect_pattern_name(headers[:-1], patterns) == "unknown"

    # Wrong diagnostic column title
    bad_headers = list(headers)
    for col in art.gui.columns:
        if col.name in art.validation.diagnostic_columns:
            bad_headers[col.number] = "Something else"
            break
    assert detect_pattern_name(bad_headers, patterns) == "unknown"


def test_detect_pattern_name_matches_diagnostic_substring_case_insensitively() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)

    art = patterns["artcats"]
    art_headers = [col.title for col in art.gui.columns]
    art_headers[art.gui.columns["sales_code"].number] = "Sales CODE (optional)"
    art_headers[art.gui.columns["donation"].number] = "Name of DONOR / Source"
    assert detect_pattern_name(art_headers, patterns) == "artcats"

    strachan = patterns["strachan"]
    strachan_headers = [col.title for col in strachan.gui.columns]
    strachan_headers[strachan.gui.columns["artist"].number] = "Primary ARTIST Name"
    strachan_headers[strachan.gui.columns["call_number"].number] = "Library CALL No."
    assert detect_pattern_name(strachan_headers, patterns) == "strachan"


def test_append_deleted_record_csv_creates_and_appends(tmp_path: Path) -> None:
    headers = ["Title", "Barcode"]
    first = {"Title": "First Book", "Barcode": "111"}
    second = {"Title": "Second Book", "Barcode": "222"}

    path1 = append_deleted_record_csv(tmp_path, "AuctionCats.20250814.csv", headers, first)
    path2 = append_deleted_record_csv(tmp_path, "AuctionCats.20250814.csv", headers, second)

    assert path1 == tmp_path / "AuctionCats.20250814_deleted.csv"
    assert path2 == path1
    lines = path1.read_text(encoding="utf-8").splitlines()
    assert lines == [
        "Title,Barcode",
        "First Book,111",
        "Second Book,222",
    ]


def test_session_config_defaults_to_unknown() -> None:
    cfg = SessionConfig()
    assert cfg.pattern_name == "unknown"
    assert cfg.settings is None
    assert cfg.records == []


def test_save_records_csv_and_xlsx_overwrites(tmp_path: Path) -> None:
    headers = ["Title", "Barcode"]
    first_rows = [{"Title": "First Book", "Barcode": "300123456"}]
    csv_path, xlsx_path = save_records_csv_and_xlsx(
        tmp_path, "artcats_export.xlsx", headers, first_rows
    )
    assert csv_path == tmp_path / "artcats_export.csv"
    assert xlsx_path == tmp_path / "artcats_export.xlsx"
    assert load_spreadsheet_rows(csv_path.name, csv_path.read_bytes()) == (
        headers,
        first_rows,
    )
    assert load_spreadsheet_rows(xlsx_path.name, xlsx_path.read_bytes()) == (
        headers,
        first_rows,
    )

    updated_rows = [
        {"Title": "First Book", "Barcode": "300123456"},
        {"Title": "Second Book", "Barcode": "600123456"},
    ]
    save_records_csv_and_xlsx(tmp_path, "artcats_export.xlsx", headers, updated_rows)
    assert load_spreadsheet_rows(csv_path.name, csv_path.read_bytes()) == (
        headers,
        updated_rows,
    )
    assert load_spreadsheet_rows(xlsx_path.name, xlsx_path.read_bytes()) == (
        headers,
        updated_rows,
    )


def test_detect_matching_pattern_names_returns_all_matches(tmp_path: Path) -> None:
    pat_a = """\
pattern:
  name: pat_a
  gui:
    column_count: 2
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: false
    column_info:
      - [1, 1, 0, 0, line, title, Title, [diagnostic]]
      - [1, 1, 0, 1, line, year, Year, []]
"""
    pat_b = pat_a.replace("name: pat_a", "name: pat_b")
    (tmp_path / "pat_a_settings.yaml").write_text(pat_a, encoding="utf-8")
    (tmp_path / "pat_b_settings.yaml").write_text(pat_b, encoding="utf-8")

    patterns = AllPatterns.from_directory(tmp_path)
    matches = detect_matching_pattern_names(["Title", "Year"], patterns)
    assert sorted(matches) == ["pat_a", "pat_b"]
