import asyncio

from nicegui import app, ui

from ssc_app.domain.models import AllPatterns, UserContext
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend


def register_home_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns,
) -> None:
    @ui.page("/")
    async def home_page() -> None:
        user: UserContext = await user_provider.get_current_user()
        pattern_names = list(all_patterns.keys())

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
                ).classes("w-full")

            with ui.card().classes("w-full gap-2"):
                ui.label("2. Open a blank file using this pattern:").classes(
                    "text-subtitle1 text-weight-medium"
                )
                ui.select(
                    options=pattern_names,
                    label="Pattern",
                    value=pattern_names[0] if pattern_names else None,
                ).classes("w-full")

            with ui.card().classes("w-full gap-2"):
                ui.label("3. Open a new file with this many columns:").classes(
                    "text-subtitle1 text-weight-medium"
                )
                ui.number(
                    label="Number of columns (1–30)",
                    value=1,
                    min=1,
                    max=30,
                    step=1,
                    precision=0,
                    format="%.0f",
                ).classes("w-full")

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
