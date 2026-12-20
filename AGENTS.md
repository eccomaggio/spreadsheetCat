# Project Instructions

## Environment & Tooling
- **Package Manager:** Always use `uv` (`uv add <pkg>`, `uv remove <pkg>`, `uv run <script>`). Never use `pip`, `poetry`, or raw `python` commands.
- **Virtual Environment:** Dependencies are installed in `.venv` in the project root.

## NiceGUI 4.x Guidelines
- This project uses **NiceGUI 4.x** (newer than your 2024 training cutoff).
- **Verify signatures before coding:** Before using unfamiliar NiceGUI components, parameters, or `ui.run()` options, inspect the installed source files and docstrings inside `.venv/lib/python*/site-packages/nicegui/` (or run `uv run python -c "import nicegui.ui as ui; help(ui.<component>)"`).
- Never guess deprecated NiceGUI 1.x/2.x arguments when the real 4.x source is available in `.venv`.
- Prefer reactive UI patterns (`@ui.refreshable`, `.bind_value()`, `.bind_text()`) over rebuilding entire pages.

## Coding Style & Workflow
- Keep functions small, readable, and well-typed with standard Python type hints.
- Explain your changes clearly in plain English so I can learn as we build.
