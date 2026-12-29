# MARC21 Cataloguing & Spreadsheet Editor (`ssc-app`)

A NiceGUI web application for loading, validating, batch-editing, and exporting cataloguing spreadsheets (CSV / Excel) and MARC 21 files (`.mrk` / `.mrc`), structured with clean separation between domain models, validation rules, ports, adapters, application logic, and UI pages.

## Architecture

- `ssc_app/domain/` — Pydantic v2 models (`models.py`) and field/record validation rules (`validation.py`).
- `ssc_app/ports/` — Protocol interfaces for authentication (`auth.py` / `UserProvider`) and storage (`storage.py` / `StorageBackend`).
- `ssc_app/adapters/` — Local SQLite/filesystem adapters (`local.py`) and Azure adapters (`azure.py`).
- `ssc_app/application/` — MARC 21 conversion/export (`marc_21.py`) and batch-edit transformations (`batch_edit.py`).
- `ssc_app/io/` — Spreadsheet loading, pattern detection, and CSV/XLSX export (`spreadsheet_loader.py`).
- `ssc_app/ui/` — NiceGUI pages:
  - `home_page.py` (`/`) — File upload, pattern detection, and blank-pattern session creation.
  - `editor_page.py` (`/editor/session/{session_id}`) — Record-by-record CSS Grid editor with **Compact** mode, **Table View**, MARC 21 export, and Help/MRK drawer.
  - `batch_edit_page.py` (`/editor/session/{session_id}/batch`) — Editable spreadsheet view with drag-and-drop batch operations, column management, pattern validation, and undo.
  - `ui_editor_page.py` (`/editor/session/{session_id}/ui`) — Visual pattern layout editor.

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
