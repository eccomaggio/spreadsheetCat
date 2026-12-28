from pathlib import Path

import pytest

from ssc_app.domain.models import AllPatterns, PatternSettings
from ssc_app.ui.ui_editor_page import (
    EditableColumn,
    build_pattern_settings_from_drafts,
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
