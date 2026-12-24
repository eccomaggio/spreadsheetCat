from pathlib import Path

from nicegui import app, ui

from ssc_app.adapters.local import LocalFileStorage, LocalUserProvider
from ssc_app.domain.models import AllPatterns, SessionConfig, UserContext, WorkflowStatus
from ssc_app.ui.editor_page import register_editor_page
from ssc_app.ui.home_page import register_home_page

SAMPLE_TSV = """record_id	title_245_a	publication_year_264_c	barcode_852_p
REC001	The Bodleian manuscript catalogue	1984	000123456
REC002	Early printed books in Oxford	202	000123457
"""


async def bootstrap() -> None:
    data_root = Path("./.local_data")
    db_path = data_root / "catalog_state.sqlite3"
    user = UserContext(
        user_id="local_cataloger",
        display_name="Local Cataloger",
        groups=frozenset({"catalogers"}),
    )
    user_provider = LocalUserProvider(user=user)
    storage = LocalFileStorage(root_dir=data_root / "files", db_path=db_path)
    pattern_data_dir = Path(__file__).resolve().parent / "ssc_app" / "pattern_data"
    all_patterns = AllPatterns.from_directory(pattern_data_dir)
    active_sessions: dict[str, SessionConfig] = {}
    app.add_static_files("/_ssc_help", str(Path(__file__).resolve().parent / "ssc_app" / "ui"))

    existing = await storage.list_files(user)
    if not any(f.filename == "sample_draft.tsv" for f in existing):
        await storage.write_bytes(
            user=user,
            filename="sample_draft.tsv",
            data=SAMPLE_TSV.encode("utf-8"),
            status=WorkflowStatus.DRAFT,
        )

    register_home_page(
        user_provider=user_provider,
        storage=storage,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
    )
    register_editor_page(
        user_provider=user_provider,
        storage=storage,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
    )


if __name__ in {"__main__", "__mp_main__"}:
    import asyncio

    asyncio.run(bootstrap())
    ui.run(title="MARC Draft Editor (Local)", reload=False)
