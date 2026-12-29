from pathlib import Path

from ssc_app.application.batch_edit import (
    BATCH_TRANSFORMS,
    BatchOperationStep,
    BatchTransformContext,
    apply_batch_steps,
    apply_batch_transforms,
    detect_matching_pattern,
    validate_batch_records,
)
from ssc_app.domain.models import AllPatterns


def test_batch_transforms_individual_operations() -> None:
    rows = [
        {
            "size": "25 cm   ",
            "size_doc": "document 10cm ",
            "title": "[1995] ",
            "pages": "120 pages, pp. 4-5, p. 9, paper ",
            "date_approx": "approx. 1920 ",
            "date_already_q": "approximately 1920? ",
            "date_plain": "1920 ",
            "spaces": "  a  b\tc\nd  ",
            "copy": "© 1995, (c) 1996, c. 1997, c1998, cat ",
            "del": "foo-bar-foo ",
            "rep": "Hello WORLD world ",
        }
    ]

    apply_batch_transforms(rows, ["size", "size_doc"], ["remove_cm"])
    assert rows[0]["size"] == "25"
    assert rows[0]["size_doc"] == "document 10"

    apply_batch_transforms(rows, ["title"], ["remove_square_brackets"])
    assert rows[0]["title"] == "1995"

    apply_batch_transforms(rows, ["pages"], ["remove_pages"])
    assert rows[0]["pages"] == "120 , 4-5, 9, paper"

    apply_batch_transforms(
        rows, ["date_approx", "date_already_q", "date_plain"], ["change_approximately"]
    )
    assert rows[0]["date_approx"] == "1920?"
    assert rows[0]["date_already_q"] == "1920?"
    assert rows[0]["date_plain"] == "1920"

    apply_batch_transforms(rows, ["spaces"], ["remove_all_spaces"])
    assert rows[0]["spaces"] == "abcd"

    apply_batch_transforms(rows, ["copy"], ["remove_copyright"])
    assert rows[0]["copy"] == "1995, 1996, 1997, 1998, cat"

    apply_batch_transforms(
        rows, ["del"], ["delete"], BatchTransformContext(delete_text="-bar")
    )
    assert rows[0]["del"] == "foo-foo"

    apply_batch_transforms(
        rows,
        ["rep"],
        ["replace"],
        BatchTransformContext(search_text="world", replace_text="Earth"),
    )
    assert rows[0]["rep"] == "Hello Earth Earth"


def test_batch_transforms_preserve_order() -> None:
    rows = [{"date": "[approx. 1920] "}]
    apply_batch_transforms(
        rows, ["date"], ["remove_square_brackets", "change_approximately"]
    )
    assert rows[0]["date"] == "1920?"

    rows_other = [{"val": "a b c "}]
    changed = apply_batch_transforms(
        rows_other,
        ["val"],
        ["replace", "remove_all_spaces"],
        BatchTransformContext(search_text="b", replace_text="x y"),
    )
    assert changed == 1
    assert rows_other[0]["val"] == "axyc"


def test_fill_operations_and_per_step_contexts() -> None:
    rows = [
        {"a": "old ", "b": "1995 ", "c": "1995 "},
        {"a": "something", "b": "", "c": "2000"},
    ]
    apply_batch_steps(
        rows,
        ["a"],
        [
            BatchOperationStep("clear_field"),
            BatchOperationStep("fill_append", BatchTransformContext(fill_text="NEW  ")),
        ],
    )
    assert rows[0]["a"] == "NEW"
    assert rows[1]["a"] == "NEW"

    apply_batch_steps(
        rows,
        ["b"],
        [
            BatchOperationStep("fill_append", BatchTransformContext(fill_text="? ")),
            BatchOperationStep("fill_prepend", BatchTransformContext(fill_text="c. ")),
        ],
    )
    assert rows[0]["b"] == "c. 1995 ?"
    assert rows[1]["b"] == "c. ?"

    apply_batch_steps(
        rows,
        ["c"],
        [
            BatchOperationStep("fill_prepend", BatchTransformContext(fill_text="[")),
            BatchOperationStep("fill_append", BatchTransformContext(fill_text="] ")),
        ],
    )
    assert rows[0]["c"] == "[1995]"
    assert rows[1]["c"] == "[2000]"


def test_chip_labels_have_no_underscores() -> None:
    for spec in BATCH_TRANSFORMS.values():
        assert "_" not in spec.label


def test_add_and_remove_column_operations() -> None:
    headers = ["Title", "Date"]
    rows = [{"Title": "Book A", "Date": "1995"}, {"Title": "Book B", "Date": "2000"}]

    apply_batch_steps(
        rows,
        ["Date"],
        [
            BatchOperationStep(
                "add_column",
                BatchTransformContext(
                    column_position="before", new_column_name="Author"
                ),
            )
        ],
        headers=headers,
    )
    assert headers == ["Title", "Author", "Date"]
    assert list(rows[0].keys()) == ["Title", "Author", "Date"]
    assert rows[0]["Author"] == ""

    apply_batch_steps(
        rows,
        ["Author"],
        [
            BatchOperationStep(
                "add_column",
                BatchTransformContext(
                    column_position="after", new_column_name="Notes"
                ),
            )
        ],
        headers=headers,
    )
    assert headers == ["Title", "Author", "Notes", "Date"]

    apply_batch_steps(
        rows,
        ["Notes"],
        [BatchOperationStep("remove_column")],
        headers=headers,
    )
    assert headers == ["Title", "Author", "Date"]
    assert "Notes" not in rows[0]


def test_add_column_shifts_focus_to_new_column() -> None:
    headers = ["Title", "Date"]
    rows = [{"Title": "Book A", "Date": "1995"}, {"Title": "Book B", "Date": "2000"}]

    apply_batch_steps(
        rows,
        ["Date"],
        [
            BatchOperationStep(
                "add_column",
                BatchTransformContext(
                    column_position="after", new_column_name="Language"
                ),
            ),
            BatchOperationStep(
                "fill_append",
                BatchTransformContext(fill_text="eng"),
            ),
        ],
        headers=headers,
    )
    assert headers == ["Title", "Date", "Language"]
    assert rows[0]["Date"] == "1995"
    assert rows[0]["Language"] == "eng"
    assert rows[1]["Language"] == "eng"


def test_move_column_before_and_after() -> None:
    headers = ["Title", "Date", "Language"]
    rows = [{"Title": "Book A", "Date": "1995", "Language": "eng"}]

    apply_batch_steps(
        rows,
        ["Language"],
        [
            BatchOperationStep(
                "move_column",
                BatchTransformContext(
                    column_position="before", target_column_name="Title"
                ),
            )
        ],
        headers=headers,
    )
    assert headers == ["Language", "Title", "Date"]
    assert list(rows[0].keys()) == ["Language", "Title", "Date"]

    apply_batch_steps(
        rows,
        ["Title"],
        [
            BatchOperationStep(
                "move_column",
                BatchTransformContext(
                    column_position="after", target_column_name="Date"
                ),
            )
        ],
        headers=headers,
    )
    assert headers == ["Language", "Date", "Title"]
    assert list(rows[0].keys()) == ["Language", "Date", "Title"]


def test_detect_matching_pattern_and_validate_records() -> None:
    pattern_dir = (
        Path(__file__).resolve().parent.parent / "ssc_app" / "pattern_data"
    )
    all_patterns = AllPatterns.from_directory(pattern_dir)
    assert all_patterns

    first_name = next(iter(all_patterns.keys()))
    settings = all_patterns[first_name]
    headers = [col.title for col in settings.gui.columns]

    matched = detect_matching_pattern(headers, all_patterns)
    assert matched is not None
    assert matched[0] == first_name

    assert detect_matching_pattern(["Unrelated Col 1", "Unrelated Col 2"], all_patterns) is None

    blank_row = {h: "" for h in headers}
    invalid = validate_batch_records(headers, [blank_row], settings)
    if settings.validation.required_fields:
        assert invalid
