import asyncio
from uuid import uuid4

from nicegui import app, ui
from nicegui.events import UploadEventArguments

from ssc_app.domain.models import AllPatterns, SessionConfig, UserContext
from ssc_app.io.spreadsheet_loader import detect_pattern_name, load_spreadsheet_rows
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend


def register_home_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns,
    active_sessions: dict[str, SessionConfig],
) -> None:
    @ui.page("/")
    async def home_page() -> None:
        user: UserContext = await user_provider.get_current_user()
        pattern_names = list(all_patterns.keys())
        session_config = SessionConfig()

        async def handle_file_upload(event: UploadEventArguments) -> None:
            nonlocal session_config
            try:
                data = await event.file.read()
                headers, records = load_spreadsheet_rows(event.file.name, data)
            except Exception as exc:
                ui.notify(f"Could not read file: {exc}", type="negative")
                return

            pattern_name = detect_pattern_name(headers, all_patterns)
            if pattern_name != "unknown":
                session_config = SessionConfig.from_settings(
                    all_patterns[pattern_name],
                    records=records,
                )
                session_id = uuid4().hex
                active_sessions[session_id] = session_config
                ui.navigate.to(f"/editor/session/{session_id}")
                return

            session_config = SessionConfig(
                pattern_name="unknown",
                settings=None,
                records=records,
            )

            ui.notify(
                f"Loaded {len(session_config.records)} record(s) "
                f"— pattern: {session_config.pattern_name}",
                type="info",
            )

        main_container = ui.column().classes("w-full max-w-2xl mx-auto gap-4 mt-6")
        with main_container:
            ui.label(f"Spreadsheet Cataloguing — {user.display_name}").classes("text-h5")

            with ui.card().classes("w-full gap-2"):
                ui.label("1. Open an existing file").classes(
                    "text-subtitle1 text-weight-medium"
                )
                ui.upload(
                    label="Choose a file",
                    multiple=False,
                    max_files=1,
                    auto_upload=True,
                    on_upload=handle_file_upload,
                ).props('accept=".csv,.tsv,.txt,.xlsx,.xls,.xlsm"').classes("w-full")

            with ui.card().classes("w-full gap-2"):
                ui.label("2. Open a blank file using this pattern:").classes(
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
                        if not selected or selected not in all_patterns:
                            ui.notify("Select a valid pattern.", type="warning")
                            return

                        settings = all_patterns[selected]
                        blank_record = {col.title: "" for col in settings.gui.columns}
                        session_config = SessionConfig.from_settings(
                            settings,
                            records=[blank_record],
                        )
                        ui.notify(
                            f"Created blank record ({len(blank_record)} columns) "
                            f"— pattern: {session_config.pattern_name}",
                            type="positive",
                        )

                    ui.button(
                        "Open Blank File",
                        on_click=handle_open_blank_pattern,
                    ).props("color=primary")

            with ui.card().classes("w-full gap-2"):
                ui.label("3. Open a new file with this many columns:").classes(
                    "text-subtitle1 text-weight-medium"
                )
                with ui.row().classes("w-full items-end gap-2 no-wrap"):
                    col_count_input = ui.number(
                        label="Number of columns (1–30)",
                        value=1,
                        min=1,
                        max=30,
                        step=1,
                        precision=0,
                        format="%.0f",
                    ).classes("flex-grow")

                    def handle_open_new_columns() -> None:
                        nonlocal session_config
                        raw_val = col_count_input.value
                        if raw_val is None or not (1 <= int(raw_val) <= 30):
                            ui.notify(
                                "Enter an integer between 1 and 30.", type="warning"
                            )
                            return

                        col_count = int(raw_val)
                        blank_record = {f"col_{i + 1}": "" for i in range(col_count)}
                        # TODO: populate settings when custom column PatternSettings spec is defined.
                        session_config = SessionConfig(
                            pattern_name="unknown",
                            settings=None,
                            records=[blank_record],
                        )
                        ui.notify(
                            f"Created blank record ({col_count} column(s)) "
                            f"— pattern: {session_config.pattern_name}",
                            type="info",
                        )

                    ui.button(
                        "Open New File",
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
