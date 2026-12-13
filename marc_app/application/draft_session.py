from dataclasses import dataclass
from pydantic import ValidationError
from marc_app.domain.models import UserContext, WorkflowStatus
from marc_app.domain.validation import MarcDraftRow
from marc_app.io.tsv_draft import FIELDS, parse_tsv_rows, serialize_tsv_rows
from marc_app.ports.storage import StorageBackend


def validate_row(row_data: dict[str, str]) -> dict[str, str]:
    try:
        MarcDraftRow.model_validate(row_data)
        return {}
    except ValidationError as exc:
        field_errors: dict[str, str] = {}
        for err in exc.errors():
            loc = err.get("loc") or ()
            field_name = str(loc[0]) if loc else "_form"
            if field_name not in field_errors:
                field_errors[field_name] = err["msg"]
        return field_errors


def validate_all_rows(rows: list[dict[str, str]]) -> dict[int, dict[str, str]]:
    return {
        idx: row_errs
        for idx, row_data in enumerate(rows)
        if (row_errs := validate_row(row_data))
    }


async def update_and_autosave_if_valid(
    self, values: dict[str, str]
) -> tuple[dict[str, str], bool]:
    """Update the current row, save immediately if valid, and return (errors, did_save)."""
    errors = self.update_current_row(values)
    if not errors:
        await self.save_all()
        return {}, True
    return errors, False


@dataclass
class DraftEditorSession:
    user: UserContext
    filename: str
    storage: StorageBackend
    rows: list[dict[str, str]]
    current_idx: int = 0
    has_unsaved_changes: bool = False

    @classmethod
    async def load(
        cls,
        user: UserContext,
        filename: str,
        storage: StorageBackend,
    ) -> "DraftEditorSession":
        raw = await storage.read_bytes(user, filename)
        rows = parse_tsv_rows(raw)
        if not rows:
            # rows = [{k: "" for k in FIELDS}]
            rows = [dict.fromkeys(FIELDS, "")]
        return cls(
            user=user, filename=filename, storage=storage, rows=rows, current_idx=0
        )

    @property
    def current_row(self) -> dict[str, str]:
        return self.rows[self.current_idx]

    @property
    def current_errors(self) -> dict[str, str]:
        return validate_row(self.current_row)

    def update_current_row(self, values: dict[str, str]) -> dict[str, str]:
        self.rows[self.current_idx] = {k: (values.get(k) or "").strip() for k in FIELDS}
        self.has_unsaved_changes = True
        return self.current_errors

    async def save_all(self) -> None:
        payload = serialize_tsv_rows(self.rows)
        await self.storage.write_bytes(
            user=self.user,
            filename=self.filename,
            data=payload,
            status=WorkflowStatus.DRAFT,
        )
        self.has_unsaved_changes = False

    async def navigate_to(self, target_idx: int) -> tuple[bool, str | None]:
        if self.current_errors:
            return False, "Fix or delete the current record before navigating."
        if self.has_unsaved_changes:
            await self.save_all()
        self.current_idx = max(0, min(target_idx, len(self.rows) - 1))
        return True, None

    async def add_record(self) -> tuple[bool, str | None]:
        if self.current_errors:
            return (
                False,
                "Complete or delete the current record before adding a new one.",
            )
        if self.has_unsaved_changes:
            await self.save_all()
        # self.rows.append({k: "" for k in FIELDS})
        self.rows.append(dict.fromkeys(FIELDS, ""))
        self.current_idx = len(self.rows) - 1
        self.has_unsaved_changes = True
        return True, None

    async def delete_current_record(self) -> tuple[bool, str | None]:
      self.rows.pop(self.current_idx)
      if not self.rows:
        # self.rows.append({k: "" for k in FIELDS})
        self.rows.append(dict.fromkeys(FIELDS, ""))
        self.current_idx = 0
        self.has_unsaved_changes = True
        return False, None

      self.current_idx = min(self.current_idx, len(self.rows) - 1)
      if not validate_all_rows(self.rows):
        await self.save_all()
        return True, f"Saved {self.filename}."

      self.has_unsaved_changes = True
      return False, None
