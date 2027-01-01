from pathlib import Path

from ssc_app.adapters.local import LocalFileStorage
from ssc_app.application.workspace import save_dataset_dual_format, unique_workspace_stem
from ssc_app.domain.models import UserContext
from ssc_app.io.spreadsheet_loader import load_spreadsheet_rows


def test_unique_workspace_stem_avoids_csv_and_xlsx_collisions() -> None:
    existing = {"records.csv", "other.xlsx", "records_2.xlsx"}
    assert unique_workspace_stem("fresh.txt", existing) == "fresh"
    assert unique_workspace_stem("records.xlsx", existing) == "records_3"
    assert unique_workspace_stem("other.csv", existing) == "other_2"


async def test_save_dataset_dual_format_writes_both_csv_and_xlsx(tmp_path: Path) -> None:
    storage = LocalFileStorage(
        root_dir=tmp_path / "storage",
        db_path=tmp_path / "state" / "workflow.sqlite",
    )
    user = UserContext(user_id="tester", display_name="Tester")
    headers = ["Title", "Barcode"]
    rows = [{"Title": "Book A", "Barcode": "300000001"}]

    csv_name, xlsx_name = await save_dataset_dual_format(
        storage, user, "sample.txt", headers, rows
    )
    assert csv_name == "sample.csv"
    assert xlsx_name == "sample.xlsx"

    csv_headers, csv_rows = load_spreadsheet_rows(
        csv_name, await storage.read_bytes(user, csv_name)
    )
    xlsx_headers, xlsx_rows = load_spreadsheet_rows(
        xlsx_name, await storage.read_bytes(user, xlsx_name)
    )
    assert csv_headers == headers
    assert xlsx_headers == headers
    assert csv_rows == rows
    assert xlsx_rows == rows
