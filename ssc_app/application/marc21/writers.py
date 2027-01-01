from __future__ import annotations

from datetime import date
import html
import logging
from pathlib import Path
import re

import openpyxl  # type: ignore
import openpyxl.styles
from openpyxl.utils import absolute_coordinate, quote_sheetname
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.worksheet import Worksheet  # type: ignore
from pymarc import MARCWriter, Record as PyRecord, TextWriter

from ssc_app.application.marc21.normalize import Record

logger = logging.getLogger(__name__)


def write_chu_file(
    marc_records: list[Record],
    file_name_with_path: Path,
    *,
    initials: str = "",
    email: str = "",
) -> Path:
    chu_path = file_name_with_path.with_name(
        f"holdingsupdate-{file_name_with_path.stem}.CHU.xlsx"
    )
    chu_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws: Worksheet = wb.active  # type: ignore[assignment]
    ws.title = "Recorded data"

    dark_blue = "24069B"
    lighter_dark_blue = "366092"
    light_cyan = "D2EEE7"

    ws.merge_cells("A1:E1")
    ws["A1"] = "Alma holdings information update form"

    header_font = openpyxl.styles.Font(
        name="Arial", size=16, bold=True, color=dark_blue
    )
    header_fill = openpyxl.styles.PatternFill(
        start_color=light_cyan, end_color=light_cyan, fill_type="solid"
    )
    header_alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    cell = ws["A1"]
    cell.font = header_font
    cell.fill = header_fill
    cell.alignment = header_alignment
    ws["F1"].fill = header_fill
    ws.row_dimensions[1].height = 45

    today = date.today().strftime("%d %b %Y")
    ws["A2"] = f"Date: {today}"
    ws["C2"] = "Initials:"
    ws["C2"].alignment = openpyxl.styles.Alignment(horizontal="right")
    ws["D2"] = initials
    ws["E2"] = "Contact e-mail:"
    ws["E2"].alignment = openpyxl.styles.Alignment(horizontal="right")
    ws["F2"] = email
    ws["G2"] = "(Always e-mail)"

    named_ranges = {
        "WhenEmail": "G2",
        "ContactEmail": "F2",
    }
    for name, coord in named_ranges.items():
        ref = f"{quote_sheetname(ws.title)}!{absolute_coordinate(coord)}"
        wb.defined_names.add(DefinedName(name=name, attr_text=ref))

    for col in ("A", "B", "C", "D", "E", "F"):
        sub_cell = ws[f"{col}2"]
        sub_cell.fill = header_fill
        sub_cell.font = openpyxl.styles.Font(
            name="Arial", size=8, bold=False, color=lighter_dark_blue
        )
    ws["G2"].fill = openpyxl.styles.PatternFill()
    ws["G2"].font = openpyxl.styles.Font(
        name="Arial", size=7, bold=False, color=lighter_dark_blue
    )
    ws.row_dimensions[2].height = 10

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 20
    ws.column_dimensions["D"].width = 12
    ws.column_dimensions["E"].width = 20
    ws.column_dimensions["F"].width = 30

    default_row_height = 13
    headers = ["Barcode", "Library", "Location", "Item Policy", "Process", "Shelfmark"]
    for col_idx, header in enumerate(headers, start=1):
        hdr_cell = ws.cell(row=3, column=col_idx, value=header)
        hdr_cell.font = openpyxl.styles.Font(name="Arial", bold=True, size=10)
        hdr_cell.alignment = openpyxl.styles.Alignment(horizontal="left")
    ws.row_dimensions[3].height = default_row_height

    for row_idx, record in enumerate(marc_records, start=4):
        chu_row = [record.barcode, "", "", record.item_policy, "Relocating to CSF", ""]
        for col_idx, value in enumerate(chu_row, start=1):
            data_cell = ws.cell(row=row_idx, column=col_idx, value=value)
            data_cell.alignment = openpyxl.styles.Alignment(horizontal="left")
            data_cell.font = openpyxl.styles.Font(name="Arial", bold=False, size=10)
        ws.row_dimensions[row_idx].height = default_row_height

    wb.save(chu_path)
    return chu_path


def write_marc21_files(
    records: list[PyRecord], file_name_and_path: Path
) -> tuple[Path, Path]:
    logger.info(
        f"\nWriting {len(records)} marc21 record(s) to {file_name_and_path.with_suffix('')}.mrk / .mrc"
    )
    mrk_path = file_name_and_path.with_suffix(".mrk")
    mrc_path = file_name_and_path.with_suffix(".mrc")
    write_mrk_files(records, mrk_path)
    write_mrc_binaries(records, mrc_path)
    return mrk_path, mrc_path


def write_mrk_files(data: list[PyRecord], file_name: Path = Path("out.mrk")) -> None:
    file_name.parent.mkdir(parents=True, exist_ok=True)
    with open(file_name, "w", newline="", encoding="utf-8") as fh:
        writer = TextWriter(fh)
        for record in data:
            writer.write(record)
        writer.close()


def write_mrc_binaries(data: list[PyRecord], file_name: Path = Path("out.mrc")) -> None:
    file_name.parent.mkdir(parents=True, exist_ok=True)
    with open(file_name, "wb") as fh:
        writer = MARCWriter(fh)
        for record in data:
            writer.write(record)
        writer.close()


_MRK_DATA_LINE_RE = re.compile(r"^(=[0-9]{3})\s{2}(.{2})(.*)$")
_MRK_CTRL_LINE_RE = re.compile(r"^(=(?:LDR|00[0-9]))\s{2}(.*)$")
_MRK_SUBFIELD_RE = re.compile(r"(\$[a-z0-9])")


def _format_mrk_subfields_html(body: str) -> str:
    parts = _MRK_SUBFIELD_RE.split(body)
    rendered: list[str] = []
    for part in parts:
        if not part:
            continue
        if _MRK_SUBFIELD_RE.fullmatch(part):
            rendered.append(f'<span class="mrk-sf">{html.escape(part)}</span>')
        else:
            rendered.append(html.escape(part))
    return "".join(rendered)


def format_mrk_as_html(mrk_text: str) -> str:
    blocks = [
        block
        for block in re.split(r"\r?\n\s*\r?\n", mrk_text.strip())
        if block.strip()
    ]
    total = len(blocks)
    record_sections: list[str] = []

    for idx, block in enumerate(blocks):
        lines_html: list[str] = []
        for raw_line in block.splitlines():
            if ctrl_match := _MRK_CTRL_LINE_RE.match(raw_line):
                tag, body = ctrl_match.groups()
                prefix_html = f'<span class="mrk-tag">{html.escape(tag)}</span>'
                value_html = html.escape(body)
            elif data_match := _MRK_DATA_LINE_RE.match(raw_line):
                tag, ind, body = data_match.groups()
                prefix_html = (
                    f'<span class="mrk-tag">{html.escape(tag)}</span>'
                    f'  <span class="mrk-ind">{html.escape(ind)}</span>'
                )
                value_html = _format_mrk_subfields_html(body)
            else:
                prefix_html = ""
                value_html = html.escape(raw_line)
            lines_html.append(
                f'<div class="mrk-line">'
                f'<span class="mrk-prefix">{prefix_html}</span>'
                f'<span class="mrk-value">{value_html}</span>'
                f"</div>"
            )

        record_sections.append(
            f'<section id="mrk-rec-{idx}" class="mrk-record">'
            f'<div class="mrk-record-header">Record {idx + 1} of {total}</div>'
            f'{"".join(lines_html)}'
            f"</section>"
        )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        "  <style>\n"
        "    * { box-sizing: border-box; }\n"
        "    body.mrk-body {\n"
        "      margin: 0;\n"
        "      padding: 0.75rem;\n"
        "      background-color: #f8fafc;\n"
        "      color: #1f2937;\n"
        '      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;\n'
        "      font-size: 0.8rem;\n"
        "      line-height: 1.45;\n"
        "    }\n"
        "    .mrk-record {\n"
        "      background-color: #ffffff;\n"
        "      border: 1px solid #e2e8f0;\n"
        "      border-left: 3px solid #cbd5e1;\n"
        "      border-radius: 6px;\n"
        "      padding: 0.5rem 0.65rem;\n"
        "      margin-bottom: 0.75rem;\n"
        "      transition: border-color 180ms ease, background-color 180ms ease;\n"
        "    }\n"
        "    .mrk-record.mrk-record-active {\n"
        "      border-color: #93c5fd;\n"
        "      border-left: 4px solid #2563eb;\n"
        "      background-color: #f8fbff;\n"
        "    }\n"
        "    .mrk-record-header {\n"
        '      font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;\n'
        "      font-size: 0.72rem;\n"
        "      font-weight: 600;\n"
        "      text-transform: uppercase;\n"
        "      letter-spacing: 0.04em;\n"
        "      color: #64748b;\n"
        "      margin-bottom: 0.35rem;\n"
        "      padding-bottom: 0.25rem;\n"
        "      border-bottom: 1px solid #f1f5f9;\n"
        "    }\n"
        "    .mrk-record.mrk-record-active .mrk-record-header { color: #1d4ed8; }\n"
        "    .mrk-line {\n"
        "      display: grid;\n"
        "      grid-template-columns: 5.5rem minmax(0, 1fr);\n"
        "      column-gap: 0.35rem;\n"
        "      padding: 0.08rem 0;\n"
        "    }\n"
        "    .mrk-prefix { white-space: pre; }\n"
        "    .mrk-tag { color: #1e3a8a; font-weight: 700; }\n"
        "    .mrk-ind { color: #0f766e; font-weight: 600; }\n"
        "    .mrk-value { min-width: 0; overflow-wrap: anywhere; word-break: break-word; }\n"
        "    .mrk-sf { color: #b45309; font-weight: 700; }\n"
        "  </style>\n"
        "</head>\n"
        '<body class="mrk-body">\n'
        f'{"".join(record_sections)}\n'
        "</body>\n"
        "</html>\n"
    )
