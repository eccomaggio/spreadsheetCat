from dataclasses import replace
from pathlib import Path

from ssc_app.domain.models import AllPatterns, PatternSettings
from ssc_app.ui.editor_page import (
    _load_help_html,
    _resolve_help_file,
    _resolve_help_side,
)

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"


def test_resolve_help_side() -> None:
    assert _resolve_help_side("left") == "left"
    assert _resolve_help_side("right") == "right"
    assert _resolve_help_side("bottom") == "right"


def test_load_help_html_for_artcats() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    artcats = patterns["artcats"]

    resolved = _resolve_help_file(artcats)
    assert resolved is not None
    assert resolved.name == "artcats_help.html"

    html = _load_help_html(artcats)
    assert html is not None
    assert "Spreadsheet cataloguing" in html


def test_load_help_html_for_unknown_falls_back_to_unknown_help() -> None:
    unknown = PatternSettings.for_unknown_columns(["Title", "Author"])

    resolved = _resolve_help_file(unknown)
    assert resolved is not None
    assert resolved.name == "unknown_help.html"

    html = _load_help_html(unknown)
    assert html is not None
    assert "<html" in html


def test_load_help_html_defaults_to_unknown_help_when_missing(tmp_path: Path) -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    strachan = patterns["strachan"]
    resolved_strachan = _resolve_help_file(strachan)
    assert resolved_strachan is not None
    assert resolved_strachan.name == "unknown_help.html"
    assert _load_help_html(strachan) is not None

    missing_file = replace(
        PatternSettings.for_unknown_columns(["Col1"]),
        name="custom_missing",
        help_file=tmp_path / "does_not_exist.html",
    )
    resolved_missing = _resolve_help_file(missing_file)
    assert resolved_missing is not None
    assert resolved_missing.name == "unknown_help.html"
    assert _load_help_html(missing_file) is not None
