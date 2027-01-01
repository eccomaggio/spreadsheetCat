from datetime import date

from ssc_app.ui.field_traits import (
    HINT_SPECS,
    SNIPPET_SPECS,
    append_snippet,
    format_donor_note,
    has_prefix_marker,
    insert_at_cursor,
    toggle_prefix_marker,
)


def test_hint_and_snippet_registries_have_expected_keys() -> None:
    assert "hint_item_policy" in HINT_SPECS
    assert "hint_split_notes" in HINT_SPECS
    assert "hint_correction" in HINT_SPECS
    assert "snippet_donor_note" in SNIPPET_SPECS


def test_toggle_prefix_marker_adds_and_removes_case_insensitively() -> None:
    added, active = toggle_prefix_marker("Missing pages 4-5")
    assert added == "@@FIXED@@ Missing pages 4-5"
    assert active is True
    assert has_prefix_marker(added) is True

    removed, active_after = toggle_prefix_marker("@@fixed@@ Missing pages 4-5")
    assert removed == "Missing pages 4-5"
    assert active_after is False
    assert has_prefix_marker(removed) is False

    removed_no_space, active_no_space = toggle_prefix_marker("@@FIXED@@")
    assert removed_no_space == ""
    assert active_no_space is False


def test_insert_at_cursor_positions() -> None:
    updated, pos = insert_at_cursor("Hello world", "*//*", 5, 5)
    assert updated == "Hello*//* world"
    assert pos == 9

    replaced, pos2 = insert_at_cursor("Title", "*//*%%CORRECTION%%", 5, None)
    assert replaced == "Title*//*%%CORRECTION%%"
    assert pos2 == len("Title*//*%%CORRECTION%%")

    appended, pos3 = insert_at_cursor("Note", "*//*", None, None)
    assert appended == "Note*//*"
    assert pos3 == 8


def test_format_donor_note_and_append_snippet() -> None:
    assert (
        format_donor_note("ARTBL", "Taylorian", "2026-12-15")
        == "ARTBL Taylorian donation Dec 2026"
    )
    assert (
        format_donor_note("", "Smith", date(2027, 1, 5))
        == "Smith donation Jan 2027"
    )
    assert (
        format_donor_note("TAYBL", "   ", "2027-04-01")
        == "TAYBL anonymous donation Apr 2027"
    )
    assert append_snippet("Existing note; ", "ARTBL Smith donation Jan 2027") == (
        "Existing note; ARTBL Smith donation Jan 2027"
    )
