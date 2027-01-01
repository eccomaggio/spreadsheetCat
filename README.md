# MARC21 Cataloguing & Spreadsheet Editor (`ssc-app`)

A NiceGUI web application for loading, validating, batch-editing, and exporting cataloguing spreadsheets (CSV / Excel) and MARC 21 files (`.mrk` / `.mrc` / `.CHU.xlsx`), structured with clean separation between domain models, validation rules, ports, adapters, application logic, and UI pages.

## Architecture

- `ssc_app/domain/` — Pydantic v2 / dataclass models (`models.py`: `PatternSettings`, `SessionConfig`, `UserContext`, `load_user_patterns`, trait specs including `fn_`, `hint_`, and `snippet_` prefixes) and field/record validation rules (`validation.py`: `isbn`, `barcode`, `ou_id`, `year`, `date`, `int`, special field functions).
- `ssc_app/ports/` — Protocol interfaces for authentication (`auth.py` / `UserProvider`), user-scoped workspace storage (`storage.py` / `StorageBackend`), and pluggable record exporters (`exporter.py` / `RecordExporter`, `ExportResult`).
- `ssc_app/adapters/` — Local SQLite/filesystem adapters (`local.py`) and Azure adapters (`azure.py`).
- `ssc_app/application/` — Modular MARC 21 exporter subpackage (`marc21/`: `tables.py`, `normalize.py`, `builders.py`, `writers.py`, `exporter.py` / `MARC21_EXPORTER`, with `marc_21.py` as a backwards-compatible facade), dual-format workspace persistence (`workspace.py`: `.csv` + `.xlsx`), and extensible batch-edit transformations (`batch_edit.py`).
- `ssc_app/io/` — Spreadsheet loading, pattern detection (single and multi-match), and CSV/XLSX serialization (`spreadsheet_loader.py`).
- `ssc_app/pattern_data/` — Built-in read-only (`editable: false`) pattern settings, combo lists, and help HTML files.
- `ssc_app/ui/` — NiceGUI pages & modular UI helpers (with per-user session ownership checks):
  - `home_page.py` (`/`) — User **Workspace** viewer with family grouping, per-group batch selection (download / delete), `.zip` family downloads, sorting (modified date, name, size, type; greatest/smallest first), multi-file upload saved in parallel as `.csv` and `.xlsx` with duplicate auto-renaming, `.mrk`/`.log` preview, pattern auto-detection (with chooser dialog on multiple matches), and blank-pattern session creation.
  - `editor_page.py` (`/editor/session/{session_id}`, supported by `editor_help_drawer.py`, `editor_widgets.py`, and `field_traits.py`) — Record-by-record CSS Grid editor with dependent combo boxes (`parent_<col>`), inline `hint_*` & `snippet_*` input icons (e.g., cursor-position markers, `@@FIXED@@` toggle, donor note dialog), serialized dual-format workspace saves (`.csv` + `.xlsx`), **Compact** mode, resizable **Table View**, MARC 21 / CHU export via `RecordExporter`, and Help/MRK drawer.
  - `batch_edit_page.py` (`/editor/session/{session_id}/batch`) — Editable spreadsheet view with resizable columns, inline column renaming, draggable single-use function chips, reorderable Batch Edit pipeline with Before/After toggle and undo, pattern matching & cell validation, and dual-format (`.csv` + `.xlsx`) workspace save/copy.
  - `ui_editor_page.py` (`/editor/session/{session_id}/ui`) — Visual drag-and-drop pattern layout editor with Holding Area, **To delete** drop zone, Field Inspector (`✎`) with active-trait highlighting, `fn_`/`hint_`/`snippet_` trait editing, conditional MARC mapping (`enable_marc`), per-user pattern storage (`.local_data/patterns/{user_id}/`), and editable pattern deletion.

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
