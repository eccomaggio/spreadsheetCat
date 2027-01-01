from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3

import pytest

from ssc_app.adapters.local import LocalFileStorage
from ssc_app.application.workspace import unique_workspace_stem
from ssc_app.domain.models import FileRecord, UserContext, WorkflowStatus
from ssc_app.ui.home_page import (
    _is_editable_spreadsheet,
    _sort_workspace_files,
    _workspace_family_stem,
)


def _count_file_records(db_path: Path, owner_id: str, filename: str) -> int:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*)
            FROM file_records
            WHERE owner_id = ? AND filename = ?
            """,
            (owner_id, filename),
        ).fetchone()
    return int(row[0]) if row else 0


@pytest.mark.asyncio
async def test_delete_file_removes_tsv_and_sqlite_record(tmp_path: Path) -> None:
    root_dir = tmp_path / "storage"
    db_path = tmp_path / "state" / "workflow.sqlite"
    storage = LocalFileStorage(root_dir=root_dir, db_path=db_path)

    user = UserContext(user_id="cat_01", display_name="Cataloguer One")
    other_user = UserContext(user_id="cat_02", display_name="Cataloguer Two")

    target_name = "serials_draft.tsv"
    keep_name = "monographs_draft.tsv"
    sample_tsv = b"record_id\ttitle_245_a\nrec-1\tTest Title\n"

    await storage.write_bytes(
        user=user,
        filename=target_name,
        data=sample_tsv,
        status=WorkflowStatus.DRAFT,
    )
    await storage.write_bytes(
        user=user,
        filename=keep_name,
        data=sample_tsv,
        status=WorkflowStatus.DRAFT,
    )
    await storage.write_bytes(
        user=other_user,
        filename=target_name,
        data=sample_tsv,
        status=WorkflowStatus.DRAFT,
    )

    target_path = root_dir / user.user_id / target_name
    keep_path = root_dir / user.user_id / keep_name
    other_path = root_dir / other_user.user_id / target_name

    assert target_path.exists()
    assert _count_file_records(db_path, user.user_id, target_name) == 1

    await storage.delete_file(user=user, filename=target_name)

    assert not target_path.exists()
    assert _count_file_records(db_path, user.user_id, target_name) == 0
    assert (await storage.list_files(user))[0].filename == keep_name

    # Unrelated draft and another user's same-named draft remain intact
    assert keep_path.exists()
    assert _count_file_records(db_path, user.user_id, keep_name) == 1
    assert other_path.exists()
    assert _count_file_records(db_path, other_user.user_id, target_name) == 1


def test_unique_workspace_filename_auto_renames_duplicates() -> None:
    existing = {"orders.csv", "orders_2.csv"}
    assert unique_workspace_stem("new.csv", existing) == "new"
    assert unique_workspace_stem("orders.csv", existing) == "orders_3"


def test_sort_workspace_files_all_modes_and_directions() -> None:
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    files = [
        FileRecord(
            file_id="1",
            owner_id="u",
            filename="beta.xlsx",
            updated_at=base_time + timedelta(hours=2),
            size_bytes=500,
        ),
        FileRecord(
            file_id="2",
            owner_id="u",
            filename="alpha.tsv",
            updated_at=base_time + timedelta(hours=1),
            size_bytes=2000,
        ),
        FileRecord(
            file_id="3",
            owner_id="u",
            filename="gamma.csv",
            updated_at=base_time + timedelta(hours=3),
            size_bytes=100,
        ),
    ]

    assert [f.filename for f in _sort_workspace_files(files, "modified", descending=True)] == [
        "gamma.csv",
        "beta.xlsx",
        "alpha.tsv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "modified", descending=False)] == [
        "alpha.tsv",
        "beta.xlsx",
        "gamma.csv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "name", descending=False)] == [
        "alpha.tsv",
        "beta.xlsx",
        "gamma.csv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "name", descending=True)] == [
        "gamma.csv",
        "beta.xlsx",
        "alpha.tsv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "size", descending=True)] == [
        "alpha.tsv",
        "beta.xlsx",
        "gamma.csv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "size", descending=False)] == [
        "gamma.csv",
        "beta.xlsx",
        "alpha.tsv",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "type", descending=False)] == [
        "gamma.csv",
        "alpha.tsv",
        "beta.xlsx",
    ]
    assert [f.filename for f in _sort_workspace_files(files, "type", descending=True)] == [
        "beta.xlsx",
        "alpha.tsv",
        "gamma.csv",
    ]


def test_workspace_family_stem_and_editable_checks() -> None:
    assert _workspace_family_stem("artcats.csv") == "artcats"
    assert _workspace_family_stem("artcats.mrk") == "artcats"
    assert _workspace_family_stem("artcats.mrc") == "artcats"
    assert _workspace_family_stem("artcats.log") == "artcats"
    assert _workspace_family_stem("holdingsupdate-artcats.CHU.xlsx") == "artcats"
    assert _workspace_family_stem("artcats_deleted.csv") == "artcats"

    assert _is_editable_spreadsheet("artcats.csv") is True
    assert _is_editable_spreadsheet("artcats.xlsx") is True
    assert _is_editable_spreadsheet("holdingsupdate-artcats.CHU.xlsx") is False
    assert _is_editable_spreadsheet("artcats_deleted.csv") is False
    assert _is_editable_spreadsheet("artcats.mrk") is False
    assert _is_editable_spreadsheet("artcats.mrc") is False
