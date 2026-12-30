from pathlib import Path

import pytest

from ssc_app.domain.models import AllPatterns, PatternSettings
from ssc_app.ui.ui_editor_page import (
    EditableColumn,
    build_pattern_settings_from_drafts,
    delete_editable_patterns,
    has_grid_overlap,
    pack_columns_into_grid,
    resolve_grid_resize_overlaps,
    validate_new_pattern_name,
)


def test_validate_new_pattern_name_prevents_overwrites(tmp_path: Path) -> None:
    (tmp_path / "existing_file_settings.yaml").write_text("pattern: {}", encoding="utf-8")

    assert validate_new_pattern_name("", ["artcats"], tmp_path) is not None
    assert validate_new_pattern_name("unknown", ["artcats"], tmp_path) is not None
    assert validate_new_pattern_name("Bad-Name", ["artcats"], tmp_path) is not None
    assert validate_new_pattern_name("artcats", ["artcats"], tmp_path) is not None
    assert (
        validate_new_pattern_name(
            "artcats", ["artcats"], tmp_path, allow_overwrite_name="artcats"
        )
        is None
    )
    assert validate_new_pattern_name("existing_file", ["artcats"], tmp_path) is not None
    assert validate_new_pattern_name("my_new_pattern", ["artcats"], tmp_path) is None


def test_pack_columns_into_grid_respects_column_count_and_spans() -> None:
    items = [
        EditableColumn(0, "c1", "Col 1", "line", 0, 0, 1, 2),
        EditableColumn(1, "c2", "Col 2", "text", 0, 2, 2, 2),
        EditableColumn(2, "c3", "Col 3", "line", 0, 4, 1, 2),
    ]
    pack_columns_into_grid(items, column_count=3)

    assert all(item.col_span <= 3 for item in items)
    assert all(item.start_col + item.col_span <= 3 for item in items)
    assert items[0].start_row == 0 and items[0].start_col == 0
    assert items[1].start_row == 1 and items[1].start_col == 0


def test_build_and_save_pattern_settings_round_trips(tmp_path: Path) -> None:
    items = [
        EditableColumn(0, "title", "Book Title", "text", 0, 0, 2, 3),
        EditableColumn(1, "year", "Pub Year", "line", 0, 3, 1, 1),
    ]
    settings = build_pattern_settings_from_drafts("books_v1", 4, items)
    assert settings.name == "books_v1"
    assert settings.gui.column_count == 4
    assert settings.gui.enable_marc is False

    out_path = tmp_path / "books_v1_settings.yaml"
    settings.save_yaml(out_path)

    patterns = AllPatterns.from_directory(tmp_path)
    assert "books_v1" in patterns
    reloaded = patterns["books_v1"]
    assert reloaded.gui.column_count == 4
    assert reloaded.gui.enable_marc is False
    assert reloaded.gui.columns["title"].title == "Book Title"
    assert reloaded.gui.columns["title"].row_span == 2
    assert reloaded.gui.columns["title"].col_span == 3
    assert reloaded.gui.columns["year"].start_col == 3

    with pytest.raises(ValueError, match="between 1 and 12"):
        build_pattern_settings_from_drafts("too_wide", 13, items)


def test_holding_area_and_overlap_prevention() -> None:
    items = [
        EditableColumn(0, "c1", "Col 1", "line", 0, 0, 1, 2),
        EditableColumn(1, "c2", "Col 2", "line", 0, 2, 1, 2),
    ]
    assert not has_grid_overlap(items, 0, 0, 0, 1, 2)
    assert has_grid_overlap(items, 0, 0, 1, 1, 2)

    moved = resolve_grid_resize_overlaps(items, column_count=2)
    assert moved == ["Col 2"]
    assert items[0].in_holding is False
    assert items[1].in_holding is True

    with pytest.raises(ValueError, match="holding area"):
        build_pattern_settings_from_drafts("with_holding", 2, items)

    pack_columns_into_grid(items, column_count=2)
    assert items[1].in_holding is False
    built = build_pattern_settings_from_drafts("after_pack", 2, items)
    assert len(built.gui.columns) == 2


def test_delete_editable_patterns_respects_editable_flag(tmp_path: Path) -> None:
    locked_yaml = """\
pattern:
  name: locked_pat
  editable: false
  gui:
    column_count: 2
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: false
    column_info:
      - [1, 1, 0, 0, line, title, Title, []]
"""
    editable_yaml = """\
pattern:
  name: custom_pat
  editable: true
  gui:
    column_count: 2
    nav_position: bottom
    help_position: right
    show_table_view: false
    enable_marc: false
    column_info:
      - [1, 1, 0, 0, line, title, Title, []]
"""
    locked_path = tmp_path / "locked_pat_settings.yaml"
    editable_path = tmp_path / "custom_pat_settings.yaml"
    locked_path.write_text(locked_yaml, encoding="utf-8")
    editable_path.write_text(editable_yaml, encoding="utf-8")

    patterns = AllPatterns.from_directory(tmp_path)
    assert patterns["locked_pat"].editable is False
    assert patterns["custom_pat"].editable is True

    deleted = delete_editable_patterns(["locked_pat", "custom_pat"], patterns, tmp_path)
    assert deleted == ["custom_pat"]
    assert "locked_pat" in patterns
    assert "custom_pat" not in patterns
    assert locked_path.exists()
    assert not editable_path.exists()


def test_build_pattern_settings_preserves_traits_and_marc_mapping(
    tmp_path: Path,
) -> None:
    items = [
        EditableColumn(
            0,
            "book_title",
            "Book Title",
            "text",
            0,
            0,
            1,
            2,
            traits=("req", "diagnostic"),
            marc_field="title",
        ),
        EditableColumn(
            1,
            "internal_notes",
            "Internal Notes",
            "line",
            1,
            0,
            1,
            2,
            traits=("clear",),
            marc_field="ignore",
        ),
    ]
    built = build_pattern_settings_from_drafts(
        "marc_custom", 2, items, enable_marc=True
    )
    assert built.gui.enable_marc is True
    assert built.gui.columns["book_title"].traits == ("req", "diagnostic")
    assert built.gui.columns["book_title"].marc_field == "title"
    assert built.gui.columns["internal_notes"].marc_field == "ignore"
    assert "book_title" in built.validation.required_fields
    assert "book_title" in built.validation.diagnostic_columns

    out_path = tmp_path / "marc_custom_settings.yaml"
    built.save_yaml(out_path)
    reloaded = PatternSettings.from_yaml(out_path)
    assert reloaded.gui.enable_marc is True
    assert reloaded.gui.columns["book_title"].traits == ("req", "diagnostic")
    assert reloaded.gui.columns["book_title"].marc_field == "title"

    bad_items = [
        EditableColumn(0, "unknown_col", "Unknown Col", "line", 0, 0, 1, 1)
    ]
    with pytest.raises(ValueError, match="unknown MARC field"):
        build_pattern_settings_from_drafts(
            "bad_marc_custom", 1, bad_items, enable_marc=True
        )


def test_build_pattern_settings_excludes_in_delete_fields() -> None:
    items = [
        EditableColumn(0, "keep_col", "Keep", "line", 0, 0, 1, 1),
        EditableColumn(1, "drop_col", "Drop", "line", 0, 1, 1, 1, in_delete=True),
    ]
    built = build_pattern_settings_from_drafts("filtered_pat", 2, items)
    assert [col.name for col in built.gui.columns] == ["keep_col"]

    with pytest.raises(ValueError, match="At least one column"):
        build_pattern_settings_from_drafts(
            "empty_pat",
            2,
            [EditableColumn(0, "drop_col", "Drop", "line", 0, 0, 1, 1, in_delete=True)],
        )
