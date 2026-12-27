from collections.abc import Mapping, Sequence
import csv
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any

import openpyxl
import xlrd

from ssc_app.domain.models import AllPatterns

SUPPORTED_EXTENSIONS = frozenset({".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls"})


def _normalize_header(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _cell_to_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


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
    return [row for row in reader]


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

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for rec in records:
            writer.writerow([rec.get(h, "") for h in headers])

    workbook = openpyxl.Workbook()
    try:
        sheet = workbook.active
        if sheet is not None:
            sheet.append(list(headers))
            for rec in records:
                sheet.append([rec.get(h, "") for h in headers])
        workbook.save(xlsx_path)
    finally:
        workbook.close()

    return csv_path, xlsx_path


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


def detect_pattern_name(headers: Sequence[str], all_patterns: AllPatterns) -> str:
    """Match file headers against loaded patterns by column count and diagnostic columns."""
    normalized_headers = [_normalize_header(h) for h in headers]

    for pattern_name, settings in all_patterns.items():
        columns = settings.gui.columns
        if len(normalized_headers) != len(columns):
            continue

        diagnostic_cols = [
            col
            for col in columns
            if col.name in settings.validation.diagnostic_columns
        ]
        if all(
            col.number < len(normalized_headers)
            and normalized_headers[col.number] == _normalize_header(col.title)
            for col in diagnostic_cols
        ):
            return pattern_name

    return "unknown"
