from pathlib import Path

import openpyxl
from pymarc import MARCReader

from ssc_app.application.marc_21 import (
    _resolve_marc_row,
    format_mrk_as_html,
    save_as_marc_files,
)
from ssc_app.application.marc21 import MARC21_EXPORTER, build_245, norm_isbn, parse_row
from ssc_app.domain.models import AllPatterns, PatternSettings, UserContext

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"


def test_save_as_marc_files_artcats_creates_mrk_mrc_and_chu(tmp_path: Path) -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    artcats = patterns["artcats"]

    rows = [
        {
            "sublib": "ARTBL",
            "langs": "English",
            "isbn": "9780198500001",
            "title": "The Bodleian art catalogue",
            "subtitle": "paintings and drawings",
            "country_name": "England",
            "place": "Oxford, England",
            "publisher": "Oxford University Press",
            "pub_year": "1984",
            "pagination": "250",
            "size": "24",
            "illustrations": "Full",
            "hol_notes": "@@FIXED@@ Copy 1",
            "donation": "@@Jane Doe@@Apr 2026",
            "barcode": "300123456",
        }
    ]

    test_user = UserContext(
        user_id="local_cataloger",
        display_name="Local Cataloger",
        initials="PW",
        email="paul.wakelin@bodleian.ox.ac.uk",
    )
    output_base = tmp_path / "output" / "art_sample"
    result = save_as_marc_files(
        rows,
        output_base,
        artcats,
        create_chu_file=True,
        user=test_user,
    )
    mrk_path = result.mrk_path
    mrc_path = result.mrc_path
    chu_path = result.chu_path

    assert mrk_path == tmp_path / "output" / "art_sample.mrk"
    assert mrc_path == tmp_path / "output" / "art_sample.mrc"
    assert chu_path == tmp_path / "output" / "holdingsupdate-art_sample.CHU.xlsx"
    assert result.log_path == tmp_path / "output" / "art_sample.log"
    assert mrk_path.is_file()
    assert mrc_path.is_file()
    assert chu_path.is_file()
    assert result.log_path.is_file()
    assert any("033" in w for w in result.warnings)
    assert "033" in result.log_path.read_text(encoding="utf-8")

    mrk_text = mrk_path.read_text(encoding="utf-8")
    assert "=245" in mrk_text
    assert "Bodleian art catalogue" in mrk_text

    with open(mrc_path, "rb") as fh:
        marc_records = list(MARCReader(fh))
    assert len(marc_records) == 1
    rec = marc_records[0]
    assert rec is not None
    assert rec["245"] is not None
    assert rec["876"] is not None

    wb = openpyxl.load_workbook(chu_path)
    ws = wb.active
    assert ws is not None
    assert ws.title == "Recorded data"
    assert ws["A1"].value == "Alma holdings information update form"
    assert ws["D2"].value == "PW"
    assert ws["F2"].value == "paul.wakelin@bodleian.ox.ac.uk"
    assert "WhenEmail" in wb.defined_names
    assert "ContactEmail" in wb.defined_names
    chu_rows = list(ws.iter_rows(min_row=3, max_col=6, values_only=True))
    assert chu_rows == [
        ("Barcode", "Library", "Location", "Item Policy", "Process", "Shelfmark"),
        ("300123456", None, None, "LUO-DIG-Y", "Relocating to CSF", None),
    ]


def test_save_as_marc_files_strachan_creates_mrk_mrc_and_chu(tmp_path: Path) -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    strachan = patterns["strachan"]

    rows = [
        {
            "langs": "French",
            "title": "Les livres d'artiste",
            "artist": "Matisse, Henri",
            "authors": "Strachan, W. J.",
            "country_name": "France",
            "place": "Paris",
            "publisher": "Gallimard",
            "pub_year": "1955",
            "pagination": "120",
            "size": "30",
            "illustrations": "Full",
            "barcode": "600987654",
            "call_number": "STR 123",
        }
    ]

    output_base = tmp_path / "output" / "strachan_sample"
    result = save_as_marc_files(
        rows,
        output_base,
        strachan,
        create_chu_file=True,
    )
    mrk_path = result.mrk_path
    mrc_path = result.mrc_path
    chu_path = result.chu_path

    assert mrk_path.is_file()
    assert mrc_path.is_file()
    assert chu_path is not None and chu_path.is_file()

    with open(mrc_path, "rb") as fh:
        marc_records = list(MARCReader(fh))
    assert len(marc_records) == 1
    rec = marc_records[0]
    assert rec is not None
    assert rec["100"] is not None
    assert "Matisse" in rec["100"].value()
    assert rec["852"] is not None
    assert "STR 123" in rec["852"].value()


def test_resolve_marc_row_honors_aliases_and_ignore(tmp_path: Path) -> None:
    yaml_text = """\
pattern:
  name: aliased
  gui:
    column_count: 3
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: true
    column_info:
      - [1, 1, 0, 0, line, title, Title, [req], ""]
      - [1, 1, 0, 1, line, publication_year, Year, [], pub_year]
      - [1, 1, 0, 2, line, notes, Internal, [], ignore]
"""
    path = tmp_path / "aliased_settings.yaml"
    path.write_text(yaml_text, encoding="utf-8")
    settings = PatternSettings.from_yaml(path)

    resolved = _resolve_marc_row(
        {
            "title": "Sample Title",
            "publication_year": "1999",
            "notes": "Should be ignored",
        },
        settings,
    )
    assert resolved == {"title": "Sample Title", "pub_year": "1999"}


def test_format_mrk_as_html_renders_records_and_escapes_content() -> None:
    sample_mrk = (
        "=LDR  00665nam a22002173i 4500\n"
        "=005  20261228120000.0\n"
        "=245  00$aA <Sample> & Title$bSubtitle\n\n"
        "=LDR  00500nam a22001803i 4500\n"
        "=245  14$aThe Second Book\n"
    )
    rendered = format_mrk_as_html(sample_mrk)

    assert 'id="mrk-rec-0"' in rendered
    assert 'id="mrk-rec-1"' in rendered
    assert "Record 1 of 2" in rendered
    assert "Record 2 of 2" in rendered
    assert '<span class="mrk-tag">=245</span>' in rendered
    assert '<span class="mrk-ind">00</span>' in rendered
    assert '<span class="mrk-sf">$a</span>' in rendered
    assert '<span class="mrk-sf">$b</span>' in rendered
    assert "A &lt;Sample&gt; &amp; Title" in rendered


def test_marc21_exporter_port_and_edge_case_fixes(tmp_path: Path) -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    artcats = patterns["artcats"]

    warnings: list[str] = []
    isbn = norm_isbn("12345", 0, warnings=warnings)
    assert isbn == "12345"
    assert any("non-standard isbn" in w for w in warnings)

    from datetime import datetime, timezone

    rec = parse_row(
        {
            "title": "Main*//*Alt*//*Extra",
            "langs": "",
            "barcode": "300000001",
        },
        0,
        datetime.now(timezone.utc),
        artcats,
        warnings=warnings,
    )
    res_245 = build_245(rec)
    assert isinstance(res_245.is_ok, list)
    assert len(res_245.is_ok) == 2

    export_result = MARC21_EXPORTER.export(
        [
            {
                "sublib": "ARTBL",
                "langs": "English",
                "title": "Exporter Port Test",
                "country_name": "England",
                "place": "Oxford",
                "publisher": "OUP",
                "pub_year": "2026",
                "pagination": "10",
                "size": "20",
                "illustrations": "None",
                "barcode": "300999888",
            }
        ],
        tmp_path / "port_out",
        artcats,
    )
    assert "mrk" in export_result.primary_files
    assert "mrc" in export_result.primary_files
    assert "chu" in export_result.primary_files
    assert export_result.log_path is not None
    assert export_result.primary_files["mrk"].is_file()
    html_preview = MARC21_EXPORTER.render_preview_html(
        export_result.primary_files["mrk"].read_text(encoding="utf-8")
    )
    assert "Exporter Port Test" in html_preview
