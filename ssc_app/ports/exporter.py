from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ssc_app.domain.models import PatternSettings, UserContext


@dataclass(frozen=True)
class ExportResult:
    """Generic result returned by any record exporter subcomponent."""

    primary_files: dict[str, Path]
    log_path: Path | None
    warnings: tuple[str, ...] = ()


class RecordExporter(Protocol):
    """Port for pluggable domain-specific record exporters/converters."""

    id: str
    label: str
    target_fields: frozenset[str]

    def export(
        self,
        rows: list[dict[str, str]],
        output_base: Path,
        settings: PatternSettings,
        *,
        user: UserContext | None = None,
    ) -> ExportResult: ...

    def render_preview_html(self, text: str) -> str: ...
