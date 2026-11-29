from datetime import UTC, datetime
from pathlib import Path

from azure.identity.aio import DefaultAzureCredential
from azure.storage.blob.aio import BlobServiceClient
from nicegui import context
from psycopg_pool import AsyncConnectionPool

from marc_app.domain.models import FileRecord, UserContext, WorkflowStatus


class EasyAuthUserProvider:
    async def get_current_user(self) -> UserContext:
        request = context.client.request
        headers = request.headers if request else {}
        user_id = headers.get("x-ms-client-principal-id", "anonymous")
        name = headers.get("x-ms-client-principal-name", user_id)
        return UserContext(user_id=user_id, display_name=name)


class AzureStorageBackend:
    def __init__(
        self,
        account_url: str,
        container_name: str,
        pg_pool: AsyncConnectionPool,
    ) -> None:
        self._account_url = account_url
        self._container = container_name
        self._pg_pool = pg_pool
        self._credential = DefaultAzureCredential()

    def _blob_name(self, user: UserContext, filename: str) -> str:
        safe_name = Path(filename).name
        return f"{user.user_id}/{safe_name}"

    async def write_bytes(
        self,
        user: UserContext,
        filename: str,
        data: bytes,
        status: WorkflowStatus = WorkflowStatus.DRAFT,
    ) -> FileRecord:
        safe_name = Path(filename).name
        blob_path = self._blob_name(user, safe_name)

        async with BlobServiceClient(
            self._account_url, credential=self._credential
        ) as blob_service:
            blob_client = blob_service.get_blob_client(
                container=self._container, blob=blob_path
            )
            await blob_client.upload_blob(data, overwrite=True)

        now = datetime.now(UTC)
        file_id = f"{user.user_id}:{safe_name}"
        async with self._pg_pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    INSERT INTO file_records (file_id, owner_id, filename, status, updated_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (owner_id, filename) DO UPDATE SET
                        status = EXCLUDED.status,
                        updated_at = EXCLUDED.updated_at
                    """,
                    (file_id, user.user_id, safe_name, status.value, now),
                )
        return FileRecord(
            file_id=file_id,
            owner_id=user.user_id,
            filename=safe_name,
            status=status,
            updated_at=now,
        )

    async def read_bytes(self, user: UserContext, filename: str) -> bytes:
        blob_path = self._blob_name(user, filename)
        async with BlobServiceClient(
            self._account_url, credential=self._credential
        ) as blob_service:
            blob_client = blob_service.get_blob_client(
                container=self._container, blob=blob_path
            )
            stream = await blob_client.download_blob()
            return await stream.readall()
