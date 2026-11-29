from pathlib import Path
import sqlite3

import pytest

from marc_app.adapters.local import LocalFileStorage
from marc_app.domain.models import UserContext, WorkflowStatus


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
