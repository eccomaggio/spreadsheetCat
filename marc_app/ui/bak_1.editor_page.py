import csv
import io

from nicegui import ui
from pydantic import ValidationError

from marc_app.domain.models import UserContext, WorkflowStatus
from marc_app.domain.validation import MarcDraftRow
from marc_app.ports.auth import UserProvider
from marc_app.ports.storage import StorageBackend


def _parse_tsv_rows(raw_bytes: bytes) -> list[dict[str, str]]:
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    fields = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]
    parsed: list[dict[str, str]] = []
    for row in reader:
        parsed.append({k: (row.get(k) or "").strip() for k in fields})
    return parsed


def _serialize_tsv_rows(rows: list[dict[str, str]]) -> bytes:
    fields = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, delimiter="\t", lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: r.get(k, "") for k in fields})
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

        ui.label(f"Editing: {filename} ({user.display_name})").classes("text-h6")
        error_banner = ui.column().classes("w-full gap-1")

        def refresh_error_ui() -> None:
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
            event_args = getattr(e, "args", {}) or {}
            row_index = event_args.get("rowIndex")
            updated_row = event_args.get("data")
            if isinstance(row_index, int) and isinstance(updated_row, dict):
                fields = ["record_id", "title_245_a", "publication_year_264_c", "barcode_852_p"]
                rows[row_index] = {k: str(updated_row.get(k) or "").strip() for k in fields}
                nonlocal errors
                errors = _validate_all_rows(rows)
                refresh_error_ui()

        grid.on("cellValueChanged", on_cell_changed)

        async def add_blank_row() -> None:
            rows.append(
                {
                    "record_id": "",
                    "title_245_a": "",
                    "publication_year_264_c": "",
                    "barcode_852_p": "",
                }
            )
            grid.options["rowData"] = rows
            grid.update()
            nonlocal errors
            errors = _validate_all_rows(rows)
            refresh_error_ui()

        async def save_draft() -> None:
            nonlocal errors
            errors = _validate_all_rows(rows)
            refresh_error_ui()
            if errors:
                ui.notify("Fix validation errors before saving.", type="warning")
                return
            payload = _serialize_tsv_rows(rows)
            await storage.write_bytes(
                user=user,
                filename=filename,
                data=payload,
                status=WorkflowStatus.DRAFT,
            )
            ui.notify(f"Saved {filename} to storage.", type="positive")

        with ui.row().classes("gap-2 mt-2"):
            ui.button("Add Row", on_click=add_blank_row)
            ui.button("Save Draft", on_click=save_draft).props("color=primary")

        refresh_error_ui()
