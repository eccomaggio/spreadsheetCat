from pathlib import Path
import re

import openpyxl
from pymarc import MARCReader, Record as PyRecord

from ssc_app.application.marc_21 import save_as_marc_files
from ssc_app.domain.models import AllPatterns, UserContext
from ssc_app.io.spreadsheet_loader import detect_pattern_name, load_spreadsheet_rows

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"
BENCHMARK_DIR = Path(__file__).resolve().parent / "benchmark_files"

# Temporary benchmark workaround: artcat_test_v1.mrc/.mrk omitted
# "Anonymous donation" on 876 $z when Donor note was empty. Set to False once
# the benchmark files are regenerated.
IGNORE_ANONYMOUS_DONATION_DIFF = True


def _normalize_leader(leader: str) -> str:
    if IGNORE_ANONYMOUS_DONATION_DIFF and len(leader) >= 17:
        return "<LEN>" + leader[5:12] + "<BASE>" + leader[17:]
    return leader


def _normalize_mrk_line(line: str) -> str:
    if IGNORE_ANONYMOUS_DONATION_DIFF and line.startswith("=LDR  "):
        return "=LDR  " + _normalize_leader(line[6:])
    if line.startswith("=005  "):
        return "=005  <TIMESTAMP>"
    if line.startswith("=008  ") and len(line) >= 12:
        return "=008  <YYMMDD>" + line[12:]
    if IGNORE_ANONYMOUS_DONATION_DIFF and line.startswith("=876  "):
        line = line.replace("$zAnonymous donation", "")
    line = re.sub(
        r"donation [A-Z][a-z]{2} \d{4}",
        "donation <MMM YYYY>",
        line,
    )
    if line.startswith("=500  "):
        return line[:6] + re.sub(r" {2,}", " ", line[6:])
    return line


def _record_signature(rec: PyRecord) -> tuple[str, list[tuple[str, tuple[str, str] | None, str]]]:
    fields_sig: list[tuple[str, tuple[str, str] | None, str]] = []
    for fld in rec.fields:
        if fld.tag == "005":
            val = "<TIMESTAMP>"
        elif fld.tag == "008":
            raw_val = fld.data or ""
            val = "<YYMMDD>" + raw_val[6:]
        elif fld.is_control_field():
            val = fld.data or ""
        else:
            subfields = fld.subfields
            if IGNORE_ANONYMOUS_DONATION_DIFF and fld.tag == "876":
                subfields = [
                    sf
                    for sf in subfields
                    if not (sf.code == "z" and sf.value == "Anonymous donation")
                ]
            val = "|".join(f"${sf.code}{sf.value}" for sf in subfields)
            if fld.tag in ("500", "876"):
                val = re.sub(
                    r"donation [A-Z][a-z]{2} \d{4}",
                    "donation <MMM YYYY>",
                    val,
                )
                if fld.tag == "500":
                    val = re.sub(r" {2,}", " ", val)
        ind = (fld.indicator1, fld.indicator2) if not fld.is_control_field() else None
        fields_sig.append((fld.tag, ind, val))
    return (_normalize_leader(str(rec.leader)), fields_sig)


def test_artcat_benchmark_structural_comparison(tmp_path: Path) -> None:
    csv_path = BENCHMARK_DIR / "artcat_test_v1.csv"
    bench_mrc = BENCHMARK_DIR / "artcat_test_v1.mrc"
    bench_mrk = BENCHMARK_DIR / "artcat_test_v1.mrk"
    bench_chu = BENCHMARK_DIR / "holdingsupdate-artcat_test_v1.CHU.xlsx"

    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    headers, raw_records = load_spreadsheet_rows(csv_path.name, csv_path.read_bytes())
    assert detect_pattern_name(headers, patterns) == "artcats"
    settings = patterns["artcats"]

    mapped_rows = []
    for rec in raw_records:
        keys = list(rec.keys())
        mapped_rows.append(
            {
                col.name: (
                    rec[col.title]
                    if col.title in rec
                    else rec[col.name]
                    if col.name in rec
                    else rec[keys[col.number]]
                    if col.number < len(keys)
                    else ""
                )
                for col in settings.gui.columns
            }
        )

    bench_user = UserContext(
        user_id="bench",
        display_name="Benchmark",
        initials="PTW",
        email="paul.wakelin@bodleian.ox.ac.uk",
    )
    export_result = save_as_marc_files(
        mapped_rows,
        tmp_path / "artcat_test_v1",
        settings,
        create_chu_file=True,
        user=bench_user,
    )
    gen_mrk = export_result.mrk_path
    gen_mrc = export_result.mrc_path
    gen_chu = export_result.chu_path
    assert gen_chu is not None

    # 1. Structural .mrc comparison
    with open(bench_mrc, "rb") as fh:
        expected_recs = [r for r in MARCReader(fh) if r is not None]
    with open(gen_mrc, "rb") as fh:
        actual_recs = [r for r in MARCReader(fh) if r is not None]

    assert len(actual_recs) == len(expected_recs)
    for idx, (actual, expected) in enumerate(zip(actual_recs, expected_recs, strict=True)):
        assert _record_signature(actual) == _record_signature(expected), (
            f"MRC mismatch at record {idx + 1}"
        )

    # 2. Structural .mrk comparison
    expected_mrk_lines = [
        _normalize_mrk_line(line)
        for line in bench_mrk.read_text(encoding="utf-8").splitlines()
    ]
    actual_mrk_lines = [
        _normalize_mrk_line(line)
        for line in gen_mrk.read_text(encoding="utf-8").splitlines()
    ]
    assert actual_mrk_lines == expected_mrk_lines

    # 3. Structural .CHU.xlsx comparison
    exp_wb = openpyxl.load_workbook(bench_chu)
    act_wb = openpyxl.load_workbook(gen_chu)
    assert act_wb.sheetnames == exp_wb.sheetnames
    assert set(act_wb.defined_names.keys()) == set(exp_wb.defined_names.keys())

    exp_ws = exp_wb.active
    act_ws = act_wb.active
    assert exp_ws is not None and act_ws is not None

    exp_rows = list(exp_ws.iter_rows(values_only=True))
    act_rows = list(act_ws.iter_rows(values_only=True))
    # Normalize A2 Date cell ("Date: DD Mon YYYY")
    if len(exp_rows) > 1:
        exp_rows[1] = ("Date: <DATE>", *exp_rows[1][1:])
    if len(act_rows) > 1:
        act_rows[1] = ("Date: <DATE>", *act_rows[1][1:])
    assert act_rows == exp_rows
