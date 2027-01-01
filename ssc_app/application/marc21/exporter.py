from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ssc_app.application.marc21.builders import build_marc_records
from ssc_app.application.marc21.normalize import parse_rows_into_records
from ssc_app.application.marc21.writers import (
    format_mrk_as_html,
    write_chu_file,
    write_marc21_files,
)
from ssc_app.domain.models import MARC_INPUT_FIELDS, PatternSettings, UserContext
from ssc_app.ports.exporter import ExportResult


@dataclass(frozen=True)
class MarcExportResult:
    mrk_path: Path
    mrc_path: Path
    chu_path: Path | None
    log_path: Path
    warnings: tuple[str, ...]

    def to_export_result(self) -> ExportResult:
        files: dict[str, Path] = {
            "mrk": self.mrk_path,
            "mrc": self.mrc_path,
        }
        if self.chu_path is not None:
            files["chu"] = self.chu_path
        return ExportResult(
            primary_files=files,
            log_path=self.log_path,
            warnings=self.warnings,
        )


def save_as_marc_files(
    rows_from_gui: list[dict[str, str]],
    file_name_with_path: Path,
    settings: PatternSettings,
    *,
    create_chu_file: bool = True,
    user: UserContext | None = None,
) -> MarcExportResult:
    """
    Saves the record set as .mrk, .mrc, and .log files;
    depending on settings, also creates an excel CHU file
    for once the marc files have been uploaded to ALMA.
    """
    output_base = Path(file_name_with_path)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    records = parse_rows_into_records(rows_from_gui, settings, warnings=warnings)
    marc_records = build_marc_records(
        records, settings.mandatory_marc_fields, warnings=warnings
    )
    mrk_path, mrc_path = write_marc21_files(marc_records, output_base)

    chu_path: Path | None = None
    if create_chu_file:
        chu_path = write_chu_file(
            records,
            output_base,
            initials=user.initials if user is not None else "",
            email=user.email if user is not None else "",
        )

    log_path = output_base.with_suffix(".log")
    log_lines = [
        f"MARC 21 Export Log ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')})",
        f"Records processed: {len(records)}",
        f"Warnings: {len(warnings)}",
        "",
        *(warnings if warnings else ["No warnings."]),
    ]
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    return MarcExportResult(
        mrk_path=mrk_path,
        mrc_path=mrc_path,
        chu_path=chu_path,
        log_path=log_path,
        warnings=tuple(warnings),
    )


class Marc21Exporter:
    """RecordExporter implementation for MARC 21 (.mrk, .mrc, .CHU.xlsx)."""

    id: str = "marc21"
    label: str = "MARC 21"
    target_fields: frozenset[str] = MARC_INPUT_FIELDS

    def export(
        self,
        rows: list[dict[str, str]],
        output_base: Path,
        settings: PatternSettings,
        *,
        create_chu_file: bool = True,
        user: UserContext | None = None,
    ) -> ExportResult:
        return save_as_marc_files(
            rows,
            output_base,
            settings,
            create_chu_file=create_chu_file,
            user=user,
        ).to_export_result()

    def render_preview_html(self, text: str) -> str:
        return format_mrk_as_html(text)


MARC21_EXPORTER = Marc21Exporter()
