from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from ssc_app.domain.models import UserContext
from ssc_app.io.spreadsheet_loader import (
    serialize_records_csv_bytes,
    serialize_records_xlsx_bytes,
)
from ssc_app.ports.storage import StorageBackend


def unique_workspace_stem(desired_name: str, existing_names: set[str]) -> str:
    base_stem = Path(desired_name).stem or "uploaded"
    if (
        f"{base_stem}.csv" not in existing_names
        and f"{base_stem}.xlsx" not in existing_names
    ):
        return base_stem
    idx = 2
    while (
        f"{base_stem}_{idx}.csv" in existing_names
        or f"{base_stem}_{idx}.xlsx" in existing_names
    ):
        idx += 1
    return f"{base_stem}_{idx}"


async def save_dataset_dual_format(
    storage: StorageBackend,
    user: UserContext,
    stem: str,
    headers: Sequence[str],
    rows: Sequence[Mapping[str, str]],
) -> tuple[str, str]:
    safe_stem = Path(stem).stem or "records"
    csv_name = f"{safe_stem}.csv"
    xlsx_name = f"{safe_stem}.xlsx"
    csv_bytes = serialize_records_csv_bytes(headers, rows)
    xlsx_bytes = serialize_records_xlsx_bytes(headers, rows)
    await storage.write_bytes(user, csv_name, csv_bytes)
    await storage.write_bytes(user, xlsx_name, xlsx_bytes)
    return csv_name, xlsx_name
