import csv
import io
from pathlib import Path

from nicegui import ui
from pydantic import ValidationError

from marc_app.domain.models import UserContext, WorkflowStatus
from marc_app.domain.validation import MarcDraftRow
from marc_app.ports.auth import UserProvider
from marc_app.ports.storage import StorageBackend

FIELDS = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]

FIELD_LABELS: dict[str, str] = {
    "record_id": "Record ID",
    "title_245_a": "245 $a Title",
    "publication_year_264_c": "264 $c Year (4 digits)",
    "barcode_852_p": "852 $p Barcode (9 digits)",
}


def _parse_tsv_rows(raw_bytes: bytes) -> list[dict[str, str]]:
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    parsed: list[dict[str, str]] = []
    for row in reader:
        parsed.append({k: (row.get(k) or "").strip() for k in FIELDS})
    return parsed


def _serialize_tsv_rows(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: r.get(k, "") for k in FIELDS})
    return buf.getvalue().encode("utf-8")


def _validate_row(row_data: dict[str, str]) -> dict[str, str]:
    """Return a mapping of field_name -> error message for the given record."""
    try:
        MarcDraftRow.model_validate(row_data)
        return {}
    except ValidationError as exc:
        field_errors: dict[str, str] = {}
        for err in exc.errors():
            loc = err.get("loc") or ()
            field_name = str(loc[0]) if loc else "_form"
            if field_name not in field_errors:
                field_errors[field_name] = err["msg"]
        return field_errors


def _validate_all_rows(rows: list[dict[str, str]]) -> dict[int, dict[str, str]]:
    errors_by_row: dict[int, dict[str, str]] = {}
    for idx, row_data in enumerate(rows):
        row_errs = _validate_row(row_data)
        if row_errs:
            errors_by_row[idx] = row_errs
    return errors_by_row


def register_editor_page(
    user_provider: UserProvider,
    storage: StorageBackend,
) -> None:
    help_path = Path(__file__).with_name("help.htm")
    help_html = (
        help_path.read_text(encoding="utf-8")
        if help_path.exists()
        else "<p>Help file not found.</p>"
    )
    escaped_srcdoc = help_html.replace("&", "&amp;").replace('"', "&quot;")

    async def focus_help_for_field(field_name: str, *, open_drawer: bool = False) -> None:
        if open_drawer and not help_drawer.value:
            help_drawer.show()
        await ui.run_javascript(
            f"""
            const frame = document.getElementById("marc-help-frame");
            if (frame && frame.contentWindow) {{
                frame.contentWindow.postMessage(
                    {{ type: "focusField", field: {field_name!r} }},
                    "*"
                );
            }}
            """
        )

    help_drawer = ui.right_drawer(value=False, fixed=False).classes("bg-grey-1 border-l")
    with help_drawer:
        with ui.row().classes("w-full items-center justify-between px-3 pt-2"):
            ui.label("Help").classes("text-subtitle1 text-weight-bold")
            ui.button(icon="close", on_click=help_drawer.toggle).props("flat dense round")
        ui.html(
            f'<iframe id="marc-help-frame" srcdoc="{escaped_srcdoc}" '
            'style="width: 100%; height: calc(100vh - 64px); border: 0;"></iframe>',
            sanitize=False,
        ).classes("w-full")


#     help_path = Path(__file__).with_name("help.htm")
#     help_html = help_path.read_text(encoding="utf-8") if help_path.exists() else "<p>Help file not found.</p>"
#
#     help_drawer = ui.right_drawer(value=False, fixed=False).classes("bg-grey-1 border-l")
#     with help_drawer:
#         with ui.row().classes("w-full items-center justify-between px-3 pt-2"):
#             ui.label("Help").classes("text-subtitle1 text-weight-bold")
#             ui.button(icon="close", on_click=help_drawer.toggle).props("flat dense round")
#         ui.html(
#             f'<iframe srcdoc="{help_html.replace(chr(34), "&quot;")}" '
#             'style="width: 100%; height: calc(100vh - 64px); border: 0;"></iframe>',
#             sanitize=False,
#         ).classes("w-full")

    @ui.page("/editor/{filename}")
    async def editor_page(filename: str) -> None:
        user: UserContext = await user_provider.get_current_user()
        raw = await storage.read_bytes(user, filename)
        rows: list[dict[str, str]] = _parse_tsv_rows(raw)
        if not rows:
            rows.append({k: "" for k in FIELDS})

        current_idx = 0
        current_errors: dict[str, str] = _validate_row(rows[current_idx])
        has_unsaved_changes = False

        async def sync_beforeunload_guard() -> None:
            flag = "true" if has_unsaved_changes else "false"
            await ui.run_javascript(f"window.__marcUnsaved = {flag};")

        await ui.run_javascript(
            """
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
            """
        )

        with ui.dialog() as leave_dialog, ui.card():
            ui.label("Unsaved changes").classes("text-h6")
            ui.label(
                "You have unsaved changes on the current record. Leave anyway?"
            ).classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Stay & Edit", on_click=leave_dialog.close).props("flat")

                async def confirm_leave() -> None:
                    nonlocal has_unsaved_changes
                    has_unsaved_changes = False
                    await sync_beforeunload_guard()
                    leave_dialog.close()
                    ui.navigate.to("/")

                ui.button("Leave Without Saving", on_click=confirm_leave).props("color=negative")

        async def handle_back_click() -> None:
            if has_unsaved_changes:
                leave_dialog.open()
            else:
                ui.navigate.to("/")

        with ui.row().classes("w-full items-center justify-between"):
            ui.label(f"Editing: {filename} ({user.display_name})").classes("text-h6")
            with ui.row().classes("items-center gap-3"):
                save_state_label = ui.label("Saved").classes("text-caption text-positive")
                ui.button("Back to Drafts", on_click=handle_back_click).props("outline")
                ui.button("Help", icon="help_outline", on_click=help_drawer.toggle).props("outline")

        position_label = ui.label().classes("text-subtitle1 text-weight-medium")
        feedback_label = ui.label().classes("text-caption")

        inputs: dict[str, ui.input] = {}
        error_labels: dict[str, ui.label] = {}

        with ui.card().classes("w-full max-w-2xl"):
            for field in FIELDS:
                inp = ui.input(label=FIELD_LABELS[field]).classes("w-full")
                inp.on("focus", lambda _e, f=field: focus_help_for_field(f, open_drawer=True))
                err_lbl = ui.label().classes("text-caption text-negative")
                err_lbl.visible = False
                inputs[field] = inp
                error_labels[field] = err_lbl

        # with ui.card().classes("w-full max-w-2xl"):
        #     for field in FIELDS:
        #         inp = ui.input(label=FIELD_LABELS[field]).classes("w-full")
        #         err_lbl = ui.label().classes("text-caption text-negative")
        #         err_lbl.visible = False
        #         inputs[field] = inp
        #         error_labels[field] = err_lbl

        def load_record_into_form() -> None:
            rec = rows[current_idx]
            position_label.set_text(f"Record {current_idx + 1} of {len(rows)}")
            for field in FIELDS:
                inputs[field].set_value(rec.get(field, ""))

        def refresh_validation_ui() -> None:
            for field in FIELDS:
                msg = current_errors.get(field)
                err_lbl = error_labels[field]
                if msg:
                    err_lbl.set_text(msg)
                    err_lbl.visible = True
                    inputs[field].props("error")
                else:
                    err_lbl.set_text("")
                    err_lbl.visible = False
                    inputs[field].props(remove="error")

            if has_unsaved_changes:
                save_state_label.set_text("Unsaved changes")
                save_state_label.classes(replace="text-caption text-warning text-weight-medium")
            else:
                save_state_label.set_text("All changes saved")
                save_state_label.classes(replace="text-caption text-positive")

            if current_errors:
                feedback_label.set_text(
                    "Current record is incomplete or invalid. Complete or delete it before moving."
                )
                feedback_label.classes(replace="text-caption text-negative text-weight-bold")
            else:
                feedback_label.set_text("Current record is valid.")
                feedback_label.classes(replace="text-caption text-positive")

        def collect_form_into_current_row() -> None:
            rows[current_idx] = {
                field: (str(inputs[field].value or "")).strip() for field in FIELDS
            }

        async def save_all_rows_to_storage(*, notify: bool = False) -> None:
            nonlocal has_unsaved_changes
            payload = _serialize_tsv_rows(rows)
            await storage.write_bytes(
                user=user,
                filename=filename,
                data=payload,
                status=WorkflowStatus.DRAFT,
            )
            has_unsaved_changes = False
            await sync_beforeunload_guard()
            if notify:
                ui.notify(f"Saved {filename}.", type="positive")

        def on_field_input() -> None:
            nonlocal current_errors, has_unsaved_changes
            collect_form_into_current_row()
            current_errors = _validate_row(rows[current_idx])
            has_unsaved_changes = True
            refresh_validation_ui()

        for field in FIELDS:
            inputs[field].on_value_change(lambda _e: on_field_input())

        async def try_navigate_to(target_idx: int) -> None:
            nonlocal current_idx, current_errors
            collect_form_into_current_row()
            current_errors = _validate_row(rows[current_idx])
            refresh_validation_ui()

            if current_errors:
                ui.notify(
                    "Fix or delete the current record before navigating.",
                    type="warning",
                )
                return

            if has_unsaved_changes:
                await save_all_rows_to_storage(notify=False)

            clamped_idx = max(0, min(target_idx, len(rows) - 1))
            current_idx = clamped_idx
            current_errors = _validate_row(rows[current_idx])
            load_record_into_form()
            refresh_validation_ui()

        async def add_new_record() -> None:
            nonlocal current_idx, current_errors, has_unsaved_changes
            collect_form_into_current_row()
            current_errors = _validate_row(rows[current_idx])
            refresh_validation_ui()

            if current_errors:
                ui.notify(
                    "Complete or delete the current record before adding a new one.",
                    type="warning",
                )
                return

            if has_unsaved_changes:
                await save_all_rows_to_storage(notify=False)

            rows.append({k: "" for k in FIELDS})
            current_idx = len(rows) - 1
            has_unsaved_changes = True
            current_errors = _validate_row(rows[current_idx])
            load_record_into_form()
            refresh_validation_ui()
            await sync_beforeunload_guard()

        async def delete_current_record() -> None:
            nonlocal current_idx, current_errors, has_unsaved_changes
            rows.pop(current_idx)
            if not rows:
                rows.append({k: "" for k in FIELDS})
                current_idx = 0
                has_unsaved_changes = True
            else:
                current_idx = min(current_idx, len(rows) - 1)
                # Only persist automatically if all remaining rows are valid
                if not _validate_all_rows(rows):
                    await save_all_rows_to_storage(notify=True)
                else:
                    has_unsaved_changes = True
                    await sync_beforeunload_guard()

            current_errors = _validate_row(rows[current_idx])
            load_record_into_form()
            refresh_validation_ui()

        with ui.row().classes("gap-2 mt-3 flex-wrap"):
            ui.button("First", on_click=lambda: try_navigate_to(0)).props("outline")
            ui.button("Previous", on_click=lambda: try_navigate_to(current_idx - 1)).props(
                "outline"
            )
            ui.button("Next", on_click=lambda: try_navigate_to(current_idx + 1)).props(
                "outline"
            )
            ui.button(
                "Last", on_click=lambda: try_navigate_to(len(rows) - 1)
            ).props("outline")

        with ui.row().classes("gap-2 mt-2 flex-wrap"):
            ui.button("New Record", on_click=add_new_record).props("color=primary")
            ui.button("Delete Record", on_click=delete_current_record).props("color=negative")

        load_record_into_form()
        refresh_validation_ui()
