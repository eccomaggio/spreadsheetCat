from typing import Protocol, runtime_checkable

from marc_app.domain.models import FileRecord, UserContext, WorkflowStatus


@runtime_checkable
class StorageBackend(Protocol):
    async def list_files(self, user: UserContext) -> list[FileRecord]:
        """Return metadata records visible to this user."""
        ...

    async def read_bytes(self, user: UserContext, filename: str) -> bytes:
        """Read a user-scoped draft or converted output file."""
        ...

    async def write_bytes(
        self,
        user: UserContext,
        filename: str,
        data: bytes,
        status: WorkflowStatus = WorkflowStatus.DRAFT,
    ) -> FileRecord:
        """Write file bytes and upsert workflow metadata."""
        ...

    async def set_status(
        self,
        user: UserContext,
        file_id: str,
        status: WorkflowStatus,
    ) -> FileRecord:
        """Transition workflow status (e.g., draft -> pending_review -> approved)."""
        ...

    async def delete_file(self, user: UserContext, filename: str) -> None:
        """Remove a draft file and any associated workflow metadata for the user."""
    ...