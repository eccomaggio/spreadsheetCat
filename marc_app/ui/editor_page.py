import asyncio

from nicegui import ui

from marc_app.application.draft_session import DraftEditorSession
from marc_app.io.tsv_draft import FIELD_LABELS, FIELDS
from marc_app.ports.auth import UserProvider
from marc_app.ports.storage import StorageBackend

SAVE_DEBOUNCE_SECONDS = 0.6


def register_editor_page(
    user_provider: UserProvider,
    storage: StorageBackend,
) -> None:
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
                const frame = document.getElementById("marc-help-frame");
                if (frame && frame.contentWindow) {{
                    frame.contentWindow.postMessage(
                        {{ type: "focusField", field: {field_name!r} }},
                        "*"
                    );
                }}
                """)

        async def sync_beforeunload_guard() -> None:
            flag = "true" if session.has_unsaved_changes else "false"
            await client.run_javascript(f"window.__marcUnsaved = {flag};")

        await ui.run_javascript("""
            window.__marcUnsaved = false;
            if (!window.__marcUnloadBound) {
                window.__marcUnloadBound = true;
                window.addEventListener('beforeunload', (e) => {
                    if (window.__marcUnsaved) {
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
                .props('id="marc-help-frame" src="/_marc_help/help.htm"')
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
