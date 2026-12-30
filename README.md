# MARC21 Cataloguing & Spreadsheet Editor (`ssc-app`)

A NiceGUI web application for loading, validating, batch-editing, and exporting cataloguing spreadsheets (CSV / Excel) and MARC 21 files (`.mrk` / `.mrc` / `.CHU.xlsx`), structured with clean separation between domain models, validation rules, ports, adapters, application logic, and UI pages.

## Architecture

- `ssc_app/domain/` — Pydantic v2 / dataclass models (`models.py`: `PatternSettings`, `SessionConfig`, `UserContext`, `load_user_patterns`) and field/record validation rules (`validation.py`: `isbn`, `barcode`, `ou_id`, `year`, `date`, `int`, special field functions).
- `ssc_app/ports/` — Protocol interfaces for authentication (`auth.py` / `UserProvider`) and user-scoped workspace storage (`storage.py` / `StorageBackend`).
- `ssc_app/adapters/` — Local SQLite/filesystem adapters (`local.py`) and Azure adapters (`azure.py`).
- `ssc_app/application/` — MARC 21 conversion/export (`marc_21.py`) and extensible batch-edit transformations (`batch_edit.py`).
- `ssc_app/io/` — Spreadsheet loading, pattern detection (single and multi-match), and CSV/XLSX serialization (`spreadsheet_loader.py`).
- `ssc_app/pattern_data/` — Built-in read-only (`editable: false`) pattern settings, combo lists, and help HTML files.
- `ssc_app/ui/` — NiceGUI pages (with per-user session ownership checks):
  - `home_page.py` (`/`) — User **Workspace** viewer with family grouping, `.zip` family downloads, sorting (modified date, name, size, type; greatest/smallest first), multi-file upload with duplicate auto-renaming, `.mrk`/`.log` preview, pattern auto-detection (with chooser dialog on multiple matches), and blank-pattern session creation.
  - `editor_page.py` (`/editor/session/{session_id}`) — Record-by-record CSS Grid editor with dependent combo boxes (`parent_<col>`), **Compact** mode, resizable **Table View**, MARC 21 / CHU export (persisted via `StorageBackend`), and Help/MRK drawer.
  - `batch_edit_page.py` (`/editor/session/{session_id}/batch`) — Editable spreadsheet view with resizable columns, inline column renaming, draggable single-use function chips, reorderable Batch Edit pipeline with undo, pattern matching & cell validation, and workspace save/copy.
  - `ui_editor_page.py` (`/editor/session/{session_id}/ui`) — Visual drag-and-drop pattern layout editor with Holding Area, **To delete** drop zone, Field Inspector for traits & optional MARC mapping, per-user pattern storage (`.local_data/patterns/{user_id}/`), and editable pattern deletion.

## Quick Start (Local)

```bash
uv sync
uv run python main.py
```

Then open `http://localhost:8080/` in your browser.

## Tests

```bash
uv run pytest
```
