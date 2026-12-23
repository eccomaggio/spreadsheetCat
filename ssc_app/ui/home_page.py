from pathlib import PurePosixPath
import re
from urllib.parse import quote

from nicegui import ui

from ssc_app.domain.models import AllPatterns, FileRecord, UserContext, WorkflowStatus
from ssc_app.io.tsv_draft import serialize_tsv_rows
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _normalize_draft_filename(raw_name: str) -> str:
    cleaned = PurePosixPath(raw_name.strip()).name
    cleaned = _SAFE_STEM_RE.sub("_", cleaned).strip("_.")
    if not cleaned:
        return ""
    if cleaned.lower().endswith(".tsv"):
        stem = cleaned[:-4].strip("_.")
        return f"{stem}.tsv" if stem else ""
    return f"{cleaned}.tsv"


def register_home_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns,
) -> None:
    @ui.page("/")
    async def home_page() -> None:
        user: UserContext = await user_provider.get_current_user()
        files: list[FileRecord] = await storage.list_files(user)
        existing_names = {rec.filename for rec in files}
        pending_delete_filename: str | None = None

        ui.label(f"Spreadsheet Drafts — {user.display_name}").classes("text-h5")

        with ui.card().classes("w-full max-w-4xl mt-2"):
            ui.label("Create New Draft").classes("text-subtitle1 text-weight-medium")
            with ui.row().classes("w-full items-end gap-2"):
                filename_input = (
                    ui.input(
                        label="Draft filename",
                        placeholder="e.g. bodleian_serials_2026",
                    )
                    .classes("flex-grow")
                    .props("clearable")
                )

                async def create_draft() -> None:
                    normalized = _normalize_draft_filename(
                        str(filename_input.value or "")
                    )
                    if not normalized:
                        ui.notify("Enter a valid draft filename.", type="warning")
                        return
                    if normalized in existing_names:
                        ui.notify(f"'{normalized}' already exists.", type="warning")
                        return

                    initial_tsv = serialize_tsv_rows([])
                    await storage.write_bytes(
                        user=user,
                        filename=normalized,
                        data=initial_tsv,
                        status=WorkflowStatus.DRAFT,
                    )
                    existing_names.add(normalized)
                    safe_segment = quote(normalized, safe="")
                    ui.navigate.to(f"/editor/{safe_segment}")

                filename_input.on("keydown.enter", lambda _e: create_draft())
                ui.button("Create Draft", on_click=create_draft).props("color=primary")

        list_container = ui.column().classes("w-full max-w-4xl gap-2 mt-2")
        empty_label = ui.label("No draft files found for your account yet.").classes(
            "text-grey-7 mt-2"
        )
        empty_label.visible = False

        with ui.dialog() as delete_dialog, ui.card():
            ui.label("Delete draft file?").classes("text-h6")
            delete_prompt_label = ui.label().classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=delete_dialog.close).props("flat")

                async def confirm_delete() -> None:
                    nonlocal files
                    target = pending_delete_filename
                    if not target:
                        delete_dialog.close()
                        return

                    await storage.delete_file(user=user, filename=target)
                    existing_names.discard(target)
                    files = [rec for rec in files if rec.filename != target]
                    delete_dialog.close()
                    render_file_list()
                    ui.notify(f"Deleted '{target}'.", type="positive")

                ui.button("Delete", on_click=confirm_delete).props("color=negative")

        def open_delete_dialog(target_filename: str) -> None:
            nonlocal pending_delete_filename
            pending_delete_filename = target_filename
            delete_prompt_label.set_text(
                f"Remove '{target_filename}'? This cannot be undone."
            )
            delete_dialog.open()

        def render_file_list() -> None:
            list_container.clear()
            if not files:
                list_container.visible = False
                empty_label.visible = True
                return

            list_container.visible = True
            empty_label.visible = False
            with list_container:
                for rec in files:
                    safe_segment = quote(rec.filename, safe="")
                    with ui.card().classes("w-full"):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(rec.filename).classes(
                                    "text-subtitle1 text-weight-medium"
                                )
                                ui.label(
                                    f"Status: {rec.status.value} · "
                                    f"Updated: {rec.updated_at.isoformat(timespec='seconds')}"
                                ).classes("text-caption text-grey-7")
                            with ui.row().classes("items-center gap-3"):
                                ui.link(
                                    "Open Editor", f"/editor/{safe_segment}"
                                ).classes("text-primary text-weight-medium")
                                ui.button(
                                    "Delete",
                                    icon="delete_outline",
                                    on_click=lambda _e, fn=rec.filename: open_delete_dialog(
                                        fn
                                    ),
                                ).props("flat dense color=negative")

        render_file_list()
