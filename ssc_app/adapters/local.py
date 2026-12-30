import asyncio
from datetime import UTC, datetime
from pathlib import Path
import sqlite3

from ssc_app.domain.models import FileRecord, UserContext, WorkflowStatus


class LocalUserProvider:
    def __init__(self, user: UserContext) -> None:
        self._user = user

    async def get_current_user(self) -> UserContext:
        return self._user


class LocalFileStorage:
    def __init__(self, root_dir: Path, db_path: Path) -> None:
        self._root = root_dir
        self._root.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS file_records (
                    file_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(owner_id, filename)
                )
                """)

    def _user_path(self, user: UserContext, filename: str) -> Path:
        safe_name = Path(filename).name
        if not safe_name or safe_name != filename or safe_name in {".", ".."}:
            raise ValueError(f"Invalid filename: {filename!r}")

        user_dir = (self._root / user.user_id).resolve()
        target = (user_dir / safe_name).resolve()
        if target.parent != user_dir:
            raise ValueError(f"Path escapes user directory: {filename!r}")

        user_dir.mkdir(parents=True, exist_ok=True)
        return target

    def _delete_db_record(self, owner_id: str, filename: str) -> None:
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                DELETE FROM file_records
                WHERE owner_id = ? AND filename = ?
                """,
                (owner_id, filename),
            )

    async def delete_file(self, user: UserContext, filename: str) -> None:
        target = self._user_path(user, filename)
        await asyncio.to_thread(target.unlink, missing_ok=True)
        await asyncio.to_thread(self._delete_db_record, user.user_id, target.name)

    async def list_files(self, user: UserContext) -> list[FileRecord]:
        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute(
                """
                SELECT file_id, owner_id, filename, status, updated_at
                FROM file_records
                WHERE owner_id = ?
                ORDER BY updated_at DESC
                """,
                (user.user_id,),
            ).fetchall()
        records: list[FileRecord] = []
        for r in rows:
            fname = str(r[2])
            try:
                file_path = self._user_path(user, fname)
                size_bytes = file_path.stat().st_size if file_path.exists() else 0
            except ValueError:
                size_bytes = 0
            records.append(
                FileRecord(
                    file_id=r[0],
                    owner_id=r[1],
                    filename=fname,
                    status=WorkflowStatus(r[3]),
                    updated_at=datetime.fromisoformat(r[4]),
                    size_bytes=size_bytes,
                )
            )
        return records

    async def read_bytes(self, user: UserContext, filename: str) -> bytes:
        return self._user_path(user, filename).read_bytes()

    async def write_bytes(
        self,
        user: UserContext,
        filename: str,
        data: bytes,
        status: WorkflowStatus = WorkflowStatus.DRAFT,
    ) -> FileRecord:
        safe_name = Path(filename).name
        target = self._user_path(user, safe_name)
        target.write_bytes(data)

        now = datetime.now(UTC)
        file_id = f"{user.user_id}:{safe_name}"
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                INSERT INTO file_records (file_id, owner_id, filename, status, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, filename) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (file_id, user.user_id, safe_name, status.value, now.isoformat()),
            )
        return FileRecord(
            file_id=file_id,
            owner_id=user.user_id,
            filename=safe_name,
            status=status,
            updated_at=now,
            size_bytes=len(data),
        )

    async def set_status(
        self,
        user: UserContext,
        file_id: str,
        status: WorkflowStatus,
    ) -> FileRecord:
        now = datetime.now(UTC)
        with sqlite3.connect(self._db_path) as conn:
            cur = conn.execute(
                """
                UPDATE file_records
                SET status = ?, updated_at = ?
                WHERE file_id = ? AND owner_id = ?
                RETURNING file_id, owner_id, filename, status, updated_at
                """,
                (status.value, now.isoformat(), file_id, user.user_id),
            )
            row = cur.fetchone()
        if row is None:
            raise KeyError(f"Record {file_id!r} not found for user {user.user_id!r}")
        return FileRecord(
            file_id=row[0],
            owner_id=row[1],
            filename=row[2],
            status=WorkflowStatus(row[3]),
            updated_at=datetime.fromisoformat(row[4]),
        )
