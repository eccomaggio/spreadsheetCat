from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class WorkflowStatus(StrEnum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    UPLOADED = "uploaded"


class UserContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: str
    display_name: str
    groups: frozenset[str] = frozenset()

    def can_review(self, reviewer_group: str) -> bool:
        return reviewer_group in self.groups


class FileRecord(BaseModel):
    file_id: str
    owner_id: str
    filename: str
    status: WorkflowStatus = WorkflowStatus.DRAFT
    updated_at: datetime
