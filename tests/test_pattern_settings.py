from pathlib import Path

import pytest

from ssc_app.domain.models import (
    FLAG_TRAIT_KEYS,
    FLAG_TRAITS,
    AllPatterns,
    Columns,
    FieldValidationRule,
    PatternSettings,
    SessionConfig,
    ValidationSettings,
    is_known_trait,
    load_user_patterns,
    parse_special_function_spec,
)

PATTERN_DATA_DIR = Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"


def test_all_patterns_loads_project_pattern_data() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)

    assert "artcats" in patterns
    assert "strachan" in patterns

    art = patterns["artcats"]
    assert len(art.gui.columns) == 28
    assert isinstance(art.gui.columns["barcode"].traits, tuple)
    assert art.gui.columns[0].name == "sublib"
    assert art.help_file is not None and art.help_file.name == "artcats_help.html"
    assert art.combos == {
        "illustrations": ("None", "Partial", "Full"),
        "sublib": ("ARTBL", "TAYBL"),
    }
    assert art.mandatory_marc_fields["000"] is True
    assert art.mandatory_marc_fields["008"] is True
    assert art.mandatory_marc_fields["020"] is False
    assert art.validation.auto_fill_on_new == {"sublib": "ARTBL"}
    assert "barcode" in art.validation.required_fields
    assert art.validation.special_functions == {"sale_dates": ("send_to_pub_year",)}
    assert all("validate" not in col.traits for col in art.gui.columns)
    assert art.validation.field_rules == {
        "isbn": FieldValidationRule(kind="isbn"),
        "pub_year": FieldValidationRule(kind="year", unsure=True),
        "copyright": FieldValidationRule(kind="year", unsure=True),
        "pagination": FieldValidationRule(kind="int", unsure=True),
        "size": FieldValidationRule(kind="int"),
        "sale_dates": FieldValidationRule(kind="date", multi=True),
        "barcode": FieldValidationRule(kind="barcode"),
    }

    strachan = patterns["strachan"]
    assert len(strachan.gui.columns) == 17
    assert strachan.help_file is None
    assert strachan.combos is None
    assert strachan.mandatory_marc_fields["008"] is True
    assert strachan.mandatory_marc_fields["033"] is False
    assert all("validate" not in col.traits for col in strachan.gui.columns)
    assert strachan.validation.field_rules == {
        "isbn": FieldValidationRule(kind="isbn"),
        "pub_year": FieldValidationRule(kind="year", unsure=True),
        "copyright": FieldValidationRule(kind="year", unsure=True),
        "pagination": FieldValidationRule(kind="int", unsure=True),
        "size": FieldValidationRule(kind="int"),
        "barcode": FieldValidationRule(kind="barcode"),
    }


def test_session_config_from_settings() -> None:
    patterns = AllPatterns.from_directory(PATTERN_DATA_DIR)
    art = patterns["artcats"]

    ctx = SessionConfig.from_settings(art)

    assert ctx.settings is art
    assert ctx.nav_position == art.gui.nav_position
    assert ctx.help_position == art.gui.help_position
    assert ctx.records == []


def test_all_patterns_supports_underscores_in_pattern_name(tmp_path: Path) -> None:
    settings_yaml = """\
pattern:
  name: rare_books
  gui:
    column_count: 2
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: true
    column_info:
      - [1, 1, 0, 0, line, title, Title, [req]]
mandatory_marc_fields:
  "245": true
"""
    (tmp_path / "rare_books_settings.yaml").write_text(settings_yaml, encoding="utf-8")

    patterns = AllPatterns.from_directory(tmp_path)

    assert list(patterns.keys()) == ["rare_books"]
    assert patterns["rare_books"].name == "rare_books"


def test_all_patterns_rejects_mismatched_pattern_name(tmp_path: Path) -> None:
    settings_yaml = """\
pattern:
  name: wrong_name
  gui:
    column_count: 2
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: true
    column_info:
      - [1, 1, 0, 0, line, title, Title, [req]]
"""
    (tmp_path / "expected_name_settings.yaml").write_text(
        settings_yaml, encoding="utf-8"
    )

    with pytest.raises(ValueError, match="Pattern name mismatch"):
        AllPatterns.from_directory(tmp_path)


def test_column_info_marc_field_mapping_and_validation(tmp_path: Path) -> None:
    valid_yaml = """\
pattern:
  name: custom_marc
  gui:
    column_count: 3
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: true
    column_info:
      - [1, 1, 0, 0, line, title, Title, [req], ""]
      - [1, 1, 0, 1, line, publication_year, Publication Year, [], pub_year]
      - [1, 1, 0, 2, line, internal_tag, Internal Tag, [], ignore]
"""
    valid_path = tmp_path / "custom_marc_settings.yaml"
    valid_path.write_text(valid_yaml, encoding="utf-8")
    loaded = PatternSettings.from_yaml(valid_path)
    assert loaded.gui.columns["title"].marc_field == ""
    assert loaded.gui.columns["publication_year"].marc_field == "pub_year"
    assert loaded.gui.columns["internal_tag"].marc_field == "ignore"

    invalid_yaml = """\
pattern:
  name: bad_marc
  gui:
    column_count: 1
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: true
    column_info:
      - [1, 1, 0, 0, line, nonexistent_field, Bad, []]
"""
    bad_path = tmp_path / "bad_marc_settings.yaml"
    bad_path.write_text(invalid_yaml, encoding="utf-8")
    with pytest.raises(ValueError, match="unknown MARC field"):
        PatternSettings.from_yaml(bad_path)

    non_marc_yaml = invalid_yaml.replace("enable_marc: true", "enable_marc: false")
    non_marc_path = tmp_path / "non_marc_settings.yaml"
    non_marc_path.write_text(non_marc_yaml, encoding="utf-8")
    non_marc = PatternSettings.from_yaml(non_marc_path)
    assert non_marc.gui.enable_marc is False


def test_parent_combo_traits_are_parsed() -> None:
    pattern_dir = (
        Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"
    )
    patterns = AllPatterns.from_directory(pattern_dir)
    orders = patterns["orders"]
    assert orders.validation.parent_combos["fund_code"] == "subject_consultant"
    assert orders.validation.parent_combos["location"] == "library"
    assert orders.combos is not None
    assert "BODBL_Bodleian_Library" in orders.combos


def test_load_user_patterns_merges_per_user_patterns_and_session_owner(
    tmp_path: Path,
) -> None:
    base_dir = tmp_path / "base"
    user_dir = tmp_path / "users" / "cat_01"
    base_dir.mkdir(parents=True)
    user_dir.mkdir(parents=True)

    base_yaml = """\
pattern:
  name: shared_pat
  editable: false
  gui:
    column_count: 1
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: false
    column_info:
      - [1, 1, 0, 0, line, title, Title, [diagnostic]]
"""
    user_yaml = """\
pattern:
  name: my_custom
  editable: true
  gui:
    column_count: 1
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: false
    column_info:
      - [1, 1, 0, 0, line, title, Title, [diagnostic]]
"""
    (base_dir / "shared_pat_settings.yaml").write_text(base_yaml, encoding="utf-8")
    (user_dir / "my_custom_settings.yaml").write_text(user_yaml, encoding="utf-8")

    base_patterns = AllPatterns.from_directory(base_dir)
    merged = load_user_patterns(base_patterns, user_dir)
    assert "shared_pat" in merged
    assert "my_custom" in merged
    assert "my_custom" not in base_patterns

    cfg = SessionConfig.from_settings(merged["my_custom"], owner_id="cat_01")
    assert cfg.owner_id == "cat_01"


def test_for_unknown_columns_computes_grid_layout() -> None:
    headers = [f"Field {i + 1}" for i in range(8)]
    settings = PatternSettings.for_unknown_columns(headers)

    assert settings.name == "unknown"
    assert settings.gui.column_count == 2  # rows (4) == 2 * cols (2)
    assert len(settings.gui.columns) == 8
    assert all(col.widget_type == "text" for col in settings.gui.columns)
    assert settings.gui.columns[0].start_row == 0
    assert settings.gui.columns[0].start_col == 0
    assert settings.gui.columns[0].title == "Field 1"
    assert settings.gui.columns[7].start_row == 3
    assert settings.gui.columns[7].start_col == 1
    assert settings.gui.columns[7].title == "Field 8"

    # Larger column count (28 -> 4 grid cols x 7 grid rows)
    headers_28 = [f"Col {i + 1}" for i in range(28)]
    settings_28 = PatternSettings.for_unknown_columns(headers_28)
    assert settings_28.gui.column_count == 4
    assert settings_28.gui.columns[27].start_row == 6
    assert settings_28.gui.columns[27].start_col == 3


def test_centralized_trait_metadata_and_ignore_trait() -> None:
    assert "submit" not in FLAG_TRAIT_KEYS
    assert not is_known_trait("submit")
    assert "override" not in FLAG_TRAIT_KEYS
    assert not is_known_trait("override")
    assert "ignore" in FLAG_TRAIT_KEYS
    assert is_known_trait("ignore")
    ignore_spec = next(spec for spec in FLAG_TRAITS if spec.key == "ignore")
    assert ignore_spec.implemented is True

    assert is_known_trait("req")
    assert is_known_trait("isbn")
    assert is_known_trait("multi")
    assert is_known_trait("diagnostic")
    assert is_known_trait("diagnostic_donor")
    assert is_known_trait("fill_ARTBL")
    assert is_known_trait("parent_library")
    assert is_known_trait("fn_send_year:custom_year")
    assert is_known_trait("hint_item_policy")
    assert is_known_trait("hint_split_notes")
    assert is_known_trait("hint_correction")
    assert is_known_trait("snippet_donor_note")
    assert not is_known_trait("unknown_trait")

    cols = Columns([[1, 1, 0, 0, "line", "barcode", "Barcode", ["ignore", "req"]]])
    validation = ValidationSettings.from_columns(cols)
    assert validation.ignore_fields == frozenset({"barcode"})
    assert validation.required_fields == frozenset({"barcode"})


def test_parse_special_function_spec_supports_optional_arg() -> None:
    assert parse_special_function_spec("send_to_pub_year") == ("send_to_pub_year", None)
    assert parse_special_function_spec("send_year:custom_year") == (
        "send_year",
        "custom_year",
    )

    with pytest.raises(ValueError, match="cannot be empty"):
        parse_special_function_spec("   ")
    with pytest.raises(ValueError, match="Invalid special function specification"):
        parse_special_function_spec("send_year:")
    with pytest.raises(ValueError, match="Invalid special function specification"):
        parse_special_function_spec(":pub_year")

