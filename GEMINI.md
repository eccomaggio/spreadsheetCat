# Project Context: ssc-app

## Overview
- **Purpose:** Starter NiceGUI + Protocol/Adapter package for MARC21 draft editing and Azure migration.
- **Package Root:** `ssc_app/`
- **Python Version:** `>=3.12` (use modern Python 3.12+ typing syntax, e.g., `list[str]`, `X | None`, `type` statements).

## Tech Stack & Dependencies
- **UI Framework:** `nicegui>=2.0.0`
- **Data Validation & Config:** `pydantic>=2.0.0`, `pyyaml>=6.0.4`
- **Spreadsheet I/O:** `openpyxl>=3.1.5` (`.xlsx`), `xlrd>=2.0.2` (legacy `.xls`)
- **Azure & Database (Optional `azure` extra):**
  - `azure-identity>=1.19.0`
  - `azure-storage-blob>=12.24.0`
  - `psycopg[binary,pool]>=3.2.0` (PostgreSQL with async/pool support)
- **Build System:** Hatchling (`hatchling`)

## Architecture & Conventions
- **Protocol / Adapter Pattern:** Keep core MARC21 domain logic and UI decoupled from external storage/database backends (e.g., local vs. Azure Blob Storage / PostgreSQL) via Python `typing.Protocol` interfaces and concrete adapters.
- **Type Safety:** Code must pass strict static type checking with `mypy`. Annotate all function signatures, Pydantic models, and Protocol methods.
- **Async First:** NiceGUI and `psycopg` rely heavily on async execution; keep I/O-bound operations non-blocking.

## Testing & Verification Commands
- **Run Tests:** `pytest` (`pytest-asyncio` is configured with `asyncio_mode = "auto"`, so `@pytest.mark.asyncio` is not required on async test functions).
- **Type Check:** `mypy ssc_app`

## Agent Rules
- Keep changes minimal, modular, and strictly typed.
- Do not introduce new third-party dependencies unless explicitly asked.
- When adding or modifying features, update or add corresponding `pytest` unit tests.
