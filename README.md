# MARC Cataloging Starter Package

A starter package structure demonstrating how to separate domain models, validation rules,
`UserContext` / `StorageBackend` protocols, local SQLite/filesystem adapters, Azure adapters,
and a NiceGUI `ui.aggrid` editor page.

## Quick Start (Local)

```bash
uv venv
uv pip install -e .
uv run python main.py
```

Then open `http://localhost:8080/editor/sample_draft.tsv`.
