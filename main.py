from pathlib import Path

from nicegui import app, ui

from ssc_app.adapters.local import LocalFileStorage, LocalUserProvider
from ssc_app.domain.models import AllPatterns, SessionConfig, UserContext
from ssc_app.ui.batch_edit_page import register_batch_edit_page
from ssc_app.ui.editor_page import register_editor_page
from ssc_app.ui.home_page import register_home_page
from ssc_app.ui.ui_editor_page import register_ui_editor_page


async def bootstrap() -> None:
    data_root = Path("./.local_data")
    db_path = data_root / "catalog_state.sqlite3"
    user = UserContext(
        user_id="local_cataloger",
        display_name="Local Cataloger",
        initials="PW",
        email="paul.wakelin@bodleian.ox.ac.uk",
        groups=frozenset({"catalogers"}),
    )
    user_provider = LocalUserProvider(user=user)
    storage = LocalFileStorage(root_dir=data_root / "files", db_path=db_path)
    pattern_data_dir = Path(__file__).resolve().parent / "ssc_app" / "pattern_data"
    user_patterns_root = data_root / "patterns"
    all_patterns = AllPatterns.from_directory(pattern_data_dir)
    active_sessions: dict[str, SessionConfig] = {}
    app.add_static_files("/_ssc_help", str(Path(__file__).resolve().parent / "ssc_app" / "ui"))

    register_home_page(
        user_provider=user_provider,
        storage=storage,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
        user_patterns_root=user_patterns_root,
    )
    register_editor_page(
        user_provider=user_provider,
        storage=storage,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
        user_patterns_root=user_patterns_root,
    )
    register_batch_edit_page(
        user_provider=user_provider,
        storage=storage,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
        user_patterns_root=user_patterns_root,
    )
    register_ui_editor_page(
        user_provider=user_provider,
        all_patterns=all_patterns,
        active_sessions=active_sessions,
        pattern_data_dir=pattern_data_dir,
        user_patterns_root=user_patterns_root,
    )


if __name__ in {"__main__", "__mp_main__"}:
    import asyncio

    asyncio.run(bootstrap())
    ui.run(title="MARC Draft Editor (Local)", reload=False)
