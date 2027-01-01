import asyncio
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4
import zipfile

from nicegui import app, ui
from nicegui.events import MultiUploadEventArguments

from ssc_app.application.marc21 import format_mrk_as_html
from ssc_app.domain.models import (
    AllPatterns,
    FileRecord,
    PatternSettings,
    SessionConfig,
    UserContext,
    load_user_patterns,
)
from ssc_app.io.spreadsheet_loader import (
    detect_matching_pattern_names,
    load_spreadsheet_rows,
    serialize_records_csv_bytes,
    serialize_records_xlsx_bytes,
)
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend


def _unique_workspace_stem(desired_name: str, existing_names: set[str]) -> str:
    base_stem = Path(desired_name).stem or "uploaded"
    if (
        f"{base_stem}.csv" not in existing_names
        and f"{base_stem}.xlsx" not in existing_names
    ):
        return base_stem
    idx = 2
    while (
        f"{base_stem}_{idx}.csv" in existing_names
        or f"{base_stem}_{idx}.xlsx" in existing_names
    ):
        idx += 1
    return f"{base_stem}_{idx}"


_EDITABLE_SPREADSHEET_EXTS = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".xlsm"}
_QUICK_OPEN_EXT_PRIORITY = (".csv", ".tsv", ".txt", ".xlsx", ".xls", ".xlsm")


def _workspace_family_stem(filename: str) -> str:
    if filename.startswith("holdingsupdate-") and filename.endswith(".CHU.xlsx"):
        return filename.removeprefix("holdingsupdate-").removesuffix(".CHU.xlsx")
    if filename.endswith("_deleted.csv"):
        return filename.removesuffix("_deleted.csv")
    return Path(filename).stem


def _is_editable_spreadsheet(filename: str) -> bool:
    if filename.endswith(".CHU.xlsx") or filename.endswith("_deleted.csv"):
        return False
    return Path(filename).suffix.lower() in _EDITABLE_SPREADSHEET_EXTS


def _pick_quick_open_filename(members: Sequence[FileRecord]) -> str | None:
    editable = [rec.filename for rec in members if _is_editable_spreadsheet(rec.filename)]
    for ext in _QUICK_OPEN_EXT_PRIORITY:
        for filename in editable:
            if Path(filename).suffix.lower() == ext:
                return filename
    return None


def _is_previewable_text(filename: str) -> bool:
    return Path(filename).suffix.lower() in {".mrk", ".log"}


def _format_file_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _sort_workspace_files(
    files: list[FileRecord],
    sort_by: str,
    *,
    descending: bool = True,
) -> list[FileRecord]:
    if sort_by == "name":
        return sorted(
            files,
            key=lambda f: f.filename.lower(),
            reverse=descending,
        )
    if sort_by == "size":
        return sorted(
            files,
            key=lambda f: (f.size_bytes, f.filename.lower()),
            reverse=descending,
        )
    if sort_by == "type":
        return sorted(
            files,
            key=lambda f: (Path(f.filename).suffix.lower(), f.filename.lower()),
            reverse=descending,
        )
    return sorted(
        files,
        key=lambda f: (f.updated_at, f.filename.lower()),
        reverse=descending,
    )


def register_home_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns,
    active_sessions: dict[str, SessionConfig],
    user_patterns_root: Path | None = None,
) -> None:
    @ui.page("/")
    async def home_page() -> None:
        user: UserContext = await user_provider.get_current_user()
        user_patterns_dir = (
            user_patterns_root / user.user_id if user_patterns_root is not None else None
        )
        effective_patterns = load_user_patterns(all_patterns, user_patterns_dir)
        pattern_names = list(effective_patterns.keys())
        session_config = SessionConfig(owner_id=user.user_id)

        def _open_editor_with_settings(
            settings: PatternSettings,
            records: list[dict[str, str]],
            source_filename: str,
        ) -> None:
            nonlocal session_config
            session_config = SessionConfig.from_settings(
                settings,
                records=records,
                source_filename=source_filename,
                owner_id=user.user_id,
            )
            session_id = uuid4().hex
            active_sessions[session_id] = session_config
            ui.navigate.to(f"/editor/session/{session_id}")

        pending_upload: tuple[list[dict[str, str]], str] | None = None

        with ui.dialog() as choose_pattern_dialog, ui.card().classes("w-96"):
            ui.label("Multiple Matching Patterns").classes("text-h6")
            choose_pattern_label = ui.label("").classes("text-body2")
            choose_pattern_radio = ui.radio(options=[]).classes("w-full")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=choose_pattern_dialog.close).props("flat")

                def confirm_choose_pattern() -> None:
                    nonlocal pending_upload
                    selected_name = choose_pattern_radio.value
                    if (
                        pending_upload is None
                        or not selected_name
                        or selected_name not in effective_patterns
                    ):
                        choose_pattern_dialog.close()
                        return
                    records, filename = pending_upload
                    pending_upload = None
                    choose_pattern_dialog.close()
                    _open_editor_with_settings(
                        effective_patterns[selected_name], records, filename
                    )

                ui.button("Open", on_click=confirm_choose_pattern).props(
                    "color=primary"
                )

        async def _open_file_bytes(filename: str, data: bytes) -> None:
            nonlocal pending_upload
            try:
                headers, records = load_spreadsheet_rows(filename, data)
            except Exception as exc:
                ui.notify(f"Could not read '{filename}': {exc}", type="negative")
                return

            matches = detect_matching_pattern_names(headers, effective_patterns)
            if len(matches) == 1:
                _open_editor_with_settings(
                    effective_patterns[matches[0]], records, filename
                )
            elif len(matches) > 1:
                pending_upload = (records, filename)
                choose_pattern_label.set_text(
                    f"'{filename}' matches multiple patterns. "
                    "Which pattern would you like to open it with?"
                )
                choose_pattern_radio.set_options(matches)
                choose_pattern_radio.set_value(matches[0])
                choose_pattern_dialog.open()
            else:
                _open_editor_with_settings(
                    PatternSettings.for_unknown_columns(headers),
                    records,
                    filename,
                )

        pending_delete_filenames: list[str] = []

        with ui.dialog() as delete_file_dialog, ui.card().classes("w-96"):
            ui.label("Delete Workspace File(s)").classes("text-h6")
            delete_file_label = ui.label("").classes("text-body2")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=delete_file_dialog.close).props("flat")

                async def confirm_delete_workspace_file() -> None:
                    nonlocal pending_delete_filenames
                    targets = list(pending_delete_filenames)
                    pending_delete_filenames = []
                    delete_file_dialog.close()
                    if not targets:
                        return
                    deleted_count = 0
                    for target in targets:
                        try:
                            await storage.delete_file(user, target)
                            deleted_count += 1
                        except Exception as exc:
                            ui.notify(
                                f"Could not delete '{target}': {exc}", type="negative"
                            )
                    await refresh_workspace_list()
                    if deleted_count == 1:
                        ui.notify(f"Deleted '{targets[0]}' from workspace.", type="info")
                    elif deleted_count > 1:
                        ui.notify(
                            f"Deleted {deleted_count} file(s) from workspace.",
                            type="info",
                        )

                ui.button("Delete", on_click=confirm_delete_workspace_file).props(
                    "color=negative"
                )

        async def handle_multi_upload(event: MultiUploadEventArguments) -> None:
            existing_names = {f.filename for f in await storage.list_files(user)}
            uploaded_names: list[str] = []
            renamed_notes: list[str] = []

            for uploaded_file in event.files:
                raw_name = Path(uploaded_file.name).name or "uploaded.csv"
                try:
                    data = await uploaded_file.read()
                    headers, rows = load_spreadsheet_rows(raw_name, data)
                except Exception as exc:
                    ui.notify(f"Could not read '{raw_name}': {exc}", type="negative")
                    continue

                stem = _unique_workspace_stem(raw_name, existing_names)
                csv_name = f"{stem}.csv"
                xlsx_name = f"{stem}.xlsx"
                try:
                    csv_bytes = serialize_records_csv_bytes(headers, rows)
                    xlsx_bytes = serialize_records_xlsx_bytes(headers, rows)
                    await storage.write_bytes(user, csv_name, csv_bytes)
                    await storage.write_bytes(user, xlsx_name, xlsx_bytes)
                except Exception as exc:
                    ui.notify(
                        f"Could not save '{stem}.csv/.xlsx' to workspace: {exc}",
                        type="negative",
                    )
                    continue

                existing_names.update({csv_name, xlsx_name})
                uploaded_names.extend([csv_name, xlsx_name])
                if stem != Path(raw_name).stem:
                    renamed_notes.append(f"{raw_name} → {csv_name}, {xlsx_name}")

            upload_widget.reset()
            await refresh_workspace_list()

            if uploaded_names:
                msg = f"Uploaded {len(uploaded_names)} file(s) to workspace."
                if renamed_notes:
                    msg += f" Renamed duplicates: {', '.join(renamed_notes)}."
                ui.notify(msg, type="positive")

        with ui.dialog() as preview_dialog, ui.card().classes(
            "w-[760px] max-w-full h-[75vh] flex flex-col"
        ):
            with ui.row().classes("w-full items-center justify-between"):
                preview_title = ui.label("Preview").classes("text-h6")
                ui.button(icon="close", on_click=preview_dialog.close).props(
                    "flat dense round"
                )
            preview_mrk_frame = (
                ui.element("iframe")
                .classes("w-full flex-1 border rounded bg-white")
            )
            with ui.scroll_area().classes(
                "w-full flex-1 border rounded bg-white p-2"
            ) as preview_raw_scroll:
                preview_raw_label = ui.label("").classes("text-xs text-grey-9").style(
                    "white-space: pre-wrap; "
                    "font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;"
                )

        main_container = ui.column().classes("w-full max-w-2xl mx-auto gap-4 mt-6")
        with main_container:
            ui.label(f"Spreadsheet Cataloguing — {user.display_name}").classes("text-h5")

            with ui.card().classes("w-full gap-2"):
                sort_descending = True

                with ui.row().classes("w-full items-center justify-between gap-2 flex-wrap"):
                    ui.label("1. Workspace").classes(
                        "text-subtitle1 text-weight-medium"
                    )
                    with ui.row().classes("items-center gap-1.5"):
                        group_by_family_switch = ui.switch(
                            "Group",
                            value=True,
                            on_change=lambda _e: refresh_workspace_list(),
                        ).props("dense").tooltip("Group related files by base name")
                        sort_by_select = ui.select(
                            options={
                                "modified": "Modified date",
                                "name": "Name",
                                "size": "Size",
                                "type": "Type",
                            },
                            value="modified",
                            label="Sort by",
                            on_change=lambda _e: refresh_workspace_list(),
                        ).props("dense outlined options-dense").classes("w-36")
                        sort_dir_btn = ui.button(
                            # "Greatest first",
                            icon="arrow_downward",
                            on_click=lambda: toggle_sort_direction(),
                        ).props("outline dense size=sm").tooltip(
                            "Toggle greatest/newest vs smallest/oldest first"
                        )
                        ui.button(
                            icon="refresh",
                            on_click=lambda: refresh_workspace_list(),
                        ).props("flat dense round").tooltip("Refresh workspace")

                async def toggle_sort_direction() -> None:
                    nonlocal sort_descending
                    sort_descending = not sort_descending
                    if sort_descending:
                        # sort_dir_btn.set_text("Greatest first")
                        sort_dir_btn.props("icon=arrow_downward")
                    else:
                        # sort_dir_btn.set_text("Smallest first")
                        sort_dir_btn.props("icon=arrow_upward")
                    await refresh_workspace_list()

                workspace_list_col = ui.column().classes("w-full gap-1")

                async def open_workspace_file(filename: str) -> None:
                    try:
                        data = await storage.read_bytes(user, filename)
                    except Exception as exc:
                        ui.notify(
                            f"Could not read '{filename}': {exc}", type="negative"
                        )
                        return
                    await _open_file_bytes(filename, data)

                def prompt_delete_workspace_file(filename: str) -> None:
                    nonlocal pending_delete_filenames
                    pending_delete_filenames = [filename]
                    delete_file_label.set_text(
                        f"Remove '{filename}' from your workspace?"
                    )
                    delete_file_dialog.open()

                def prompt_delete_workspace_files(filenames: list[str]) -> None:
                    nonlocal pending_delete_filenames
                    if not filenames:
                        return
                    pending_delete_filenames = list(filenames)
                    if len(filenames) == 1:
                        delete_file_label.set_text(
                            f"Remove '{filenames[0]}' from your workspace?"
                        )
                    else:
                        delete_file_label.set_text(
                            f"Remove {len(filenames)} selected files from your workspace?"
                        )
                    delete_file_dialog.open()

                async def download_workspace_file(filename: str) -> None:
                    try:
                        data = await storage.read_bytes(user, filename)
                    except Exception as exc:
                        ui.notify(
                            f"Could not read '{filename}': {exc}", type="negative"
                        )
                        return
                    ui.download(data, filename)

                async def download_family_zip(
                    stem: str, members: list[FileRecord]
                ) -> None:
                    buf = BytesIO()
                    try:
                        with zipfile.ZipFile(
                            buf, "w", compression=zipfile.ZIP_DEFLATED
                        ) as zf:
                            for rec in members:
                                data = await storage.read_bytes(user, rec.filename)
                                zf.writestr(rec.filename, data)
                    except Exception as exc:
                        ui.notify(
                            f"Could not create '{stem}.zip': {exc}",
                            type="negative",
                        )
                        return
                    ui.download(buf.getvalue(), f"{stem}.zip")

                async def view_workspace_file(filename: str) -> None:
                    try:
                        data = await storage.read_bytes(user, filename)
                    except Exception as exc:
                        ui.notify(
                            f"Could not read '{filename}': {exc}", type="negative"
                        )
                        return
                    text = data.decode("utf-8", errors="replace")
                    preview_title.set_text(filename)
                    if Path(filename).suffix.lower() == ".mrk":
                        preview_mrk_frame._props["srcdoc"] = format_mrk_as_html(text)
                        preview_mrk_frame.update()
                        preview_mrk_frame.visible = True
                        preview_raw_scroll.visible = False
                    else:
                        preview_raw_label.set_text(text)
                        preview_mrk_frame.visible = False
                        preview_raw_scroll.visible = True
                    preview_dialog.open()

                def _render_file_row(
                    rec: FileRecord,
                    *,
                    on_select: Any = None,
                ) -> ui.checkbox | None:
                    row_cb: ui.checkbox | None = None
                    with ui.row().classes(
                        "w-full items-center justify-between px-2 py-1 "
                        "border rounded bg-grey-1 no-wrap"
                    ):
                        with ui.row().classes("items-center gap-2 min-w-0"):
                            if on_select is not None:
                                row_cb = ui.checkbox(
                                    value=False,
                                    on_change=lambda e, fn=rec.filename: on_select(
                                        fn, bool(e.value)
                                    ),
                                ).props("dense")
                            ui.icon("description", size="xs").classes(
                                "text-blue-grey-6"
                            )
                            ui.label(rec.filename).classes(
                                "text-body2 text-weight-medium truncate"
                            )
                            ui.label(
                                f"{_format_file_size(rec.size_bytes)} · "
                                f"{rec.updated_at.strftime('%Y-%m-%d %H:%M')}"
                            ).classes("text-caption text-grey-6")
                        with ui.row().classes("items-center gap-1 shrink-0"):
                            if _is_editable_spreadsheet(rec.filename):
                                ui.button(
                                    "Open",
                                    on_click=lambda _e, fn=rec.filename: open_workspace_file(
                                        fn
                                    ),
                                ).props("outline dense size=sm color=primary")
                            elif _is_previewable_text(rec.filename):
                                ui.button(
                                    "View",
                                    on_click=lambda _e, fn=rec.filename: view_workspace_file(
                                        fn
                                    ),
                                ).props("outline dense size=sm")
                            if on_select is None:
                                ui.button(
                                    icon="download",
                                    on_click=lambda _e, fn=rec.filename: download_workspace_file(
                                        fn
                                    ),
                                ).props("flat dense round size=sm").tooltip("Download")
                                ui.button(
                                    icon="delete",
                                    on_click=lambda _e, fn=rec.filename: prompt_delete_workspace_file(
                                        fn
                                    ),
                                ).props(
                                    "flat dense round size=sm color=negative"
                                ).tooltip("Delete from workspace")

                        return row_cb

                def _render_family_group(stem: str, members: list[FileRecord]) -> None:
                    selected_names: set[str] = set()
                    row_checkboxes: dict[str, ui.checkbox] = {}
                    syncing_select_all = False

                    with (
                        ui.expansion(value=False)
                        .classes("w-full border rounded bg-white")
                        .props("dense")
                    ) as exp:
                        with exp.add_slot("header"):
                            with ui.row().classes(
                                "w-full items-center justify-between gap-2 no-wrap"
                            ):
                                ui.label(
                                    f"{stem} ({len(members)} file{'s' if len(members) != 1 else ''})"
                                ).classes("text-body2 text-weight-medium")
                                quick_open_target = _pick_quick_open_filename(members)
                                with ui.row().classes("items-center gap-1 shrink-0"):
                                    if quick_open_target is not None:
                                        ui.button(
                                            "Quick open",
                                            icon="open_in_new",
                                            on_click=lambda _e, fn=quick_open_target: open_workspace_file(
                                                fn
                                            ),
                                        ).props(
                                            'outline dense size=sm color=primary onclick="event.stopPropagation()"'
                                        ).tooltip(
                                            f"Open {quick_open_target}"
                                        )
                                    ui.button(
                                        "Download",
                                        icon="folder_zip",
                                        on_click=lambda _e, s=stem, m=list(members): download_family_zip(
                                            s, m
                                        ),
                                    ).props(
                                        'outline dense size=sm onclick="event.stopPropagation()"'
                                    ).tooltip(
                                        "Download family as .zip"
                                    )
                        with ui.column().classes("w-full gap-1 p-1.5"):
                            with ui.row().classes(
                                "w-full items-center justify-between gap-2 px-1 pb-1"
                            ):
                                with ui.row().classes("items-center gap-2"):
                                    select_all_cb = ui.checkbox("Select all").props(
                                        "dense"
                                    )
                                    count_label = ui.label("0 selected").classes(
                                        "text-caption text-grey-7"
                                    )
                                with ui.row().classes("items-center gap-1"):
                                    batch_download_btn = (
                                        ui.button(icon="download")
                                        .props("flat dense round size=sm")
                                        .tooltip("Download selected")
                                    )
                                    batch_delete_btn = (
                                        ui.button(icon="delete")
                                        .props("flat dense round size=sm color=negative")
                                        .tooltip("Delete selected")
                                    )
                                    batch_download_btn.disable()
                                    batch_delete_btn.disable()

                            def _refresh_selection_ui() -> None:
                                count = len(selected_names)
                                count_label.set_text(f"{count} selected")
                                if count > 0:
                                    batch_download_btn.enable()
                                    batch_delete_btn.enable()
                                else:
                                    batch_download_btn.disable()
                                    batch_delete_btn.disable()

                            def _on_row_select(filename: str, checked: bool) -> None:
                                nonlocal syncing_select_all
                                if checked:
                                    selected_names.add(filename)
                                else:
                                    selected_names.discard(filename)
                                if not syncing_select_all:
                                    syncing_select_all = True
                                    try:
                                        select_all_cb.set_value(
                                            len(selected_names) == len(members)
                                        )
                                    finally:
                                        syncing_select_all = False
                                _refresh_selection_ui()

                            def _on_select_all(e: Any) -> None:
                                nonlocal syncing_select_all
                                if syncing_select_all:
                                    return
                                syncing_select_all = True
                                try:
                                    checked = bool(e.value)
                                    for fn, cb in row_checkboxes.items():
                                        cb.set_value(checked)
                                        if checked:
                                            selected_names.add(fn)
                                        else:
                                            selected_names.discard(fn)
                                finally:
                                    syncing_select_all = False
                                _refresh_selection_ui()

                            select_all_cb.on_value_change(_on_select_all)

                            async def _on_batch_download() -> None:
                                chosen = [
                                    rec for rec in members if rec.filename in selected_names
                                ]
                                if not chosen:
                                    return
                                if len(chosen) == 1:
                                    await download_workspace_file(chosen[0].filename)
                                else:
                                    await download_family_zip(stem, chosen)

                            def _on_batch_delete() -> None:
                                chosen = [
                                    rec.filename
                                    for rec in members
                                    if rec.filename in selected_names
                                ]
                                if chosen:
                                    prompt_delete_workspace_files(chosen)

                            batch_download_btn.on_click(_on_batch_download)
                            batch_delete_btn.on_click(_on_batch_delete)

                            for rec in members:
                                cb = _render_file_row(rec, on_select=_on_row_select)
                                if cb is not None:
                                    row_checkboxes[rec.filename] = cb
                async def refresh_workspace_list() -> None:
                    raw_files = await storage.list_files(user)
                    files = _sort_workspace_files(
                        raw_files,
                        str(sort_by_select.value or "modified"),
                        descending=sort_descending,
                    )
                    workspace_list_col.clear()
                    with workspace_list_col:
                        if not files:
                            ui.label(
                                "Your workspace is empty. Upload a file below or create a new one."
                            ).classes("text-caption text-grey-6 py-1")
                        elif group_by_family_switch.value:
                            families: dict[str, list[FileRecord]] = {}
                            for rec in files:
                                stem = _workspace_family_stem(rec.filename)
                                families.setdefault(stem, []).append(rec)
                            for stem, members in families.items():
                                _render_family_group(stem, members)
                        else:
                            for rec in files:
                                _render_file_row(rec)

                ui.separator().classes("my-1")
                ui.label("Upload a file from your computer to your workspace:").classes(
                    "text-caption text-grey-7"
                )
                upload_widget = (
                    ui.upload(
                        label="Upload to Workspace",
                        multiple=True,
                        auto_upload=True,
                        on_multi_upload=handle_multi_upload,
                    )
                    .props('accept=".csv,.tsv,.txt,.xlsx,.xls,.xlsm"')
                    .classes("w-full")
                )

            await refresh_workspace_list()

            with ui.card().classes("w-full gap-2"):
                ui.label("2. Choose a template:").classes(
                    "text-subtitle1 text-weight-medium"
                )
                with ui.row().classes("w-full items-end gap-2 no-wrap"):
                    pattern_select = ui.select(
                        options=pattern_names,
                        label="Pattern",
                        value=pattern_names[0] if pattern_names else None,
                    ).classes("flex-grow")

                    def handle_open_blank_pattern() -> None:
                        nonlocal session_config
                        selected = pattern_select.value
                        if not selected or selected not in effective_patterns:
                            ui.notify("Select a valid pattern.", type="warning")
                            return

                        settings = effective_patterns[selected]
                        blank_record = {col.title: "" for col in settings.gui.columns}
                        session_config = SessionConfig.from_settings(
                            settings,
                            records=[blank_record],
                            owner_id=user.user_id,
                        )
                        session_id = uuid4().hex
                        active_sessions[session_id] = session_config
                        ui.navigate.to(f"/editor/session/{session_id}")

                    ui.button(
                        "Open Blank File With This Template",
                        on_click=handle_open_blank_pattern,
                    ).props("color=primary")

            with ui.card().classes("w-full gap-2"):
                col_count_heading = ui.label().classes(
                    "text-subtitle1 text-weight-medium"
                )
                with ui.row().classes("w-full items-center gap-3 no-wrap"):
                    col_count_slider = (
                        ui.slider(min=1, max=30, step=1, value=1)
                        .props("label")
                        .classes("flex-grow")
                    )
                    col_count_heading.bind_text_from(
                        col_count_slider,
                        "value",
                        backward=lambda v: (
                            f"3. Open a new file with {int(v or 1)} "
                            f"column{'s' if int(v or 1) != 1 else ''}:"
                        ),
                    )

                    def handle_open_new_columns() -> None:
                        nonlocal session_config
                        raw_val = col_count_slider.value
                        if raw_val is None or not (1 <= int(raw_val) <= 30):
                            ui.notify(
                                "Select a number of columns between 1 and 30.",
                                type="warning",
                            )
                            return

                        col_count = int(raw_val)
                        headers = [f"Column {i + 1}" for i in range(col_count)]
                        blank_record = {h: "" for h in headers}
                        settings = PatternSettings.for_unknown_columns(headers)
                        session_config = SessionConfig.from_settings(
                            settings,
                            records=[blank_record],
                            owner_id=user.user_id,
                        )
                        session_id = uuid4().hex
                        active_sessions[session_id] = session_config
                        ui.navigate.to(f"/editor/session/{session_id}")

                    ui.button(
                        "Open",
                        on_click=handle_open_new_columns,
                    ).props("color=primary")

            async def close_app() -> None:
                main_container.clear()
                with main_container:
                    with ui.card().classes("w-full items-center text-center py-12 mt-12"):
                        ui.label(
                            "The spreadsheet cataloguing app has been closed."
                        ).classes("text-h6")
                await asyncio.sleep(0.2)
                app.shutdown()

            with ui.row().classes("w-full justify-end mt-2"):
                ui.button("Close", on_click=close_app).props("color=negative")
