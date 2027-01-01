from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal


HintMode = Literal["toggle_prefix", "insert_cursor"]


@dataclass(frozen=True)
class HintSpec:
    key: str
    icon: str
    tooltip: str
    mode: HintMode
    text: str


@dataclass(frozen=True)
class SnippetSpec:
    key: str
    icon: str
    tooltip: str
    handler: str


HINT_SPECS: dict[str, HintSpec] = {
    "hint_item_policy": HintSpec(
        key="hint_item_policy",
        icon="push_pin",
        tooltip="Toggle @@FIXED@@ item policy prefix",
        mode="toggle_prefix",
        text="@@FIXED@@ ",
    ),
    "hint_split_notes": HintSpec(
        key="hint_split_notes",
        icon="call_split",
        tooltip="Insert *//* split marker at cursor",
        mode="insert_cursor",
        text="*//*",
    ),
    "hint_correction": HintSpec(
        key="hint_correction",
        icon="auto_fix_high",
        tooltip="Insert *//*%%CORRECTION%% at cursor",
        mode="insert_cursor",
        text="*//*%%CORRECTION%%",
    ),
}


SNIPPET_SPECS: dict[str, SnippetSpec] = {
    "snippet_donor_note": SnippetSpec(
        key="snippet_donor_note",
        icon="volunteer_activism",
        tooltip="Insert formatted donor note",
        handler="donor_note",
    ),
}


def has_prefix_marker(text: str, marker: str = "@@FIXED@@ ") -> bool:
    needle = marker.strip().lower()
    if not needle:
        return False
    return text.lower().startswith(needle)


def toggle_prefix_marker(text: str, marker: str = "@@FIXED@@ ") -> tuple[str, bool]:
    needle = marker.strip()
    if needle and text.lower().startswith(needle.lower()):
        remainder = text[len(needle) :].removeprefix(" ")
        return remainder, False
    return f"{marker}{text}", True


def insert_at_cursor(
    text: str,
    insertion: str,
    start: int | None = None,
    end: int | None = None,
) -> tuple[str, int]:
    length = len(text)
    sel_start = length if start is None else max(0, min(start, length))
    sel_end = sel_start if end is None else max(sel_start, min(end, length))
    updated = f"{text[:sel_start]}{insertion}{text[sel_end:]}"
    return updated, sel_start + len(insertion)


def _parse_date_value(date_value: str | date | None) -> date:
    if isinstance(date_value, date):
        return date_value
    raw = str(date_value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%b %Y", "%m %Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return date.today()


def format_donor_note(
    sublib: str,
    donor: str,
    date_value: str | date | None = None,
) -> str:
    sublib_clean = sublib.strip()
    donor_clean = donor.strip() or "anonymous"
    parsed_date = _parse_date_value(date_value)
    formatted_date = parsed_date.strftime("%b %Y")
    prefix = f"{sublib_clean} " if sublib_clean else ""
    return f"{prefix}{donor_clean} donation {formatted_date}"


def append_snippet(current_text: str, snippet: str) -> str:
    return f"{current_text}{snippet}"
