import asyncio
from collections.abc import Callable
from datetime import date
from pathlib import Path
import tempfile
from typing import Any, Literal
from typing import Any, Callable, Literal

from nicegui import ui

from ssc_app.application.marc_21 import format_mrk_as_html, save_as_marc_files
from ssc_app.domain.models import (
    AllPatterns,
    PatternSettings,
    SessionConfig,
    load_user_patterns,
)
from ssc_app.domain.validation import (
    apply_special_functions,
    format_field_hint,
    is_record_ignored,
    validate_field_value,
    validate_record,
    validate_unique_fields,
)
from ssc_app.io.spreadsheet_loader import (
    append_deleted_record_csv,
    serialize_records_csv_bytes,
    serialize_records_xlsx_bytes,
)
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend
from ssc_app.ui.field_traits import (
    HINT_SPECS,
    SNIPPET_SPECS,
    HintSpec,
    SnippetSpec,
    append_snippet,
    format_donor_note,
    has_prefix_marker,
    insert_at_cursor,
    toggle_prefix_marker,
)

VALIDATION_DEBOUNCE_SECONDS = 0.5


def _resolve_help_side(help_position: str) -> Literal["left", "right"]:
    return "left" if help_position == "left" else "right"


def _resolve_help_file(settings: PatternSettings) -> Path | None:
    if settings.help_file is not None and settings.help_file.is_file():
        return settings.help_file
    fallback = (
        Path(__file__).resolve().parent.parent
        / "pattern_data"
        / "unknown_help.html"
    )
    if fallback.is_file():
        return fallback
    return None


def _load_help_html(settings: PatternSettings) -> str | None:
    help_path = _resolve_help_file(settings)
    if help_path is None:
        return None
    return help_path.read_text(encoding="utf-8")


def _record_key_for_column(
    record: dict[str, str], col_title: str, col_name: str, col_index: int
) -> str | None:
    if col_title in record:
        return col_title
    if col_name in record:
        return col_name
    keys = list(record.keys())
    if col_index < len(keys):
        return keys[col_index]
    return None


def _get_record_value(
    record: dict[str, str], col_title: str, col_name: str, col_index: int
) -> str:
    key = _record_key_for_column(record, col_title, col_name, col_index)
    return record[key] if key is not None else ""


def _build_table_rows(
    records: list[dict[str, str]],
    columns: Any,
    current_idx: int,
    *,
    is_draft: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        row: dict[str, Any] = {
            "__idx": idx,
            "__row_num": idx + 1,
            "__is_current": (not is_draft and idx == current_idx),
        }
        for col in columns:
            row[col.name] = _get_record_value(rec, col.title, col.name, col.number)
        rows.append(row)
    return rows


def _set_widget_error(widget: Any, error_msg: str | None) -> None:
    if error_msg:
        safe_msg = error_msg.replace('"', "'")
        widget.props(f'error error-message="{safe_msg}"')
    else:
        widget.props(remove="error error-message")


def _set_widget_hint(widget: Any, hint_msg: str | None) -> None:
    if hint_msg:
        safe_msg = hint_msg.replace('"', "'")
        widget.props(f'hint="{safe_msg}"')
    else:
        widget.props(remove="hint")


def _set_widget_bg_color(widget: Any, bg_color: str | None) -> None:
    if bg_color:
        widget.props(f'bg-color="{bg_color}"')
    else:
        widget.props(remove="bg-color")


def register_editor_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns | None = None,
    active_sessions: dict[str, SessionConfig] | None = None,
    user_patterns_root: Path | None = None,
) -> None:
    sessions = active_sessions if active_sessions is not None else {}

    @ui.page("/editor/session/{session_id}")
    async def pattern_editor_page(session_id: str) -> None:
        user = await user_provider.get_current_user()
        session_config = sessions.get(session_id)
        if session_config is None or (
            session_config.owner_id and session_config.owner_id != user.user_id
        ):
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label("Session not found.").classes("text-h6")
                ui.button("Back to Home", on_click=lambda: ui.navigate.to("/")).props(
                    "color=primary"
                )
            return

        effective_patterns = (
            load_user_patterns(all_patterns, user_patterns_root / user.user_id)
            if all_patterns is not None and user_patterns_root is not None
            else all_patterns
        )
        settings = session_config.settings
        if settings is None and effective_patterns is not None:
            if session_config.pattern_name in effective_patterns:
                settings = effective_patterns[session_config.pattern_name]

        if settings is None:
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label(
                    f"Unknown pattern ({session_config.pattern_name}). "
                    "Editing unknown patterns will be added in a future step."
                ).classes("text-body1")
                ui.button("Back to Home", on_click=lambda: ui.navigate.to("/")).props(
                    "color=primary"
                )
            return

        records = session_config.records
        is_new_flags: list[bool] = [False] * len(records)
        current_idx = 0
        draft_record: dict[str, str] | None = None
        working_record: dict[str, str] | None = None
        is_loading = False
        widgets: dict[str, Any] = {}
        cell_containers: dict[str, ui.element] = {}
        hint_toggle_updaters: dict[str, list[Callable[[str], None]]] = {}
        is_compact = False
        is_table_view = False
        records_table: ui.table | None = None
        field_errors: dict[str, str] = {}
        loaded_values: dict[str, str] = {}
        pending_validation_tasks: dict[str, asyncio.Task[None]] = {}
        combos = settings.combos or {}
        columns = settings.gui.columns
        validation = settings.validation
        children_by_parent: dict[str, list[Any]] = {}
        for _col in columns:
            _parent_name = validation.parent_combos.get(_col.name)
            if _parent_name:
                children_by_parent.setdefault(_parent_name, []).append(_col)

        def refresh_table_view() -> None:
            if not is_table_view or records_table is None:
                return
            records_table.rows = _build_table_rows(
                records,
                columns,
                current_idx,
                is_draft=(draft_record is not None),
            )
            records_table.update()

        def is_current_record_new() -> bool:
            if draft_record is not None:
                return True
            if records and current_idx < len(is_new_flags):
                return is_new_flags[current_idx]
            return False

        def is_current_record_modified() -> bool:
            if draft_record is not None or working_record is None:
                return False
            return any(
                _get_record_value(working_record, col.title, col.name, col.number)
                != loaded_values.get(col.name, "")
                for col in columns
            )

        record_is_ignored = False
        marc_index_by_record_idx: dict[int, int] = {}

        def is_validated_field(col_name: str) -> bool:
            return (
                col_name in validation.required_fields
                or col_name in validation.field_rules
                or col_name in validation.unique_cols
                or col_name in validation.special_functions
                or col_name in validation.ignore_fields
            )

        def update_field_bg(col_name: str, val: str) -> None:
            if col_name in validation.required_fields and not val.strip():
                _set_widget_bg_color(widgets[col_name], "green-1")
            elif (
                draft_record is None
                and col_name in loaded_values
                and val != loaded_values[col_name]
            ):
                _set_widget_bg_color(widgets[col_name], "amber-1")
            else:
                _set_widget_bg_color(widgets[col_name], None)

        def cancel_field_validation(col_name: str) -> None:
            task = pending_validation_tasks.pop(col_name, None)
            if task is not None and not task.done():
                task.cancel()

        def cancel_all_validation_tasks() -> None:
            for col_name in list(pending_validation_tasks):
                cancel_field_validation(col_name)

        def map_record_by_name(rec: dict[str, str]) -> dict[str, str]:
            return {
                col.name: _get_record_value(rec, col.title, col.name, col.number)
                for col in columns
            }

        def other_mapped_records() -> list[dict[str, str]]:
            if draft_record is not None:
                return [map_record_by_name(r) for r in records]
            return [
                map_record_by_name(r)
                for i, r in enumerate(records)
                if i != current_idx
            ]

        def _sync_special_changes(
            rec: dict[str, str], changed: dict[str, str]
        ) -> None:
            nonlocal is_loading
            if not changed:
                return
            prev_loading = is_loading
            is_loading = True
            try:
                for changed_col_name, new_val in changed.items():
                    col_info = columns[changed_col_name]
                    key = _record_key_for_column(
                        rec, col_info.title, col_info.name, col_info.number
                    )
                    if key is not None:
                        rec[key] = new_val
                    if col_info.widget_type == "combo":
                        widgets[changed_col_name].set_value(
                            new_val if new_val != "" else None
                        )
                    else:
                        widgets[changed_col_name].set_value(new_val)
                    update_field_bg(changed_col_name, new_val)
                    field_errors.pop(changed_col_name, None)
                    _set_widget_error(widgets[changed_col_name], None)
            finally:
                is_loading = prev_loading

        def _strip_isbn_hyphens(
            rec: dict[str, str], col_name: str, col_title: str, col_index: int
        ) -> str:
            nonlocal is_loading
            val = _get_record_value(rec, col_title, col_name, col_index).strip()
            rule = validation.field_rules.get(col_name)
            if rule is not None and rule.kind == "isbn" and "-" in val:
                cleaned = val.replace("-", "")
                key = _record_key_for_column(rec, col_title, col_name, col_index)
                if key is not None:
                    rec[key] = cleaned
                prev_loading = is_loading
                is_loading = True
                try:
                    widgets[col_name].set_value(cleaned)
                    update_field_bg(col_name, cleaned)
                finally:
                    is_loading = prev_loading
                return cleaned
            return val

        def validate_single_field(
            col_name: str, col_title: str, col_index: int
        ) -> str | None:
            nonlocal record_is_ignored
            rec = active_record()
            if rec is None:
                record_is_ignored = False
                ignored_badge.visible = False
                field_errors.pop(col_name, None)
                _set_widget_error(widgets[col_name], None)
                return None

            mapped = map_record_by_name(rec)
            now_ignored = is_record_ignored(mapped, validation)
            ignored_badge.visible = now_ignored
            if now_ignored:
                record_is_ignored = True
                field_errors.clear()
                for c in columns:
                    _set_widget_error(widgets[c.name], None)
                _set_widget_hint(widgets[col_name], None)
                return None

            if record_is_ignored:
                record_is_ignored = False
                restored_errors = validate_record(mapped, validation)
                unique_errs_all = validate_unique_fields(
                    mapped, other_mapped_records(), validation.unique_cols
                )
                for k, msg in unique_errs_all.items():
                    restored_errors.setdefault(k, msg)
                field_errors.clear()
                field_errors.update(restored_errors)
                for c in columns:
                    if c.name != col_name:
                        _set_widget_error(widgets[c.name], restored_errors.get(c.name))

            if col_name in validation.special_functions:
                changed = apply_special_functions(
                    mapped, validation, source_field=col_name
                )
                _sync_special_changes(rec, changed)

            val = _strip_isbn_hyphens(rec, col_name, col_title, col_index)
            err: str | None = None
            if col_name in validation.required_fields and not val:
                err = "This field is required."
            elif val and col_name in validation.field_rules:
                err = validate_field_value(val, validation.field_rules[col_name])

            if err is None and val and col_name in validation.unique_cols:
                unique_errs = validate_unique_fields(
                    {col_name: val}, other_mapped_records(), (col_name,)
                )
                err = unique_errs.get(col_name)

            if err:
                field_errors[col_name] = err
            else:
                field_errors.pop(col_name, None)
            _set_widget_error(widgets[col_name], err)

            hint: str | None = None
            if err is None and val and col_name in validation.field_rules:
                hint = format_field_hint(val, validation.field_rules[col_name])
            _set_widget_hint(widgets[col_name], hint)
            return err

        def active_record() -> dict[str, str] | None:
            if working_record is not None:
                return working_record
            if draft_record is not None:
                return draft_record
            return records[current_idx] if records else None

        def get_workspace_stem() -> str:
            base_name = (
                session_config.source_filename
                if session_config.source_filename
                else session_config.pattern_name
            )
            return Path(base_name).stem or "records"

        def _export_current_records() -> None:
            safe_stem = get_workspace_stem()
            headers = [col.title for col in columns]
            export_rows = [
                {
                    col.title: _get_record_value(r, col.title, col.name, col.number)
                    for col in columns
                }
                for r in records
            ]

            source_name = Path(session_config.source_filename or f"{safe_stem}.csv").name
            ext = Path(source_name).suffix.lower()
            if ext in {".xlsx", ".xlsm"}:
                workspace_name = f"{safe_stem}.xlsx"
                payload = serialize_records_xlsx_bytes(headers, export_rows)
            else:
                workspace_name = (
                    source_name if ext in {".csv", ".tsv", ".txt"} else f"{safe_stem}.csv"
                )
                payload = serialize_records_csv_bytes(headers, export_rows)
            asyncio.create_task(storage.write_bytes(user, workspace_name, payload))

        def save_current_record(*, notify: bool = False) -> bool:
            nonlocal draft_record, working_record, current_idx, record_is_ignored
            rec = active_record()
            if rec is None:
                return True

            cancel_all_validation_tasks()
            for col in columns:
                _strip_isbn_hyphens(rec, col.name, col.title, col.number)

            mapped_record = map_record_by_name(rec)
            changed = apply_special_functions(mapped_record, validation)
            _sync_special_changes(rec, changed)
            now_ignored = is_record_ignored(mapped_record, validation)
            record_is_ignored = now_ignored
            ignored_badge.visible = now_ignored

            if now_ignored:
                errors: dict[str, str] = {}
            else:
                errors = validate_record(mapped_record, validation)
                unique_errors = validate_unique_fields(
                    mapped_record, other_mapped_records(), validation.unique_cols
                )
                for col_name, msg in unique_errors.items():
                    errors.setdefault(col_name, msg)

            field_errors.clear()
            field_errors.update(errors)
            for col in columns:
                err = errors.get(col.name)
                _set_widget_error(widgets[col.name], err)
                hint: str | None = None
                if err is None and col.name in validation.field_rules:
                    hint = format_field_hint(
                        mapped_record[col.name], validation.field_rules[col.name]
                    )
                _set_widget_hint(widgets[col.name], hint)

            was_modified = is_current_record_modified()
            can_skip_errors = (
                bool(skip_preexisting_checkbox.value)
                and not is_current_record_new()
                and not was_modified
            )
            if errors and not can_skip_errors:
                first_col = next(iter(errors))
                ui.notify(
                    f"{columns[first_col].title}: {errors[first_col]}",
                    type="warning",
                )
                return False

            if draft_record is not None:
                records.append(rec)
                is_new_flags.append(True)
                current_idx = len(records) - 1
                draft_record = None
                pos_label.set_text(f"Record {current_idx + 1} of {len(records)}")
            elif records:
                records[current_idx] = rec
                if was_modified and current_idx < len(is_new_flags):
                    is_new_flags[current_idx] = True

            working_record = dict(rec)
            loaded_values.clear()
            loaded_values.update(mapped_record)
            for col in columns:
                update_field_bg(col.name, mapped_record[col.name])

            _export_current_records()
            refresh_table_view()

            if notify:
                ui.notify(f"Saved record {current_idx + 1} of {len(records)}.", type="positive")
            return True

        with ui.dialog() as close_invalid_new_dialog, ui.card():
            ui.label("Invalid New Record").classes("text-h6")
            ui.label(
                "This new record has validation errors and cannot be saved. "
                "Would you like to amend it or discard it and close?"
            ).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button(
                    "Amend Record", on_click=close_invalid_new_dialog.close
                ).props("flat")

                def discard_and_close() -> None:
                    nonlocal draft_record, working_record, current_idx
                    cancel_all_validation_tasks()
                    if draft_record is not None:
                        draft_record = None
                    elif records and is_current_record_new():
                        records.pop(current_idx)
                        if current_idx < len(is_new_flags):
                            is_new_flags.pop(current_idx)
                        current_idx = max(0, min(current_idx, len(records) - 1))
                    working_record = None
                    close_invalid_new_dialog.close()
                    ui.navigate.to("/")

                ui.button("Discard & Close", on_click=discard_and_close).props(
                    "color=negative"
                )

        with ui.dialog() as delete_confirm_dialog, ui.card():
            ui.label("Delete Record").classes("text-h6")
            ui.label(
                "Are you sure you want to delete the current record? "
                "It will be appended to the _deleted.csv file."
            ).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=delete_confirm_dialog.close).props("flat")

                async def confirm_delete_record() -> None:
                    nonlocal draft_record, working_record, current_idx
                    rec = active_record()
                    if rec is None:
                        delete_confirm_dialog.close()
                        return
                    cancel_all_validation_tasks()
                    headers = [col.title for col in columns]
                    deleted_row = {
                        col.title: _get_record_value(rec, col.title, col.name, col.number)
                        for col in columns
                    }
                    safe_stem = get_workspace_stem()
                    deleted_filename = f"{safe_stem}_deleted.csv"
                    try:
                        existing_deleted = await storage.read_bytes(
                            user, deleted_filename
                        )
                    except Exception:
                        existing_deleted = b""
                    with tempfile.TemporaryDirectory() as tmpdir:
                        tmp_dir = Path(tmpdir)
                        if existing_deleted:
                            (tmp_dir / deleted_filename).write_bytes(existing_deleted)
                        deleted_path = append_deleted_record_csv(
                            tmp_dir, safe_stem, headers, deleted_row
                        )
                        await storage.write_bytes(
                            user, deleted_path.name, deleted_path.read_bytes()
                        )
                    if draft_record is not None:
                        draft_record = None
                    elif records:
                        records.pop(current_idx)
                        if current_idx < len(is_new_flags):
                            is_new_flags.pop(current_idx)
                        current_idx = max(0, min(current_idx, len(records) - 1))
                    working_record = None
                    _export_current_records()
                    delete_confirm_dialog.close()
                    mark_mrk_stale()
                    load_record()
                    ui.notify(
                        f"Deleted record and appended to {deleted_filename}.",
                        type="positive",
                    )

                ui.button("Delete", on_click=confirm_delete_record).props(
                    "color=negative"
                )

        def on_delete_click() -> None:
            if active_record() is None:
                ui.notify("No record to delete.", type="warning")
                return
            delete_confirm_dialog.open()

        with ui.dialog() as clear_confirm_dialog, ui.card():
            ui.label("Clear Fields").classes("text-h6")
            ui.label(
                "Are you sure you want to clear all input fields for the current record?"
            ).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=clear_confirm_dialog.close).props("flat")

                def confirm_clear_fields() -> None:
                    nonlocal is_loading
                    rec = active_record()
                    cancel_all_validation_tasks()
                    is_loading = True
                    try:
                        for col in columns:
                            if col.name in validation.auto_fill_on_new:
                                continue
                            if rec is not None:
                                key = _record_key_for_column(
                                    rec, col.title, col.name, col.number
                                )
                                if key is not None:
                                    rec[key] = ""
                            if col.widget_type == "combo":
                                widgets[col.name].set_value(None)
                            else:
                                widgets[col.name].set_value("")
                            field_errors.pop(col.name, None)
                            _set_widget_error(widgets[col.name], None)
                            _set_widget_hint(widgets[col.name], None)
                            update_field_bg(col.name, "")
                    finally:
                        is_loading = False
                    clear_confirm_dialog.close()
                    mark_mrk_stale()
                    refresh_table_view()
                    ui.notify("Cleared input fields.", type="info")

                ui.button("Clear", on_click=confirm_clear_fields).props(
                    "color=warning"
                )

        with ui.dialog() as marc_report_dialog, ui.card().classes("w-full max-w-2xl"):
            ui.label("MARC 21 Export Report").classes("text-h6")
            marc_report_summary = ui.label().classes("text-body2 text-grey-8")
            with ui.scroll_area().classes("w-full h-64 border rounded p-2 bg-grey-1"):
                marc_report_list = ui.column().classes("w-full gap-1")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                def open_mrk_from_report() -> None:
                    marc_report_dialog.close()
                    set_drawer_mode("mrk")
                    help_drawer.show()
                    scroll_mrk_to_record(current_idx)

                ui.button("View .mrk", on_click=open_mrk_from_report).props("outline")
                ui.button("Close", on_click=marc_report_dialog.close).props(
                    "color=primary"
                )

        def on_clear_click() -> None:
            if active_record() is None:
                ui.notify("No record to clear.", type="warning")
                return
            clear_confirm_dialog.open()

        def on_close_click() -> None:
            if save_current_record(notify=False):
                ui.navigate.to("/")
                return
            if is_current_record_new():
                close_invalid_new_dialog.open()

        help_side = _resolve_help_side(settings.gui.help_position)
        help_html = _load_help_html(settings)
        if help_side == "left":
            help_drawer: ui.left_drawer | ui.right_drawer = (
                ui.left_drawer(value=False, fixed=False)
                .props("width=420")
                .classes("bg-grey-1 border-r")
            )
        else:
            help_drawer = (
                ui.right_drawer(value=False, fixed=False)
                .props("width=420")
                .classes("bg-grey-1 border-l")
            )

        with help_drawer:
            with ui.row().classes("w-full items-center justify-between px-3 pt-2"):
                if settings.gui.enable_marc:
                    drawer_mode: ui.toggle | None = ui.toggle(
                        {"help": "Help", "mrk": "MARC (.mrk)"}, value="help"
                    ).props("dense no-caps unelevated")
                else:
                    drawer_mode = None
                    ui.label("Help").classes("text-subtitle1 text-weight-bold")
                ui.button(icon="close", on_click=help_drawer.toggle).props(
                    "flat dense round"
                )

            with ui.column().classes("w-full flex-1 gap-0") as help_pane:
                if help_html is not None:
                    help_frame = (
                        ui.element("iframe")
                        .props('id="ssc-pattern-help-frame"')
                        .classes("w-full flex-1 border-0")
                        .style("height: calc(100vh - 64px);")
                    )
                    help_frame._props["srcdoc"] = help_html
                else:
                    ui.label("No help file is available for this pattern.").classes(
                        "text-body2 text-grey-7 p-3"
                    )

            with ui.column().classes("w-full flex-1 p-2 gap-1") as mrk_pane:
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    mrk_filename_label = ui.label(
                        "No .mrk file generated yet."
                    ).classes("text-caption text-grey-7")
                    mrk_view_toggle = ui.toggle(
                        {"pretty": "Pretty", "raw": "Raw"}, value="pretty"
                    ).props("dense no-caps unelevated")
                mrk_stale_badge = (
                    ui.badge("Out of date — click Save as MARC 21 to refresh", color="warning")
                    .props("outline")
                    .classes("self-start")
                )
                mrk_stale_badge.visible = False

                mrk_pretty_frame = (
                    ui.element("iframe")
                    .props('id="ssc-mrk-pretty-frame"')
                    .classes("w-full flex-1 border rounded bg-white")
                    .style("height: calc(100vh - 132px);")
                )
                mrk_pretty_frame._props["srcdoc"] = format_mrk_as_html("")

                with (
                    ui.scroll_area()
                    .classes("w-full flex-1 border rounded bg-white p-2")
                    .style("height: calc(100vh - 132px);")
                ) as mrk_raw_scroll:
                    mrk_raw_label = (
                        ui.label("")
                        .classes("text-xs text-grey-9")
                        .style(
                            "white-space: pre-wrap; "
                            "font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;"
                        )
                    )
                mrk_raw_scroll.visible = False
            mrk_pane.visible = False

            has_exported_marc = False

            def mark_mrk_stale() -> None:
                if has_exported_marc:
                    mrk_stale_badge.visible = True

            def set_mrk_view(view: str) -> None:
                is_pretty = view == "pretty"
                mrk_pretty_frame.visible = is_pretty
                mrk_raw_scroll.visible = not is_pretty
                if mrk_view_toggle.value != view:
                    mrk_view_toggle.value = view
                if is_pretty and help_drawer.value and mrk_pane.visible and draft_record is None:
                    scroll_mrk_to_record(current_idx)

            mrk_view_toggle.on_value_change(
                lambda e: set_mrk_view(str(e.value or "pretty"))
            )

            def scroll_mrk_to_record(target_idx: int) -> None:
                if not help_drawer.value or not mrk_pane.visible or not mrk_pretty_frame.visible:
                    return
                export_idx = marc_index_by_record_idx.get(target_idx)
                target_id_js = (
                    f'doc.getElementById("mrk-rec-{export_idx}")'
                    if export_idx is not None
                    else "null"
                )
                ui.run_javascript(f"""
                    try {{
                        const frame = document.getElementById("ssc-mrk-pretty-frame");
                        const doc = frame && (frame.contentDocument || (frame.contentWindow && frame.contentWindow.document));
                        if (doc) {{
                            doc.querySelectorAll(".mrk-record-active").forEach((el) => {{
                                el.classList.remove("mrk-record-active");
                            }});
                            const target = {target_id_js};
                            if (target) {{
                                target.classList.add("mrk-record-active");
                                target.scrollIntoView({{ behavior: "smooth", block: "start" }});
                            }}
                        }}
                    }} catch (_err) {{}}
                """)

            def set_drawer_mode(mode: str) -> None:
                is_mrk = mode == "mrk"
                help_pane.visible = not is_mrk
                mrk_pane.visible = is_mrk
                if drawer_mode is not None and drawer_mode.value != mode:
                    drawer_mode.value = mode
                if is_mrk and draft_record is None:
                    scroll_mrk_to_record(current_idx)

            if drawer_mode is not None:
                drawer_mode.on_value_change(
                    lambda e: set_drawer_mode(str(e.value or "help"))
                )

        last_focused_field: str | None = None

        def scroll_help_to_field(field_name: str) -> None:
            nonlocal last_focused_field
            last_focused_field = field_name
            if not help_drawer.value or help_html is None:
                return
            ui.run_javascript(f"""
                try {{
                    const frame = document.getElementById("ssc-pattern-help-frame");
                    const doc = frame && (frame.contentDocument || (frame.contentWindow && frame.contentWindow.document));
                    if (doc) {{
                        doc.querySelectorAll(".active-help-heading").forEach((el) => {{
                            el.classList.remove("active-help-heading");
                        }});
                        doc.querySelectorAll(".active-help-body").forEach((el) => {{
                            el.classList.remove("active-help-body");
                        }});
                        const target = doc.getElementById({field_name!r});
                        if (target) {{
                            const heading = target.tagName === "H2" ? target : (target.closest("h2") || target);
                            heading.classList.add("active-help-heading");
                            let sibling = heading.nextElementSibling;
                            while (sibling && sibling.tagName !== "H2") {{
                                if (sibling.tagName !== "BR") {{
                                    sibling.classList.add("active-help-body");
                                }}
                                sibling = sibling.nextElementSibling;
                            }}
                            heading.scrollIntoView({{ behavior: "smooth", block: "start" }});
                        }}
                    }}
                }} catch (_err) {{}}
            """)

        def toggle_help_drawer() -> None:
            help_drawer.toggle()
            if help_drawer.value and last_focused_field is not None:
                scroll_help_to_field(last_focused_field)

        distinct_start_rows = sorted({col.start_row for col in columns})
        compact_row_map = {row: idx for idx, row in enumerate(distinct_start_rows)}

        def _cell_style(col: Any, compact: bool) -> str:
            if compact:
                start_row = compact_row_map[col.start_row] + 1
                row_span = 1
            else:
                start_row = col.start_row + 1
                row_span = col.row_span
            return (
                f"grid-row: {start_row} / span {row_span}; "
                f"grid-column: {col.start_col + 1} / span {col.col_span}; "
                "min-width: 0;"
            )

        def apply_display_mode() -> None:
            for col in columns:
                cell = cell_containers.get(col.name)
                if cell is not None:
                    cell.style(replace=_cell_style(col, is_compact))
                if col.widget_type == "text":
                    widget = widgets.get(col.name)
                    if widget is not None:
                        if is_compact:
                            widget.props('rows="1" input-style="resize: none;"')
                            widget.classes(remove="h-full")
                        else:
                            rows = max(2, col.row_span * 2)
                            widget.props(f'rows="{rows}"')
                            widget.props(remove="input-style")
                            widget.classes(add="h-full")

        def toggle_compact_mode() -> None:
            nonlocal is_compact
            is_compact = not is_compact
            if is_compact:
                compact_btn.props(remove="outline")
                compact_btn.props("unelevated color=primary")
            else:
                compact_btn.props(remove="unelevated color")
                compact_btn.props("outline")
            apply_display_mode()

        def toggle_table_view() -> None:
            nonlocal is_table_view
            is_table_view = not is_table_view
            if is_table_view:
                table_view_btn.props(remove="outline")
                table_view_btn.props("unelevated color=primary")
                main_column.style(replace="height: calc(100vh - 80px); overflow: hidden;")
                table_container.visible = True
                refresh_table_view()
            else:
                table_view_btn.props(remove="unelevated color")
                table_view_btn.props("outline")
                main_column.style(replace="")
                table_container.visible = False

        with ui.column().classes("w-full gap-1 px-2 py-1 no-wrap") as main_column:
            with ui.row().classes("w-full items-center justify-between shrink-0"):
                ui.label(
                    f"Pattern: {session_config.pattern_name} ({user.display_name})"
                ).classes("text-subtitle1 text-weight-bold")
                with ui.row().classes("items-center gap-2"):
                    pos_label = ui.label().classes("text-caption text-weight-medium")
                    ignored_badge = (
                        ui.badge(
                            "Ignored — skipped in validation & MARC export",
                            color="grey-7",
                        )
                        .props("outline")
                    )
                    ignored_badge.visible = False
                    compact_btn = ui.button(
                        "Compact", icon="view_agenda", on_click=toggle_compact_mode
                    ).props("outline dense")
                    table_view_btn = ui.button(
                        "Table View", icon="table_rows", on_click=toggle_table_view
                    ).props("outline dense")
                    ui.button(
                        "Help", icon="help_outline", on_click=toggle_help_drawer
                    ).props("outline dense")

            def _open_donor_note_dialog(target_widget: Any) -> None:
                sublib_widget = widgets.get("sublib")
                initial_sublib = (
                    ""
                    if sublib_widget is None or sublib_widget.value is None
                    else str(sublib_widget.value).strip()
                )
                today_iso = date.today().strftime("%Y-%m-%d")

                with ui.dialog() as dlg, ui.card().classes("w-[420px] max-w-full"):
                    ui.label("Insert Donor Note").classes("text-subtitle1 text-weight-bold")
                    sublib_input = (
                        ui.input(label="Sublibrary (optional)", value=initial_sublib)
                        .props("dense outlined clearable")
                        .classes("w-full")
                    )
                    donor_input = (
                        ui.input(label="Donor name", placeholder="anonymous")
                        .props("dense outlined autofocus")
                        .classes("w-full")
                    )
                    with (
                        ui.input(label="Date", value=today_iso)
                        .props("dense outlined")
                        .classes("w-full") as date_input
                    ):
                        with date_input.add_slot("append"):
                            with ui.icon("event").classes("cursor-pointer"):
                                with ui.menu() as date_menu:
                                    ui.date().bind_value(date_input).on(
                                        "update:model-value",
                                        lambda _e: date_menu.close(),
                                    )

                    preview_label = ui.label().classes("text-caption text-grey-7")

                    def _update_preview(_e: Any = None) -> None:
                        preview_label.set_text(
                            "Output: "
                            + format_donor_note(
                                str(sublib_input.value or ""),
                                str(donor_input.value or ""),
                                str(date_input.value or ""),
                            )
                        )

                    _update_preview()
                    sublib_input.on_value_change(_update_preview)
                    donor_input.on_value_change(_update_preview)
                    date_input.on_value_change(_update_preview)

                    def _confirm() -> None:
                        note = format_donor_note(
                            str(sublib_input.value or ""),
                            str(donor_input.value or ""),
                            str(date_input.value or ""),
                        )
                        current_val = (
                            ""
                            if target_widget.value is None
                            else str(target_widget.value)
                        )
                        target_widget.set_value(append_snippet(current_val, note))
                        dlg.close()

                    with ui.row().classes("w-full justify-end gap-2 mt-2"):
                        ui.button("Cancel", on_click=dlg.close).props("flat")
                        ui.button("Insert", on_click=_confirm).props("color=primary")

                dlg.open()

            def _attach_field_trait_icons(
                *,
                col_name: str,
                widget: Any,
                hint_specs: list[HintSpec],
                snippet_specs: list[SnippetSpec],
            ) -> None:
                with widget.add_slot("append"):
                    with ui.row().classes("items-center gap-0.5 no-wrap"):
                        for spec in hint_specs:
                            btn = (
                                ui.button(icon=spec.icon)
                                .props("flat dense round size=xs")
                                .classes("text-grey-6 hover:text-primary")
                            )
                            btn.tooltip(spec.tooltip)

                            if spec.mode == "toggle_prefix":
                                def _update_visual(
                                    val: str,
                                    b: ui.button = btn,
                                    marker: str = spec.text,
                                ) -> None:
                                    if has_prefix_marker(val, marker):
                                        b.classes(add="text-primary", remove="text-grey-6")
                                    else:
                                        b.classes(add="text-grey-6", remove="text-primary")

                                hint_toggle_updaters.setdefault(col_name, []).append(
                                    _update_visual
                                )

                                def _on_toggle(
                                    _e: Any,
                                    w: Any = widget,
                                    marker: str = spec.text,
                                    upd: Callable[[str], None] = _update_visual,
                                ) -> None:
                                    cur = "" if w.value is None else str(w.value)
                                    new_val, _ = toggle_prefix_marker(cur, marker)
                                    w.set_value(new_val)
                                    upd(new_val)

                                btn.on_click(_on_toggle)
                            else:
                                btn.on("mousedown.prevent", lambda: None)

                                async def _on_insert_cursor(
                                    _e: Any,
                                    w: Any = widget,
                                    insertion: str = spec.text,
                                ) -> None:
                                    start: int | None = None
                                    end: int | None = None
                                    try:
                                        sel = await ui.run_javascript(
                                            f"""
                                            (() => {{
                                                const root = document.getElementById({w.html_id!r});
                                                const inp = root ? root.querySelector('input, textarea') : null;
                                                if (!inp) return null;
                                                return [inp.selectionStart, inp.selectionEnd];
                                            }})()
                                            """,
                                            timeout=1.0,
                                        )
                                        if isinstance(sel, list) and len(sel) == 2:
                                            start = int(sel[0]) if sel[0] is not None else None
                                            end = int(sel[1]) if sel[1] is not None else None
                                    except Exception:
                                        start, end = None, None

                                    cur = "" if w.value is None else str(w.value)
                                    new_val, new_pos = insert_at_cursor(
                                        cur, insertion, start, end
                                    )
                                    w.set_value(new_val)
                                    try:
                                        await ui.run_javascript(
                                            f"""
                                            (() => {{
                                                const root = document.getElementById({w.html_id!r});
                                                const inp = root ? root.querySelector('input, textarea') : null;
                                                if (!inp) return;
                                                inp.focus();
                                                inp.setSelectionRange({new_pos}, {new_pos});
                                            }})()
                                            """,
                                            timeout=1.0,
                                        )
                                    except Exception:
                                        pass

                                btn.on_click(_on_insert_cursor)

                        for s_spec in snippet_specs:
                            s_btn = (
                                ui.button(icon=s_spec.icon)
                                .props("flat dense round size=xs")
                                .classes("text-grey-6 hover:text-primary")
                            )
                            s_btn.tooltip(s_spec.tooltip)
                            if s_spec.handler == "donor_note":
                                s_btn.on_click(
                                    lambda _e, w=widget: _open_donor_note_dialog(w)
                                )

            grid_style = (
                "display: grid; "
                f"grid-template-columns: repeat({settings.gui.column_count}, minmax(0, 1fr)); "
                "grid-auto-rows: auto; "
                "gap: 4px 6px; "
                "width: 100%;"
            )
            with ui.element("div").classes("shrink-0").style(grid_style):
                for col in sorted(
                    columns, key=lambda c: (c.start_row, c.start_col, c.number)
                ):
                    with ui.element("div").style(_cell_style(col, is_compact)) as cell:
                        cell_containers[col.name] = cell
                        is_required = col.name in validation.required_fields
                        label = f"* {col.title} (required)" if is_required else col.title
                        required_props = (
                            ' color="green-8" label-color="green-9"' if is_required else ""
                        )
                        if col.widget_type == "combo":
                            options = list(combos.get(col.name, ()))
                            widget: Any = (
                                ui.select(
                                    options=options,
                                    label=label,
                                    clearable=True,
                                    new_value_mode="add-unique",
                                )
                                .props(f"dense outlined options-dense{required_props}")
                                .classes("w-full")
                            )
                        elif col.widget_type == "text":
                            rows = max(2, col.row_span * 2)
                            widget = (
                                ui.textarea(label=label)
                                .props(f'dense outlined rows="{rows}"{required_props}')
                                .classes("w-full h-full")
                            )
                        else:
                            widget = (
                                ui.input(label=label)
                                .props(f"dense outlined{required_props}")
                                .classes("w-full")
                            )
                        widgets[col.name] = widget
                        if col.widget_type != "combo":
                            hint_specs = [
                                HINT_SPECS[t] for t in col.traits if t in HINT_SPECS
                            ]
                            snippet_specs = [
                                SNIPPET_SPECS[t]
                                for t in col.traits
                                if t in SNIPPET_SPECS
                            ]
                            if hint_specs or snippet_specs:
                                _attach_field_trait_icons(
                                    col_name=col.name,
                                    widget=widget,
                                    hint_specs=hint_specs,
                                    snippet_specs=snippet_specs,
                                )

            def load_record() -> None:
                nonlocal is_loading, working_record, record_is_ignored
                is_loading = True
                cancel_all_validation_tasks()
                field_errors.clear()
                loaded_values.clear()
                try:
                    source_rec = (
                        draft_record
                        if draft_record is not None
                        else (records[current_idx] if records else None)
                    )
                    if source_rec is None:
                        working_record = None
                        record_is_ignored = False
                        ignored_badge.visible = False
                        pos_label.set_text("No records")
                        for col in columns:
                            if col.widget_type == "combo" and col.name in validation.parent_combos:
                                widgets[col.name].set_options(
                                    list(combos.get(col.name, ())), value=None
                                )
                            else:
                                widgets[col.name].set_value(
                                    "" if col.widget_type != "combo" else None
                                )
                            _set_widget_error(widgets[col.name], None)
                            _set_widget_hint(widgets[col.name], None)
                            _set_widget_bg_color(widgets[col.name], None)
                            for upd in hint_toggle_updaters.get(col.name, ()):
                                upd("")
                        return

                    working_record = dict(source_rec)
                    rec = working_record

                    if draft_record is not None:
                        pos_label.set_text(f"New record ({len(records) + 1})")
                    else:
                        pos_label.set_text(
                            f"Record {current_idx + 1} of {len(records)}"
                        )

                    mapped_record = map_record_by_name(rec)
                    now_ignored = is_record_ignored(mapped_record, validation)
                    record_is_ignored = now_ignored
                    ignored_badge.visible = now_ignored

                    loaded_errors: dict[str, str] = {}
                    if draft_record is None and not now_ignored:
                        loaded_errors = validate_record(mapped_record, validation)
                        unique_errors = validate_unique_fields(
                            mapped_record,
                            other_mapped_records(),
                            validation.unique_cols,
                        )
                        for col_name, msg in unique_errors.items():
                            loaded_errors.setdefault(col_name, msg)
                        field_errors.update(loaded_errors)

                    for col in columns:
                        val = _get_record_value(rec, col.title, col.name, col.number)
                        if draft_record is None:
                            loaded_values[col.name] = val
                        if col.widget_type == "combo":
                            if col.name in validation.parent_combos:
                                parent_name = validation.parent_combos[col.name]
                                try:
                                    parent_col = columns[parent_name]
                                    parent_val = _get_record_value(
                                        rec,
                                        parent_col.title,
                                        parent_col.name,
                                        parent_col.number,
                                    )
                                except KeyError:
                                    parent_val = ""
                                opts = (
                                    list(combos.get(parent_val, ()))
                                    if parent_val
                                    else list(combos.get(col.name, ()))
                                )
                                if val and val not in opts:
                                    opts.append(val)
                                widgets[col.name].set_options(
                                    opts, value=(val if val != "" else None)
                                )
                            else:
                                widgets[col.name].set_value(val if val != "" else None)
                        else:
                            widgets[col.name].set_value(val)
                        err = loaded_errors.get(col.name)
                        _set_widget_error(widgets[col.name], err)
                        hint = (
                            format_field_hint(val, validation.field_rules[col.name])
                            if err is None
                            and val.strip()
                            and col.name in validation.field_rules
                            else None
                        )
                        _set_widget_hint(widgets[col.name], hint)
                        update_field_bg(col.name, val)
                        for upd in hint_toggle_updaters.get(col.name, ()):
                            upd(val)
                finally:
                    is_loading = False
                    refresh_table_view()
                if draft_record is None and records:
                    scroll_mrk_to_record(current_idx)

            async def _debounced_validate_field(
                col_name: str, col_title: str, col_index: int
            ) -> None:
                try:
                    await asyncio.sleep(VALIDATION_DEBOUNCE_SECONDS)
                    if not is_loading:
                        validate_single_field(col_name, col_title, col_index)
                except asyncio.CancelledError:
                    return

            def sync_field_to_record(
                col_name: str, col_title: str, col_index: int, value: Any
            ) -> None:
                if is_loading:
                    return
                rec = active_record()
                if rec is None:
                    return
                text = "" if value is None else str(value)
                key = _record_key_for_column(rec, col_title, col_name, col_index)
                if key is not None:
                    rec[key] = text

                update_field_bg(col_name, text)
                for upd in hint_toggle_updaters.get(col_name, ()):
                    upd(text)
                mark_mrk_stale()

                if col_name in children_by_parent:
                    for child_col in children_by_parent[col_name]:
                        child_widget = widgets.get(child_col.name)
                        if child_widget is None:
                            continue
                        new_opts = (
                            list(combos.get(text, ()))
                            if text
                            else list(combos.get(child_col.name, ()))
                        )
                        cur_val = child_widget.value
                        next_val = (
                            cur_val
                            if (cur_val is not None and str(cur_val) in new_opts)
                            else None
                        )
                        child_widget.set_options(new_opts, value=next_val)

                if is_validated_field(col_name):
                    cancel_field_validation(col_name)
                    pending_validation_tasks[col_name] = asyncio.create_task(
                        _debounced_validate_field(col_name, col_title, col_index)
                    )

            def on_field_blur(
                col_name: str, col_title: str, col_index: int
            ) -> None:
                if is_loading:
                    return
                cancel_field_validation(col_name)
                validate_single_field(col_name, col_title, col_index)

            for col in columns:
                widgets[col.name].on_value_change(
                    lambda e, n=col.name, t=col.title, idx=col.number: sync_field_to_record(
                        n, t, idx, e.value
                    )
                )
                widgets[col.name].on(
                    "blur",
                    lambda _e, n=col.name, t=col.title, idx=col.number: on_field_blur(
                        n, t, idx
                    ),
                )
                widgets[col.name].on(
                    "focus",
                    lambda _e, n=col.name: scroll_help_to_field(n),
                )

            def go_to(target_idx: int) -> None:
                nonlocal current_idx
                if not save_current_record(notify=False):
                    return
                if not records:
                    return
                current_idx = max(0, min(len(records) - 1, target_idx))
                load_record()

            def on_new_record() -> None:
                nonlocal draft_record
                if not save_current_record(notify=False):
                    return

                base_rec = active_record()
                if base_rec is not None:
                    new_rec = dict(base_rec)
                else:
                    new_rec = {col.title: "" for col in columns}

                for col in columns:
                    key = _record_key_for_column(
                        new_rec, col.title, col.name, col.number
                    )
                    if key is None:
                        continue
                    if col.name in validation.clear_on_new:
                        new_rec[key] = ""
                    if col.name in validation.auto_fill_on_new:
                        new_rec[key] = validation.auto_fill_on_new[col.name]

                draft_record = new_rec
                load_record()

            async def on_save_as_marc21() -> None:
                nonlocal has_exported_marc
                if not save_current_record(notify=False):
                    return
                if not records:
                    ui.notify("No records to export as MARC 21.", type="warning")
                    return
                exportable_rows: list[dict[str, str]] = []
                new_marc_index_by_record_idx: dict[int, int] = {}
                ignored_count = 0
                for idx, rec in enumerate(records):
                    mapped = map_record_by_name(rec)
                    if is_record_ignored(mapped, validation):
                        ignored_count += 1
                    else:
                        new_marc_index_by_record_idx[idx] = len(exportable_rows)
                        exportable_rows.append(mapped)

                if not exportable_rows:
                    ui.notify(
                        "No non-ignored records to export as MARC 21.",
                        type="warning",
                    )
                    return

                safe_stem = get_workspace_stem()
                with tempfile.TemporaryDirectory() as tmpdir:
                    output_base = Path(tmpdir) / safe_stem
                    try:
                        export_result = save_as_marc_files(
                            exportable_rows,
                            output_base,
                            settings,
                            create_chu_file=True,
                            user=user,
                        )
                    except Exception as exc:
                        ui.notify(f"Failed to save MARC 21 files: {exc}", type="negative")
                        return
                    created = [
                        export_result.mrk_path.name,
                        export_result.mrc_path.name,
                        export_result.log_path.name,
                    ]
                    if export_result.chu_path is not None:
                        created.insert(2, export_result.chu_path.name)

                    export_paths = [
                        export_result.mrk_path,
                        export_result.mrc_path,
                        export_result.log_path,
                    ]
                    if export_result.chu_path is not None:
                        export_paths.append(export_result.chu_path)
                    for p in export_paths:
                        await storage.write_bytes(user, p.name, p.read_bytes())

                    mrk_text = export_result.mrk_path.read_text(encoding="utf-8")
                    mrk_filename = export_result.mrk_path.name

                marc_index_by_record_idx.clear()
                marc_index_by_record_idx.update(new_marc_index_by_record_idx)
                has_exported_marc = True
                mrk_stale_badge.visible = False
                mrk_filename_label.set_text(mrk_filename)
                mrk_raw_label.set_text(mrk_text)
                mrk_pretty_frame._props["srcdoc"] = format_mrk_as_html(mrk_text)
                mrk_pretty_frame.update()
                if view_marc_btn is not None:
                    view_marc_btn.visible = True

                excluded_note = (
                    f" ({ignored_count} ignored record(s) excluded)"
                    if ignored_count
                    else ""
                )
                if export_result.warnings:
                    marc_report_summary.set_text(
                        f"Saved {', '.join(created)} to workspace{excluded_note} "
                        f"with {len(export_result.warnings)} warning(s):"
                    )
                    marc_report_list.clear()
                    with marc_report_list:
                        for msg in export_result.warnings:
                            ui.label(f"• {msg}").classes("text-body2 text-orange-9")
                    marc_report_dialog.open()
                else:
                    set_drawer_mode("mrk")
                    help_drawer.show()
                    scroll_mrk_to_record(current_idx)
                    ui.notify(
                        f"Saved {', '.join(created)} to workspace{excluded_note} (no warnings).",
                        type="positive",
                    )

            def on_view_as_marc() -> None:
                set_drawer_mode("mrk")
                help_drawer.show()
                scroll_mrk_to_record(current_idx)

            def on_edit_ui() -> None:
                if not save_current_record(notify=False):
                    return
                ui.navigate.to(f"/editor/session/{session_id}/ui")

            view_marc_btn: ui.button | None = None

            table_columns: list[dict[str, Any]] = [
                {
                    "name": "__row_num",
                    "label": "#",
                    "field": "__row_num",
                    "align": "right",
                    "headerStyle": "position: relative; white-space: nowrap;",
                    "style": "width: 48px; white-space: nowrap;",
                }
            ] + [
                {
                    "name": col.name,
                    "label": col.title,
                    "field": col.name,
                    "align": "left",
                    "headerStyle": "position: relative; white-space: nowrap; width: 180px;",
                    "style": (
                        "overflow: hidden; "
                        "text-overflow: ellipsis; white-space: nowrap;"
                    ),
                }
                for col in columns
            ]

            def on_table_row_click(e: Any) -> None:
                args = getattr(e, "args", None)
                if (
                    not isinstance(args, list)
                    or len(args) < 2
                    or not isinstance(args[1], dict)
                ):
                    return
                target_idx = args[1].get("__idx")
                if isinstance(target_idx, int):
                    go_to(target_idx)

            ui.add_head_html(
                """
                <script>
                window.__sscStartColResize = function(ev) {
                    ev.preventDefault();
                    ev.stopPropagation();
                    const th = ev.target.closest('th');
                    if (!th) return;
                    const table = th.closest('table');
                    const tr = th.parentElement;
                    if (table && tr && table.style.tableLayout !== 'fixed') {
                        Array.from(tr.children).forEach((cell) => {
                            const cw = Math.round(cell.getBoundingClientRect().width);
                            cell.style.width = cw + 'px';
                            cell.style.minWidth = cw + 'px';
                            cell.style.maxWidth = cw + 'px';
                        });
                        table.style.tableLayout = 'fixed';
                        table.style.width = 'max-content';
                    }
                    const startX = ev.clientX;
                    const startW = th.getBoundingClientRect().width;
                    const onMove = (e) => {
                        const w = Math.max(50, Math.round(startW + (e.clientX - startX)));
                        th.style.width = w + 'px';
                        th.style.minWidth = w + 'px';
                        th.style.maxWidth = w + 'px';
                    };
                    const onUp = () => {
                        document.removeEventListener('mousemove', onMove);
                        document.removeEventListener('mouseup', onUp);
                    };
                    document.addEventListener('mousemove', onMove);
                    document.addEventListener('mouseup', onUp);
                };
                </script>
                """
            )

            with ui.column().classes("w-full mt-1 flex-1 min-h-0") as table_container:
                records_table = (
                    ui.table(
                        columns=table_columns,
                        rows=[],
                        row_key="__idx",
                        pagination={"rowsPerPage": 0},
                    )
                    .props("dense flat bordered virtual-scroll hide-bottom")
                    .classes("w-full h-full cursor-pointer bg-grey-2")
                    .style("height: 100%;")
                )
                records_table.add_slot(
                    "header-cell",
                    r"""
                    <q-th :props="props">
                        {{ props.col.label }}
                        <div
                            style="position: absolute; top: 0; right: 0; width: 6px; height: 100%; cursor: col-resize; user-select: none;"
                            onmousedown="window.__sscStartColResize && window.__sscStartColResize(event)"
                            @click.stop
                        ></div>
                    </q-th>
                    """,
                )
                records_table.add_slot(
                    "body-cell",
                    r"""
                    <q-td
                        :props="props"
                        :class="props.row.__is_current ? 'bg-blue-1 text-weight-medium' : ''"
                    >
                        {{ props.value }}
                    </q-td>
                    """,
                )
                records_table.on("rowClick", on_table_row_click)
            table_container.visible = False

        with ui.footer().classes("bg-white text-dark border-t px-2 py-1"):
            with ui.row().classes("w-full items-center gap-1"):
                ui.button("First", on_click=lambda: go_to(0)).props("outline dense")
                ui.button(
                    icon="arrow_back", on_click=lambda: go_to(current_idx - 1)
                ).props("outline dense").tooltip("Previous")
                ui.button("New", on_click=on_new_record).props("color=primary dense")
                ui.button(
                    icon="arrow_forward", on_click=lambda: go_to(current_idx + 1)
                ).props("outline dense").tooltip("Next")
                ui.button("Last", on_click=lambda: go_to(len(records) - 1)).props(
                    "outline dense"
                ).classes("mr-3")
                ui.button(
                    "Save", on_click=lambda: save_current_record(notify=True)
                ).props("color=positive dense")
                if settings.gui.enable_marc:
                    ui.button("Save as MARC 21", on_click=on_save_as_marc21).props(
                        "outline dense"
                    )
                    view_marc_btn = ui.button(
                        "View as MARC", on_click=on_view_as_marc
                    ).props("outline dense")
                    view_marc_btn.visible = False
                ui.button("Clear", on_click=on_clear_click).props(
                    "color=warning outline dense"
                )
                ui.button("Delete", on_click=on_delete_click).props(
                    "color=negative outline dense"
                )
                skip_preexisting_checkbox = ui.checkbox(
                    "Skip checks for pre-existing records", value=False
                ).classes("ml-2")
                ui.space()
                ui.button(
                    "Batch edit",
                    icon="edit_note",
                    on_click=lambda: ui.navigate.to(
                        f"/editor/session/{session_id}/batch"
                    ),
                ).props("outline dense")
                ui.button(
                    "Edit UI",
                    icon="dashboard_customize",
                    on_click=lambda: on_edit_ui(),
                ).props("outline dense")
                ui.separator().props("vertical").classes("mx-1")
                ui.button("Close", on_click=on_close_click).props(
                    "color=negative dense"
                )

        load_record()
