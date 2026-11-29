# marc_app/ui/home_page.py
from urllib.parse import quote

from nicegui import ui

from marc_app.domain.models import FileRecord, UserContext
from marc_app.ports.auth import UserProvider
from marc_app.ports.storage import StorageBackend


def register_home_page(
    user_provider: UserProvider,
    storage: StorageBackend,
) -> None:
    @ui.page("/")
    async def home_page() -> None:
        user: UserContext = await user_provider.get_current_user()
        files: list[FileRecord] = await storage.list_files(user)

        ui.label(f"MARC Drafts — {user.display_name}").classes("text-h5")

        if not files:
            ui.label("No draft files found for your account yet.").classes("text-grey-7")
            return

        with ui.column().classes("w-full max-w-4xl gap-2 mt-2"):
            for rec in files:
                safe_segment = quote(rec.filename, safe="")
                with ui.card().classes("w-full"):
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.column().classes("gap-0"):
                            ui.label(rec.filename).classes("text-subtitle1 text-weight-medium")
                            ui.label(
                                f"Status: {rec.status.value} · Updated: {rec.updated_at.isoformat(timespec='seconds')}"
                            ).classes("text-caption text-grey-7")
                        ui.link("Open Editor", f"/editor/{safe_segment}").classes(
                            "text-primary text-weight-medium"
                        )
