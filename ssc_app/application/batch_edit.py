from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from ssc_app.domain.models import AllPatterns, PatternSettings
from ssc_app.domain.validation import validate_record, validate_unique_fields
from ssc_app.io.spreadsheet_loader import detect_pattern_name

_RE_CM = re.compile(r"(?i)(?:(?<=\d)|(?<!\w))cm(?!\w)")
_RE_PAGES = re.compile(r"(?i)(?:(?<=\d)|(?<!\w))(?:pages|pp\.?|p\.?)(?!\w)")
_RE_APPROX = re.compile(r"(?i)(?<!\w)(?:approximately|approx\.?)(?!\w)")
_RE_COPYRIGHT = re.compile(r"(?i)(?:©|\(\s*c\s*\)|(?<!\w)c\.?(?=\d|(?!\w)))")
_RE_MULTI_SPACE = re.compile(r" {2,}")


@dataclass(frozen=True)
class BatchTransformContext:
    delete_text: str = ""
    search_text: str = ""
    replace_text: str = ""
    fill_text: str = ""
    column_position: Literal["before", "after"] = "after"
    new_column_name: str = ""
    target_column_name: str = ""


@dataclass
class BatchOperationStep:
    key: str
    context: BatchTransformContext = BatchTransformContext()


@dataclass(frozen=True)
class BatchTransformSpec:
    key: str
    label: str
    description: str
    apply: Callable[[str, BatchTransformContext], str]
    requires_delete_text: bool = False
    requires_replace_text: bool = False
    requires_fill_text: bool = False
    requires_add_column: bool = False
    requires_move_column: bool = False
    is_column_op: bool = False


def _tidy_removed_tokens(value: str) -> str:
    return _RE_MULTI_SPACE.sub(" ", value).strip()


def _op_remove_cm(value: str, _ctx: BatchTransformContext) -> str:
    return _tidy_removed_tokens(_RE_CM.sub("", value)).rstrip()


def _op_remove_square_brackets(value: str, _ctx: BatchTransformContext) -> str:
    return value.replace("[", "").replace("]", "").rstrip()


def _op_remove_pages(value: str, _ctx: BatchTransformContext) -> str:
    return _tidy_removed_tokens(_RE_PAGES.sub("", value)).rstrip()


def _op_change_approximately(value: str, _ctx: BatchTransformContext) -> str:
    if not _RE_APPROX.search(value):
        return value.rstrip()
    cleaned = _tidy_removed_tokens(_RE_APPROX.sub("", value)).rstrip()
    if cleaned and not cleaned.endswith("?"):
        cleaned = f"{cleaned}?"
    return cleaned.rstrip()


def _op_remove_all_spaces(value: str, _ctx: BatchTransformContext) -> str:
    return re.sub(r"\s+", "", value).rstrip()


def _op_remove_copyright(value: str, _ctx: BatchTransformContext) -> str:
    return _tidy_removed_tokens(_RE_COPYRIGHT.sub("", value)).rstrip()


def _op_delete(value: str, ctx: BatchTransformContext) -> str:
    if not ctx.delete_text:
        return value.rstrip()
    return value.replace(ctx.delete_text, "").rstrip()


def _op_replace(value: str, ctx: BatchTransformContext) -> str:
    if not ctx.search_text:
        return value.rstrip()
    replaced = re.sub(
        re.escape(ctx.search_text),
        lambda _m: ctx.replace_text,
        value,
        flags=re.IGNORECASE,
    )
    return replaced.rstrip()


def _op_clear_field(_value: str, _ctx: BatchTransformContext) -> str:
    return ""


def _op_fill_append(value: str, ctx: BatchTransformContext) -> str:
    return f"{value}{ctx.fill_text}".rstrip()


def _op_fill_prepend(value: str, ctx: BatchTransformContext) -> str:
    return f"{ctx.fill_text}{value}".rstrip()


def _op_identity(value: str, _ctx: BatchTransformContext) -> str:
    return value


BATCH_TRANSFORMS: dict[str, BatchTransformSpec] = {
    "remove_cm": BatchTransformSpec(
        key="remove_cm",
        label='remove "cm"',
        description='Remove "cm"',
        apply=_op_remove_cm,
    ),
    "remove_square_brackets": BatchTransformSpec(
        key="remove_square_brackets",
        label="remove square brackets",
        description='Remove "[" and "]"',
        apply=_op_remove_square_brackets,
    ),
    "remove_pages": BatchTransformSpec(
        key="remove_pages",
        label='remove "pages"',
        description='Remove "pages", "pp.", "pp", "p.", "p"',
        apply=_op_remove_pages,
    ),
    "change_approximately": BatchTransformSpec(
        key="change_approximately",
        label="change approximately",
        description='Remove "approximately", "approx", "approx." and append "?"',
        apply=_op_change_approximately,
    ),
    "remove_all_spaces": BatchTransformSpec(
        key="remove_all_spaces",
        label="remove all spaces",
        description="Remove all whitespace characters",
        apply=_op_remove_all_spaces,
    ),
    "remove_copyright": BatchTransformSpec(
        key="remove_copyright",
        label="remove ©",
        description='Remove "c", "c.", "(c)", "©"',
        apply=_op_remove_copyright,
    ),
    "delete": BatchTransformSpec(
        key="delete",
        label="delete",
        description="Delete specified text",
        apply=_op_delete,
        requires_delete_text=True,
    ),
    "replace": BatchTransformSpec(
        key="replace",
        label="replace",
        description="Case-insensitive search and replace",
        apply=_op_replace,
        requires_replace_text=True,
    ),
    "clear_field": BatchTransformSpec(
        key="clear_field",
        label="clear field",
        description="Clear all text in the selected column",
        apply=_op_clear_field,
    ),
    "fill_append": BatchTransformSpec(
        key="fill_append",
        label="fill (add to end)",
        description="Append specified text to end of cell",
        apply=_op_fill_append,
        requires_fill_text=True,
    ),
    "fill_prepend": BatchTransformSpec(
        key="fill_prepend",
        label="fill (add to start)",
        description="Prepend specified text to start of cell",
        apply=_op_fill_prepend,
        requires_fill_text=True,
    ),
    "add_column": BatchTransformSpec(
        key="add_column",
        label="add column & edit",
        description="Add a new column before or after the selected column and target it",
        apply=_op_identity,
        requires_add_column=True,
        is_column_op=True,
    ),
    "remove_column": BatchTransformSpec(
        key="remove_column",
        label="remove column",
        description="Remove the selected column",
        apply=_op_identity,
        is_column_op=True,
    ),
    "move_column": BatchTransformSpec(
        key="move_column",
        label="move column",
        description="Move the selected column before or after another column",
        apply=_op_identity,
        requires_move_column=True,
        is_column_op=True,
    ),
}


def apply_batch_steps(
    records: list[dict[str, str]],
    target_columns: Sequence[str],
    steps: Sequence[BatchOperationStep],
    headers: list[str] | None = None,
) -> int:
    """Apply ordered BatchOperationStep items to target columns across all records.

    Returns the number of cells (or column-structure operations) changed.
    """
    valid_steps = [
        (BATCH_TRANSFORMS[s.key], s.context)
        for s in steps
        if s.key in BATCH_TRANSFORMS
    ]
    if not valid_steps or not target_columns:
        return 0

    active_targets = list(target_columns)
    changed_count = 0

    for spec, ctx in valid_steps:
        if spec.key == "add_column":
            if headers is None or not active_targets:
                continue
            anchor = active_targets[0]
            new_name = ctx.new_column_name.strip()
            if not new_name or new_name in headers or anchor not in headers:
                continue
            pos = headers.index(anchor)
            insert_idx = pos if ctx.column_position == "before" else pos + 1
            headers.insert(insert_idx, new_name)
            for i, rec in enumerate(records):
                records[i] = {
                    h: ("" if h == new_name else rec.get(h, "")) for h in headers
                }
            active_targets = [new_name]
            changed_count += max(1, len(records))
        elif spec.key == "remove_column":
            if headers is None or not active_targets or len(headers) <= 1:
                continue
            col_to_remove = active_targets[0]
            if col_to_remove not in headers:
                continue
            headers.remove(col_to_remove)
            for rec in records:
                rec.pop(col_to_remove, None)
            active_targets = [c for c in active_targets if c != col_to_remove]
            changed_count += max(1, len(records))
        elif spec.key == "move_column":
            if headers is None or not active_targets:
                continue
            col_to_move = active_targets[0]
            anchor = ctx.target_column_name.strip()
            if (
                col_to_move not in headers
                or anchor not in headers
                or col_to_move == anchor
            ):
                continue
            headers.remove(col_to_move)
            anchor_idx = headers.index(anchor)
            insert_idx = anchor_idx if ctx.column_position == "before" else anchor_idx + 1
            headers.insert(insert_idx, col_to_move)
            for i, rec in enumerate(records):
                records[i] = {h: rec.get(h, "") for h in headers}
            changed_count += max(1, len(records))
        else:
            for rec in records:
                for col in active_targets:
                    if col not in rec:
                        continue
                    original = rec[col]
                    updated = spec.apply(original, ctx)
                    if updated != original:
                        rec[col] = updated
                        changed_count += 1

    return changed_count


def apply_batch_transforms(
    records: list[dict[str, str]],
    target_columns: Sequence[str],
    operation_keys: Sequence[str],
    context: BatchTransformContext | None = None,
) -> int:
    """Apply selected batch operations in order to target columns across all records.

    Returns the number of cells whose value changed.
    """
    ctx = context or BatchTransformContext()
    specs = [BATCH_TRANSFORMS[k] for k in operation_keys if k in BATCH_TRANSFORMS]
    if not specs or not target_columns:
        return 0

    changed_cells = 0
    for rec in records:
        for col in target_columns:
            if col not in rec:
                continue
            original = rec[col]
            updated = original
            for spec in specs:
                updated = spec.apply(updated, ctx)
            if updated != original:
                rec[col] = updated
                changed_cells += 1
    return changed_cells


def detect_matching_pattern(
    headers: Sequence[str], all_patterns: AllPatterns
) -> tuple[str, PatternSettings] | None:
    if not headers:
        return None
    name = detect_pattern_name(headers, all_patterns)
    if name != "unknown" and name in all_patterns:
        return name, all_patterns[name]
    return None


def validate_batch_records(
    headers: Sequence[str],
    records: Sequence[dict[str, str]],
    settings: PatternSettings,
) -> dict[tuple[int, str], str]:
    """Validate all rows against a matched PatternSettings.

    Returns a mapping of (row_index, header_name) -> error_message.
    """
    columns = settings.gui.columns
    validation = settings.validation

    def _map_row(rec: dict[str, str]) -> dict[str, str]:
        mapped: dict[str, str] = {}
        for col in columns:
            if col.title in rec:
                mapped[col.name] = rec[col.title]
            elif col.name in rec:
                mapped[col.name] = rec[col.name]
            elif col.number < len(headers):
                mapped[col.name] = rec.get(headers[col.number], "")
            else:
                mapped[col.name] = ""
        return mapped

    def _header_for_col(col_name: str) -> str:
        col = columns[col_name]
        if col.title in headers:
            return col.title
        if col.name in headers:
            return col.name
        if col.number < len(headers):
            return headers[col.number]
        return col.title

    mapped_rows = [_map_row(rec) for rec in records]
    invalid_cells: dict[tuple[int, str], str] = {}

    for idx, mapped in enumerate(mapped_rows):
        errors = validate_record(mapped, validation)
        others = [m for j, m in enumerate(mapped_rows) if j != idx]
        unique_errors = validate_unique_fields(mapped, others, validation.unique_cols)
        for col_name, msg in unique_errors.items():
            errors.setdefault(col_name, msg)

        for col_name, msg in errors.items():
            header_name = _header_for_col(col_name)
            invalid_cells[(idx, header_name)] = msg

    return invalid_cells
