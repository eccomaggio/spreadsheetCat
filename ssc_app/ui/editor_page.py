import asyncio

from typing import Any

from nicegui import ui

from ssc_app.application.draft_session import DraftEditorSession
from ssc_app.domain.models import AllPatterns, SessionConfig
from ssc_app.io.tsv_draft import FIELD_LABELS, FIELDS
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend

SAVE_DEBOUNCE_SECONDS = 0.6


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


def _validate_record_stub(record: dict[str, str]) -> tuple[bool, str]:
    # TODO: Implement record validation rules in a later step.
    _ = record
    return True, ""


def register_editor_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns | None = None,
    active_sessions: dict[str, SessionConfig] | None = None,
) -> None:
    sessions = active_sessions if active_sessions is not None else {}

    @ui.page("/editor/session/{session_id}")
    async def pattern_editor_page(session_id: str) -> None:
        user = await user_provider.get_current_user()
        session_config = sessions.get(session_id)
        if session_config is None:
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label("Session not found.").classes("text-h6")
                ui.button("Back to Home", on_click=lambda: ui.navigate.to("/")).props(
                    "color=primary"
                )
            return

        settings = session_config.settings
        if settings is None and all_patterns is not None:
            if session_config.pattern_name in all_patterns:
                settings = all_patterns[session_config.pattern_name]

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
        current_idx = 0
        draft_record: dict[str, str] | None = None
        is_loading = False
        widgets: dict[str, Any] = {}
        combos = settings.combos or {}
        columns = settings.gui.columns
        validation = settings.validation

        def active_record() -> dict[str, str] | None:
            if draft_record is not None:
                return draft_record
            if records:
                return records[current_idx]
            return None

        def save_current_record(*, notify: bool = False) -> bool:
            nonlocal draft_record, current_idx
            rec = active_record()
            if rec is None:
                return True

            is_valid, err_msg = _validate_record_stub(rec)
            if not is_valid:
                if err_msg:
                    ui.notify(err_msg, type="warning")
                return False

            if draft_record is not None:
                records.append(draft_record)
                current_idx = len(records) - 1
                draft_record = None
                pos_label.set_text(f"Record {current_idx + 1} of {len(records)}")

            if notify:
                ui.notify(f"Saved record {current_idx + 1} of {len(records)}.", type="positive")
            return True

        def handle_back_to_home() -> None:
            if not save_current_record(notify=False):
                return
            ui.navigate.to("/")

        with ui.column().classes("w-full gap-1 px-2 py-1"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label(
                    f"Pattern: {session_config.pattern_name} ({user.display_name})"
                ).classes("text-subtitle1 text-weight-bold")
                with ui.row().classes("items-center gap-2"):
                    pos_label = ui.label().classes("text-caption text-weight-medium")
                    ui.button("Back to Home", on_click=handle_back_to_home).props(
                        "flat dense"
                    )

            grid_style = (
                "display: grid; "
                f"grid-template-columns: repeat({settings.gui.column_count}, minmax(0, 1fr)); "
                "grid-auto-rows: auto; "
                "gap: 4px 6px; "
                "width: 100%;"
            )
            with ui.element("div").style(grid_style):
                for col in columns:
                    cell_style = (
                        f"grid-row: {col.start_row + 1} / span {col.row_span}; "
                        f"grid-column: {col.start_col + 1} / span {col.col_span}; "
                        "min-width: 0;"
                    )
                    with ui.element("div").style(cell_style):
                        if col.widget_type == "combo":
                            options = list(combos.get(col.name, ()))
                            widget: Any = (
                                ui.select(
                                    options=options,
                                    label=col.title,
                                    clearable=True,
                                    new_value_mode="add-unique",
                                )
                                .props("dense outlined options-dense")
                                .classes("w-full")
                            )
                        elif col.widget_type == "text":
                            rows = max(2, col.row_span * 2)
                            widget = (
                                ui.textarea(label=col.title)
                                .props(f'dense outlined rows="{rows}"')
                                .classes("w-full h-full")
                            )
                        else:
                            widget = (
                                ui.input(label=col.title)
                                .props("dense outlined")
                                .classes("w-full")
                            )
                        widgets[col.name] = widget

            def load_record() -> None:
                nonlocal is_loading
                is_loading = True
                try:
                    rec = active_record()
                    if rec is None:
                        pos_label.set_text("No records")
                        for col in columns:
                            widgets[col.name].set_value(
                                "" if col.widget_type != "combo" else None
                            )
                        return

                    if draft_record is not None:
                        pos_label.set_text(f"New record ({len(records) + 1})")
                    else:
                        pos_label.set_text(
                            f"Record {current_idx + 1} of {len(records)}"
                        )

                    for col in columns:
                        val = _get_record_value(rec, col.title, col.name, col.number)
                        if col.widget_type == "combo":
                            widgets[col.name].set_value(val if val != "" else None)
                        else:
                            widgets[col.name].set_value(val)
                finally:
                    is_loading = False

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

            for col in columns:
                widgets[col.name].on_value_change(
                    lambda e, n=col.name, t=col.title, idx=col.number: sync_field_to_record(
                        n, t, idx, e.value
                    )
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

            with ui.row().classes("gap-1 mt-1"):
                ui.button("First", on_click=lambda: go_to(0)).props("outline dense")
                ui.button("Previous", on_click=lambda: go_to(current_idx - 1)).props(
                    "outline dense"
                )
                ui.button("New", on_click=on_new_record).props("color=primary dense")
                ui.button("Next", on_click=lambda: go_to(current_idx + 1)).props(
                    "outline dense"
                )
                ui.button("Last", on_click=lambda: go_to(len(records) - 1)).props(
                    "outline dense"
                )
                ui.button(
                    "Save", on_click=lambda: save_current_record(notify=True)
                ).props("color=positive dense")

            load_record()

    @ui.page("/editor/{filename}")
    async def editor_page(filename: str) -> None:
        client = ui.context.client
        user = await user_provider.get_current_user()
        session = await DraftEditorSession.load(
            user=user,
            filename=filename,
            storage=storage,
        )

        pending_save_task: asyncio.Task[None] | None = None
        is_loading_form = False

        def cancel_pending_save() -> None:
            nonlocal pending_save_task
            if pending_save_task is not None and not pending_save_task.done():
                pending_save_task.cancel()
            pending_save_task = None

        async def focus_help_for_field(
            field_name: str, *, open_drawer: bool = False
        ) -> None:
            if open_drawer and not help_drawer.value:
                help_drawer.show()
            await ui.run_javascript(f"""
                const frame = document.getElementById("ssc-help-frame");
                if (frame && frame.contentWindow) {{
                    frame.contentWindow.postMessage(
                        {{ type: "focusField", field: {field_name!r} }},
                        "*"
                    );
                }}
                """)

        async def sync_beforeunload_guard() -> None:
            flag = "true" if session.has_unsaved_changes else "false"
            await client.run_javascript(f"window.__sscUnsaved = {flag};")

        await ui.run_javascript("""
            window.__sscUnsaved = false;
            if (!window.__sscUnloadBound) {
                window.__sscUnloadBound = true;
                window.addEventListener('beforeunload', (e) => {
                    if (window.__sscUnsaved) {
                        e.preventDefault();
                        e.returnValue = '';
                    }
                });
            }
            """)

        help_drawer = ui.right_drawer(value=False, fixed=False).classes(
            "bg-grey-1 border-l"
        )
        with help_drawer:
            with ui.row().classes("w-full items-center justify-between px-3 pt-2"):
                ui.label("Help").classes("text-subtitle1 text-weight-bold")
                ui.button(icon="close", on_click=help_drawer.toggle).props(
                    "flat dense round"
                )
            (
                ui.element("iframe")
                .props('id="ssc-help-frame" src="/_ssc_help/help.htm"')
                .style("width: 100%; height: calc(100vh - 64px); border: 0;")
            )

        with ui.dialog() as leave_dialog, ui.card():
            ui.label("Unsaved changes").classes("text-h6")
            ui.label(
                "You have unsaved changes on the current record. Leave anyway?"
            ).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Stay & Edit", on_click=leave_dialog.close).props("flat")

                async def confirm_leave() -> None:
                    cancel_pending_save()
                    session.has_unsaved_changes = False
                    await sync_beforeunload_guard()
                    leave_dialog.close()
                    ui.navigate.to("/")

                ui.button("Leave Without Saving", on_click=confirm_leave).props(
                    "color=negative"
                )

        async def handle_back_click() -> None:
            if session.has_unsaved_changes:
                leave_dialog.open()
            else:
                cancel_pending_save()
                ui.navigate.to("/")

        with ui.row().classes("w-full items-center justify-between"):
            ui.label(f"Editing: {filename} ({user.display_name})").classes("text-h6")
            with ui.row().classes("items-center gap-3"):
                save_state_label = ui.label("All changes saved").classes(
                    "text-caption text-positive"
                )
                ui.button("Back to Drafts", on_click=handle_back_click).props("outline")
                ui.button(
                    "Help", icon="help_outline", on_click=help_drawer.toggle
                ).props("outline")

        position_label = ui.label().classes("text-subtitle1 text-weight-medium")
        feedback_label = ui.label().classes("text-caption")

        inputs: dict[str, ui.input] = {}
        error_labels: dict[str, ui.label] = {}

        with ui.card().classes("w-full max-w-2xl"):
            for field in FIELDS:
                inp = ui.input(label=FIELD_LABELS[field]).classes("w-full")
                inp.on(
                    "focus",
                    lambda _e, f=field: focus_help_for_field(f, open_drawer=True),
                )
                err_lbl = ui.label().classes("text-caption text-negative")
                err_lbl.visible = False
                inputs[field] = inp
                error_labels[field] = err_lbl

        def load_record_into_form() -> None:
            nonlocal is_loading_form
            is_loading_form = True
            try:
                rec = session.current_row
                position_label.set_text(
                    f"Record {session.current_idx + 1} of {len(session.rows)}"
                )
                for field in FIELDS:
                    inputs[field].set_value(rec.get(field, ""))
            finally:
                is_loading_form = False

        def refresh_ui() -> None:
            errs = session.current_errors
            for field in FIELDS:
                msg = errs.get(field)
                err_lbl = error_labels[field]
                if msg:
                    err_lbl.set_text(msg)
                    err_lbl.visible = True
                    inputs[field].props("error")
                else:
                    err_lbl.set_text("")
                    err_lbl.visible = False
                    inputs[field].props(remove="error")

            if session.has_unsaved_changes:
                save_state_label.set_text("Unsaved changes")
                save_state_label.classes(
                    replace="text-caption text-warning text-weight-medium"
                )
            else:
                save_state_label.set_text("All changes saved")
                save_state_label.classes(replace="text-caption text-positive")

            if errs:
                feedback_label.set_text(
                    "Current record is incomplete or invalid. Complete or delete it before moving."
                )
                feedback_label.classes(
                    replace="text-caption text-negative text-weight-bold"
                )
            else:
                feedback_label.set_text("Current record is valid.")
                feedback_label.classes(replace="text-caption text-positive")

        async def _debounced_save_worker() -> None:
            try:
                await asyncio.sleep(SAVE_DEBOUNCE_SECONDS)
                if not session.current_errors and session.has_unsaved_changes:
                    await session.save_all()
                    refresh_ui()
                    await sync_beforeunload_guard()
            except asyncio.CancelledError:
                return

        async def on_field_input() -> None:
            if is_loading_form:
                return
            values = {field: str(inputs[field].value or "") for field in FIELDS}
            errs = session.update_current_row(values)
            refresh_ui()
            await sync_beforeunload_guard()

            cancel_pending_save()
            if not errs:
                nonlocal pending_save_task
                pending_save_task = asyncio.create_task(_debounced_save_worker())

        for field in FIELDS:
            inputs[field].on_value_change(lambda _e: on_field_input())

        async def on_navigate(target_idx: int) -> None:
            cancel_pending_save()
            ok, msg = await session.navigate_to(target_idx)
            if not ok:
                refresh_ui()
                if msg:
                    ui.notify(msg, type="warning")
                return
            load_record_into_form()
            refresh_ui()
            await sync_beforeunload_guard()

        async def on_add_record() -> None:
            cancel_pending_save()
            ok, msg = await session.add_record()
            if not ok:
                refresh_ui()
                if msg:
                    ui.notify(msg, type="warning")
                return
            load_record_into_form()
            refresh_ui()
            await sync_beforeunload_guard()

        async def on_delete_record() -> None:
            cancel_pending_save()
            saved, msg = await session.delete_current_record()
            load_record_into_form()
            refresh_ui()
            await sync_beforeunload_guard()
            if saved and msg:
                ui.notify(msg, type="positive")

        with ui.row().classes("gap-2 mt-3 flex-wrap"):
            ui.button("First", on_click=lambda: on_navigate(0)).props("outline")
            ui.button(
                "Previous", on_click=lambda: on_navigate(session.current_idx - 1)
            ).props("outline")
            ui.button(
                "Next", on_click=lambda: on_navigate(session.current_idx + 1)
            ).props("outline")
            ui.button(
                "Last", on_click=lambda: on_navigate(len(session.rows) - 1)
            ).props("outline")

        with ui.row().classes("gap-2 mt-2 flex-wrap"):
            ui.button("New Record", on_click=on_add_record).props("color=primary")
            ui.button("Delete Record", on_click=on_delete_record).props(
                "color=negative"
            )

        load_record_into_form()
        refresh_ui()
