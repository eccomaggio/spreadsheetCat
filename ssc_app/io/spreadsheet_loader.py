from collections.abc import Mapping, Sequence
import csv
from io import BytesIO, StringIO
from pathlib import Path
import re
from typing import Any

import openpyxl
import xlrd

from ssc_app.domain.models import AllPatterns, ColumnInfo

SUPPORTED_EXTENSIONS = frozenset({".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls"})
_EXCEL_ESCAPE_RE = re.compile(r"_x([0-9a-fA-F]{4})_")
_CONTROL_WS_RE = re.compile(r"[\r\n\t]+")


def _normalize_header(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _cell_to_str(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = _EXCEL_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), text)
    return _CONTROL_WS_RE.sub(" ", text)


def _rows_to_headers_and_records(
    rows: list[list[str]],
) -> tuple[list[str], list[dict[str, str]]]:
    if not rows:
        return [], []

    headers = rows[0]
    width = len(headers)
    records: list[dict[str, str]] = []
    for row in rows[1:]:
        padded = row + [""] * max(0, width - len(row))
        records.append({headers[i]: padded[i] for i in range(width)})
    return headers, records


def _load_delimited_rows(data: bytes, extension: str) -> list[list[str]]:
    text = data.decode("utf-8-sig")
    if not text.strip():
        return []

    if extension == ".csv":
        delimiter = ","
    elif extension == ".tsv":
        delimiter = "\t"
    else:
        # For .txt, prefer tab unless the header line clearly uses commas.
        first_line = text.splitlines()[0]
        delimiter = "\t" if "\t" in first_line or "," not in first_line else ","

    reader = csv.reader(StringIO(text), delimiter=delimiter)
    return [[_cell_to_str(cell) for cell in row] for row in reader]


def _load_openpyxl_rows(data: bytes) -> list[list[str]]:
    workbook = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        sheet = workbook.active
        if sheet is None:
            return []
        return [
            [_cell_to_str(cell) for cell in row]
            for row in sheet.iter_rows(values_only=True)
        ]
    finally:
        workbook.close()


def _load_xls_rows(data: bytes) -> list[list[str]]:
    workbook = xlrd.open_workbook(file_contents=data)
    if workbook.nsheets == 0:
        return []
    sheet = workbook.sheet_by_index(0)
    return [
        [_cell_to_str(sheet.cell_value(row_idx, col_idx)) for col_idx in range(sheet.ncols)]
        for row_idx in range(sheet.nrows)
    ]


def serialize_records_csv_bytes(
    headers: Sequence[str],
    records: Sequence[Mapping[str, str]],
) -> bytes:
    buf = StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(headers)
    for rec in records:
        writer.writerow([rec.get(h, "") for h in headers])
    return buf.getvalue().encode("utf-8")


def serialize_records_xlsx_bytes(
    headers: Sequence[str],
    records: Sequence[Mapping[str, str]],
) -> bytes:
    buf = BytesIO()
    workbook = openpyxl.Workbook()
    try:
        sheet = workbook.active
        if sheet is not None:
            sheet.append(list(headers))
            for rec in records:
                sheet.append([rec.get(h, "") for h in headers])
        workbook.save(buf)
    finally:
        workbook.close()
    return buf.getvalue()


def save_records_csv_and_xlsx(
    output_dir: Path,
    base_name: str,
    headers: Sequence[str],
    records: Sequence[Mapping[str, str]],
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = Path(base_name).stem or "records"
    csv_path = output_dir / f"{safe_stem}.csv"
    xlsx_path = output_dir / f"{safe_stem}.xlsx"

    csv_path.write_bytes(serialize_records_csv_bytes(headers, records))
    xlsx_path.write_bytes(serialize_records_xlsx_bytes(headers, records))

    return csv_path, xlsx_path


def append_deleted_record_csv(
    output_dir: Path,
    base_name: str,
    headers: Sequence[str],
    record: Mapping[str, str],
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = Path(base_name).stem or "records"
    deleted_csv_path = output_dir / f"{safe_stem}_deleted.csv"
    needs_header = (
        not deleted_csv_path.exists() or deleted_csv_path.stat().st_size == 0
    )
    with deleted_csv_path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        if needs_header:
            writer.writerow(headers)
        writer.writerow([record.get(h, "") for h in headers])
    return deleted_csv_path


def load_spreadsheet_rows(
    filename: str,
    data: bytes,
) -> tuple[list[str], list[dict[str, str]]]:
    """Load headers and row dicts from CSV, TSV, TXT, XLSX, XLSM, or XLS bytes."""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(f"Unsupported file type {ext!r}. Expected one of: {supported}")

    if ext in {".csv", ".tsv", ".txt"}:
        rows = _load_delimited_rows(data, ext)
    elif ext in {".xlsx", ".xlsm"}:
        rows = _load_openpyxl_rows(data)
    else:
        rows = _load_xls_rows(data)

    return _rows_to_headers_and_records(rows)


def detect_matching_pattern_names(
    headers: Sequence[str], all_patterns: AllPatterns
) -> list[str]:
    """Return all pattern names whose column count and diagnostic columns match headers."""
    normalized_headers = [_normalize_header(h) for h in headers]
    matches: list[str] = []

    for pattern_name, settings in all_patterns.items():
        columns = settings.gui.columns
        if len(normalized_headers) != len(columns):
            continue

        diagnostic_cols = [
            col
            for col in columns
            if col.name in settings.validation.diagnostic_columns
        ]

        def _matches_diagnostic(
            col: ColumnInfo, diagnostic_patterns: dict[str, str]
        ) -> bool:
            if col.number >= len(normalized_headers):
                return False
            header_text = normalized_headers[col.number]
            needle = diagnostic_patterns.get(col.name)
            if needle is not None:
                return _normalize_header(needle) in header_text
            return header_text == _normalize_header(col.title)

        if all(
            _matches_diagnostic(col, settings.validation.diagnostic_patterns)
            for col in diagnostic_cols
        ):
            matches.append(pattern_name)

    return matches


def detect_pattern_name(headers: Sequence[str], all_patterns: AllPatterns) -> str:
    """Match file headers against loaded patterns by column count and diagnostic columns."""
    matches = detect_matching_pattern_names(headers, all_patterns)
    return matches[0] if matches else "unknown"
