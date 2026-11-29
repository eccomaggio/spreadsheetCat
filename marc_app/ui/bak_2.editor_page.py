import csv
import io
from nicegui import ui
from pydantic import ValidationError
from marc_app.domain.models import UserContext, WorkflowStatus
from marc_app.domain.validation import MarcDraftRow
from marc_app.ports.auth import UserProvider
from marc_app.ports.storage import StorageBackend


FIELDS = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]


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


def _validate_all_rows(rows: list[dict[str, str]]) -> dict[int, list[str]]:
    errors_by_row: dict[int, list[str]] = {}
    for idx, row_data in enumerate(rows):
        try:
            MarcDraftRow.model_validate(row_data)
        except ValidationError as exc:
            msgs = [
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            ]
            errors_by_row[idx] = msgs
    return errors_by_row


def register_editor_page(
    user_provider: UserProvider,
    storage: StorageBackend,
) -> None:
    @ui.page("/editor/{filename}")
    async def editor_page(filename: str) -> None:
        user: UserContext = await user_provider.get_current_user()
        raw = await storage.read_bytes(user, filename)
        rows: list[dict[str, str]] = _parse_tsv_rows(raw)
        errors: dict[int, list[str]] = _validate_all_rows(rows)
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
                "You have unsaved or invalid row edits that will be lost if you leave now."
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

        error_banner = ui.column().classes("w-full gap-1")

        def refresh_status_ui() -> None:
            if has_unsaved_changes:
                save_state_label.set_text("Unsaved changes")
                save_state_label.classes(replace="text-caption text-warning text-weight-medium")
            else:
                save_state_label.set_text("All changes saved")
                save_state_label.classes(replace="text-caption text-positive")

            error_banner.clear()
            with error_banner:
                if not errors:
                    ui.label("All rows valid.").classes("text-positive text-weight-medium")
                else:
                    ui.label(
                        f"Validation issues in {len(errors)} row(s):"
                    ).classes("text-negative text-weight-bold")
                    for row_idx, msgs in sorted(errors.items()):
                        ui.label(
                            f"Row {row_idx + 1}: " + " | ".join(msgs)
                        ).classes("text-negative text-caption")

        async def persist_if_valid(*, notify_on_success: bool) -> bool:
            nonlocal errors, has_unsaved_changes
            errors = _validate_all_rows(rows)
            if errors:
                refresh_status_ui()
                await sync_beforeunload_guard()
                return False

            payload = _serialize_tsv_rows(rows)
            await storage.write_bytes(
                user=user,
                filename=filename,
                data=payload,
                status=WorkflowStatus.DRAFT,
            )
            has_unsaved_changes = False
            refresh_status_ui()
            await sync_beforeunload_guard()
            if notify_on_success:
                ui.notify(f"Saved {filename} to storage.", type="positive")
            return True

        column_defs = [
            {"field": "record_id", "headerName": "Record ID", "editable": True, "flex": 1},
            {"field": "title_245_a", "headerName": "245 $a Title", "editable": True, "flex": 2},
            {
                "field": "publication_year_264_c",
                "headerName": "264 $c Year",
                "editable": True,
                "width": 140,
            },
            {
                "field": "barcode_852_p",
                "headerName": "852 $p Barcode",
                "editable": True,
                "width": 160,
            },
        ]

        grid = ui.aggrid(
            {
                "columnDefs": column_defs,
                "rowData": rows,
                "defaultColDef": {"resizable": True, "sortable": True},
                "stopEditingWhenCellsLoseFocus": True,
            }
        ).classes("w-full h-96")

        async def on_cell_changed(e: object) -> None:
            nonlocal has_unsaved_changes
            event_args = getattr(e, "args", {}) or {}
            row_index = event_args.get("rowIndex")
            updated_row = event_args.get("data")
            if isinstance(row_index, int) and isinstance(updated_row, dict):
                rows[row_index] = {k: str(updated_row.get(k) or "").strip() for k in FIELDS}
                has_unsaved_changes = True
                await persist_if_valid(notify_on_success=False)

        grid.on("cellValueChanged", on_cell_changed)

        async def add_blank_row() -> None:
            nonlocal errors, has_unsaved_changes
            rows.append({k: "" for k in FIELDS})
            grid.options["rowData"] = rows
            grid.update()
            has_unsaved_changes = True
            errors = _validate_all_rows(rows)
            refresh_status_ui()
            await sync_beforeunload_guard()

        async def save_draft_clicked() -> None:
            saved = await persist_if_valid(notify_on_success=True)
            if not saved:
                ui.notify("Fix validation errors before saving.", type="warning")

        with ui.row().classes("gap-2 mt-2"):
            ui.button("Add Row", on_click=add_blank_row)
            ui.button("Save Draft", on_click=save_draft_clicked).props("color=primary")

        refresh_status_ui()