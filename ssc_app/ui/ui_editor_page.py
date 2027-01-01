from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Literal

from nicegui import ui
from nicegui.events import GenericEventArguments

from ssc_app.application.marc21 import MARC21_EXPORTER
from ssc_app.domain.models import (
    FLAG_TRAITS,
    VALIDATION_KINDS,
    AllPatterns,
    Columns,
    GuiSettings,
    PatternSettings,
    SessionConfig,
    ValidationSettings,
    is_known_trait,
    load_user_patterns,
    parse_special_function_spec,
)
from ssc_app.domain.validation import SPECIAL_FIELD_FUNCTIONS
from ssc_app.ports.auth import UserProvider
from ssc_app.ui.field_traits import HINT_SPECS, SNIPPET_SPECS

MIN_GRID_COLUMNS = 1
MAX_GRID_COLUMNS = 12
MAX_GRID_ROWS = 40
_PATTERN_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_VALID_WIDGET_TYPES = ("line", "text", "combo")


@dataclass
class EditableColumn:
    number: int
    name: str
    title: str
    widget_type: str
    start_row: int
    start_col: int
    row_span: int
    col_span: int
    in_holding: bool = False
    in_delete: bool = False
    traits: tuple[str, ...] = ()
    marc_field: str = ""


def validate_new_pattern_name(
    raw_name: str,
    existing_names: Iterable[str],
    pattern_data_dir: Path,
    *,
    allow_overwrite_name: str | None = None,
) -> str | None:
    name = raw_name.strip()
    if not name:
        return "Pattern name is required."
    if name == "unknown":
        return "'unknown' is reserved and cannot be used."
    if not _PATTERN_NAME_RE.fullmatch(name):
        return "Use lowercase letters, numbers, and underscores only (start with a letter)."
    if allow_overwrite_name is not None and name == allow_overwrite_name:
        return None
    if name in set(existing_names):
        return f"Pattern '{name}' already exists; choose a different name."
    if (pattern_data_dir / f"{name}_settings.yaml").exists():
        return f"Settings file '{name}_settings.yaml' already exists; choose a different name."
    return None


def has_grid_overlap(
    items: Sequence[EditableColumn],
    candidate_idx: int,
    start_row: int,
    start_col: int,
    row_span: int,
    col_span: int,
) -> bool:
    r_end = start_row + row_span
    c_end = start_col + col_span
    for idx, other in enumerate(items):
        if idx == candidate_idx or other.in_holding:
            continue
        o_r_end = other.start_row + other.row_span
        o_c_end = other.start_col + other.col_span
        if (
            start_row < o_r_end
            and r_end > other.start_row
            and start_col < o_c_end
            and c_end > other.start_col
        ):
            return True
    return False


def resolve_grid_resize_overlaps(
    items: list[EditableColumn], column_count: int
) -> list[str]:
    """Ensure all placed items fit within column_count without overlaps; move collisions to holding."""
    cols = max(MIN_GRID_COLUMNS, min(MAX_GRID_COLUMNS, column_count))
    occupied: set[tuple[int, int]] = set()
    moved_to_holding: list[str] = []

    for item in items:
        if item.in_holding or item.in_delete:
            continue
        item.col_span = max(1, min(cols, item.col_span))
        item.row_span = max(1, item.row_span)
        if item.start_col + item.col_span > cols or item.start_row + item.row_span > MAX_GRID_ROWS:
            item.in_holding = True
            moved_to_holding.append(item.title or item.name)
            continue

        cells = [
            (r, c)
            for r in range(item.start_row, item.start_row + item.row_span)
            for c in range(item.start_col, item.start_col + item.col_span)
        ]
        if any(cell in occupied for cell in cells):
            item.in_holding = True
            moved_to_holding.append(item.title or item.name)
        else:
            occupied.update(cells)

    return moved_to_holding


def pack_columns_into_grid(items: list[EditableColumn], column_count: int) -> None:
    cols = max(MIN_GRID_COLUMNS, min(MAX_GRID_COLUMNS, column_count))
    occupied: set[tuple[int, int]] = set()
    row = 0
    col = 0

    for item in items:
        if item.in_delete:
            continue
        item.in_holding = False
        item.col_span = max(1, min(cols, item.col_span))
        item.row_span = max(1, item.row_span)

        while True:
            if col + item.col_span > cols:
                row += 1
                col = 0
                continue
            fits = all(
                (r, c) not in occupied
                for r in range(row, row + item.row_span)
                for c in range(col, col + item.col_span)
            )
            if fits:
                break
            col += 1

        item.start_row = row
        item.start_col = col
        for r in range(row, row + item.row_span):
            for c in range(col, col + item.col_span):
                occupied.add((r, c))

        col += item.col_span
        if col >= cols:
            row += 1
            col = 0


def build_pattern_settings_from_drafts(
    pattern_name: str,
    column_count: int,
    items: Sequence[EditableColumn],
    *,
    nav_position: Literal["top", "bottom", "left", "right"] = "bottom",
    help_position: Literal["left", "right", "bottom"] = "right",
    show_table_view: bool = False,
    enable_marc: bool = False,
    mandatory_marc_fields: dict[str, bool] | None = None,
) -> PatternSettings:
    if not (MIN_GRID_COLUMNS <= column_count <= MAX_GRID_COLUMNS):
        raise ValueError(
            f"column_count must be between {MIN_GRID_COLUMNS} and {MAX_GRID_COLUMNS}."
        )
    active_items = [item for item in items if not item.in_delete]
    if not active_items:
        raise ValueError("At least one column is required.")

    holding_items = [
        item.title or item.name for item in active_items if item.in_holding
    ]
    if holding_items:
        raise ValueError(
            "Return all fields from the holding area to the grid before saving: "
            + ", ".join(holding_items)
        )

    seen_names: set[str] = set()
    raw_rows: list[list[object]] = []
    for idx, item in enumerate(active_items):
        clean_name = item.name.strip()
        clean_title = item.title.strip() or clean_name
        if not clean_name:
            raise ValueError(f"Column {idx + 1} must have a non-empty name.")
        if clean_name in seen_names:
            raise ValueError(f"Duplicate column name: {clean_name!r}.")
        seen_names.add(clean_name)

        widget_type = (
            item.widget_type if item.widget_type in _VALID_WIDGET_TYPES else "text"
        )
        col_span = max(1, min(column_count, item.col_span))
        start_col = max(0, min(column_count - col_span, item.start_col))
        start_row = max(0, item.start_row)
        row_span = max(1, item.row_span)

        if has_grid_overlap(active_items, idx, start_row, start_col, row_span, col_span):
            raise ValueError(f"Column {clean_name!r} overlaps another field.")

        clean_marc = item.marc_field.strip()
        if enable_marc and clean_marc != "ignore":
            target_marc = clean_marc or clean_name
            if target_marc not in MARC21_EXPORTER.target_fields:
                raise ValueError(
                    f"Column {clean_name!r} maps to unknown MARC field {target_marc!r}. "
                    "Set a valid MARC mapping or 'ignore'."
                )

        row_entry: list[object] = [
            row_span,
            col_span,
            start_row,
            start_col,
            widget_type,
            clean_name,
            clean_title,
            list(item.traits),
        ]
        if clean_marc:
            row_entry.append(clean_marc)
        raw_rows.append(row_entry)

    columns = Columns(raw_rows)
    gui = GuiSettings(
        column_count=column_count,
        nav_position=nav_position,
        help_position=help_position,
        show_table_view=show_table_view,
        enable_marc=enable_marc,
        columns=columns,
    )
    validation = ValidationSettings.from_columns(columns)
    return PatternSettings(
        name=pattern_name,
        gui=gui,
        validation=validation,
        mandatory_marc_fields=dict(mandatory_marc_fields or {}),
    )


def _suggest_pattern_name(
    base_name: str,
    existing_names: Iterable[str],
    pattern_data_dir: Path,
) -> str:
    existing = set(existing_names)
    stem = "custom_pattern" if base_name == "unknown" else f"{base_name}_custom"
    candidate = stem
    suffix = 2
    while (
        candidate in existing
        or (pattern_data_dir / f"{candidate}_settings.yaml").exists()
    ):
        candidate = f"{stem}_{suffix}"
        suffix += 1
    return candidate


def delete_editable_patterns(
    names: Iterable[str],
    all_patterns: AllPatterns,
    pattern_data_dir: Path,
) -> list[str]:
    deleted: list[str] = []
    for name in names:
        if name not in all_patterns:
            continue
        if not all_patterns[name].editable:
            continue
        for filename in (
            f"{name}_settings.yaml",
            f"{name}_combo.yaml",
            f"{name}_help.html",
        ):
            path = pattern_data_dir / filename
            if path.exists():
                path.unlink()
        for candidate in pattern_data_dir.glob("*_settings.yaml"):
            try:
                loaded = PatternSettings.from_yaml(candidate)
            except Exception:
                continue
            if loaded.name == name and candidate.exists():
                candidate.unlink()
        del all_patterns[name]
        deleted.append(name)
    return deleted


_UI_EDITOR_HEAD_HTML = """
<style>
  .ssc-ui-workspace {
    display: flex;
    gap: 14px;
    align-items: flex-start;
    width: 100%;
  }
  .ssc-grid-scroll {
    flex: 1 1 auto;
    min-width: 0;
    overflow: auto;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    background: #f8fafc;
    padding: 10px;
  }
  .ssc-grid-canvas {
    position: relative;
    display: grid;
    gap: 6px;
    width: 100%;
    min-height: 440px;
    user-select: none;
  }
  .ssc-bg-cell {
    border: 1px dashed #cbd5e1;
    border-radius: 6px;
    background: rgba(255, 255, 255, 0.55);
    min-height: 78px;
    pointer-events: none;
  }
  .ssc-field-card {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 6px 8px 14px 8px;
    background: #ffffff;
    border: 1.5px solid #94a3b8;
    border-radius: 7px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
    min-width: 0;
    min-height: 0;
    z-index: 2;
    transition: box-shadow 120ms ease, border-color 120ms ease;
  }
  .ssc-field-card:hover {
    border-color: #2563eb;
    box-shadow: 0 3px 10px rgba(37, 99, 235, 0.14);
  }
  .ssc-field-card.ssc-dragging {
    opacity: 0.55;
  }
  .ssc-card-grip {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 4px;
    cursor: grab;
    padding-bottom: 2px;
    border-bottom: 1px solid #f1f5f9;
    font-size: 11px;
    color: #64748b;
  }
  .ssc-card-grip:active {
    cursor: grabbing;
  }
  .ssc-inline-input {
    width: 100%;
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    padding: 2px 5px;
    font-size: 12px;
    color: #0f172a;
    background: #f8fafc;
    min-width: 0;
  }
  .ssc-inline-input:focus {
    outline: none;
    border-color: #2563eb;
    background: #ffffff;
  }
  .ssc-inline-title {
    font-weight: 600;
  }
  .ssc-inline-row {
    display: flex;
    gap: 4px;
    align-items: center;
  }
  .ssc-inline-select {
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    padding: 2px 4px;
    font-size: 11px;
    background: #f8fafc;
    color: #334155;
  }
  .ssc-resize-handle {
    position: absolute;
    right: 3px;
    bottom: 3px;
    width: 14px;
    height: 14px;
    cursor: nwse-resize;
    border-right: 2.5px solid #64748b;
    border-bottom: 2.5px solid #64748b;
    border-radius: 0 0 3px 0;
    opacity: 0.7;
  }
  .ssc-resize-handle:hover {
    border-color: #2563eb;
    opacity: 1;
  }
  .ssc-ghost {
    border-radius: 7px;
    pointer-events: none;
    z-index: 1;
  }
  .ssc-ghost-valid {
    background: rgba(37, 99, 235, 0.14);
    border: 2px dashed #2563eb;
  }
  .ssc-ghost-invalid {
    background: rgba(220, 38, 38, 0.14);
    border: 2px dashed #dc2626;
  }
  .ssc-side-stack {
    width: 280px;
    flex: 0 0 280px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .ssc-holding-zone {
    width: 100%;
    min-height: 260px;
    border: 2px dashed #cbd5e1;
    border-radius: 8px;
    background: #f1f5f9;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .ssc-holding-zone.ssc-holding-over {
    border-color: #2563eb;
    background: #eff6ff;
  }
  .ssc-delete-zone {
    width: 100%;
    min-height: 160px;
    border: 2px dashed #fca5a5;
    border-radius: 8px;
    background: #fef2f2;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .ssc-delete-zone.ssc-delete-over {
    border-color: #dc2626;
    background: #fee2e2;
  }
  .ssc-holding-title {
    font-size: 13px;
    font-weight: 700;
    color: #334155;
  }
  .ssc-holding-sub {
    font-size: 11px;
    color: #64748b;
    margin-bottom: 4px;
  }
  .ssc-hold-btn {
    border: 1px solid #cbd5e1;
    background: #ffffff;
    border-radius: 4px;
    padding: 0 5px;
    font-size: 10px;
    cursor: pointer;
    color: #475569;
  }
  .ssc-hold-btn:hover {
    border-color: #2563eb;
    color: #2563eb;
  }
  .ssc-del-btn {
    border: 1px solid #fecaca;
    background: #ffffff;
    border-radius: 4px;
    padding: 0 5px;
    font-size: 10px;
    cursor: pointer;
    color: #dc2626;
  }
  .ssc-del-btn:hover {
    background: #fef2f2;
    border-color: #dc2626;
  }
  .ssc-card-meta {
    font-size: 10px;
    color: #475569;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .ssc-card-meta-warn {
    color: #b45309;
    font-weight: 600;
  }
  .ssc-holding-stub {
    padding: 6px 8px;
    background: #ffffff;
    border: 1.5px solid #94a3b8;
    border-radius: 6px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
  }
  .ssc-holding-stub-title {
    font-size: 12px;
    font-weight: 600;
    color: #0f172a;
  }
  .ssc-holding-stub-name {
    font-size: 11px;
    color: #64748b;
  }
  .ssc-holding-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .ssc-add-btn {
    border: 1px solid #2563eb;
    background: #ffffff;
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    color: #2563eb;
  }
  .ssc-add-btn:hover {
    background: #eff6ff;
  }
  .ssc-drag-floating {
    position: fixed;
    pointer-events: none;
    z-index: 9999;
    opacity: 0.9;
    box-shadow: 0 10px 25px rgba(15, 23, 42, 0.22);
    transform: rotate(1deg);
  }
</style>
<script>
(function() {
  if (window.__sscUiEditorInit) return;
  window.__sscUiEditorInit = true;

  let state = { cols: 4, maxRows: 40, items: [] };
  let dragState = null;

  function visibleRowCount() {
    let maxRow = 5;
    for (const it of state.items) {
      if (!it.in_holding && !it.in_delete) {
        maxRow = Math.max(maxRow, it.start_row + it.row_span + 2);
      }
    }
    return Math.min(state.maxRows, Math.max(6, maxRow));
  }

  function hasOverlap(idx, sr, sc, rs, cs) {
    const rEnd = sr + rs;
    const cEnd = sc + cs;
    for (let i = 0; i < state.items.length; i++) {
      if (i === idx) continue;
      const o = state.items[i];
      if (o.in_holding || o.in_delete) continue;
      if (sr < o.start_row + o.row_span && rEnd > o.start_row &&
          sc < o.start_col + o.col_span && cEnd > o.start_col) {
        return true;
      }
    }
    return false;
  }

  function isValidPlacement(idx, sr, sc, rs, cs) {
    if (sr < 0 || sc < 0 || rs < 1 || cs < 1) return false;
    if (sc + cs > state.cols) return false;
    if (sr + rs > state.maxRows) return false;
    return !hasOverlap(idx, sr, sc, rs, cs);
  }

  function emitState() {
    const host = document.getElementById("ssc-ui-editor-host");
    if (!host) return;
    host.dispatchEvent(new CustomEvent("gridchange", {
      detail: { items: state.items }
    }));
  }

  function slugifyTitleToName(title) {
    return String(title || "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/_+/g, "_")
      .replace(/^_+|_+$/g, "");
  }

  function escHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function buildCard(item, idx, isHolding) {
    const card = document.createElement("div");
    card.className = isHolding ? "ssc-field-card ssc-holding-stub" : "ssc-field-card";
    card.dataset.idx = String(idx);
    if (!isHolding) {
      card.style.gridRow = `${item.start_row + 1} / span ${item.row_span}`;
      card.style.gridColumn = `${item.start_col + 1} / span ${item.col_span}`;
    }

    const grip = document.createElement("div");
    grip.className = "ssc-card-grip";
    const meta = document.createElement("span");
    meta.textContent = isHolding
      ? `:: #${idx + 1}`
      : `:: #${idx + 1} · r${item.start_row},c${item.start_col} (${item.col_span}x${item.row_span})`;
    grip.appendChild(meta);

    const gripActions = document.createElement("div");
    gripActions.style.display = "flex";
    gripActions.style.gap = "4px";

    if (!isHolding) {
      const holdBtn = document.createElement("button");
      holdBtn.type = "button";
      holdBtn.className = "ssc-hold-btn";
      holdBtn.title = "Move to holding area";
      holdBtn.textContent = "→";
      holdBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
      holdBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        item.in_holding = true;
        item.in_delete = false;
        render();
        emitState();
      });
      gripActions.appendChild(holdBtn);
    }

    grip.appendChild(gripActions);
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      startDrag(e, idx, "move", card);
    });
    card.appendChild(grip);

    if (isHolding) {
      const stubTitle = document.createElement("div");
      stubTitle.className = "ssc-holding-stub-title";
      stubTitle.textContent = item.title || "(untitled)";
      card.appendChild(stubTitle);

      const stubName = document.createElement("div");
      stubName.className = "ssc-holding-stub-name";
      stubName.textContent = item.name || "(no name)";
      card.appendChild(stubName);
      return card;
    }

    const titleInput = document.createElement("input");
    titleInput.type = "text";
    titleInput.className = "ssc-inline-input ssc-inline-title";
    titleInput.value = item.title;
    titleInput.placeholder = "Display title";
    card.appendChild(titleInput);

    const row2 = document.createElement("div");
    row2.className = "ssc-inline-row";

    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.className = "ssc-inline-input";
    nameInput.value = item.name;
    nameInput.placeholder = "internal_name";

    titleInput.addEventListener("input", (e) => {
      item.title = e.target.value;
      if (!item._nameCustom) {
        const derived = slugifyTitleToName(item.title);
        if (derived) {
          item.name = derived;
          nameInput.value = derived;
        }
      }
      emitState();
    });

    nameInput.addEventListener("input", (e) => {
      item.name = e.target.value;
      item._nameCustom = e.target.value.trim().length > 0;
      emitState();
    });
    row2.appendChild(nameInput);

    const typeSelect = document.createElement("select");
    typeSelect.className = "ssc-inline-select";
    for (const wt of ["line", "text", "combo"]) {
      const opt = document.createElement("option");
      opt.value = wt;
      opt.textContent = wt;
      if (item.widget_type === wt) opt.selected = true;
      typeSelect.appendChild(opt);
    }
    typeSelect.addEventListener("change", (e) => {
      item.widget_type = e.target.value;
      emitState();
    });
    row2.appendChild(typeSelect);
    card.appendChild(row2);

    const traits = Array.isArray(item.traits) ? item.traits : [];
    const marcField = item.marc_field || "";
    const parts = [];
    if (traits.length) parts.push(traits.join(", "));
    let marcInvalid = false;
    if (state.enableMarc) {
      const effectiveMarc = marcField || item.name || "";
      if (effectiveMarc !== "ignore" && !(state.validMarcFields || []).includes(effectiveMarc)) {
        marcInvalid = true;
        parts.push(`MARC: ${effectiveMarc} (invalid)`);
      } else {
        parts.push(`MARC: ${effectiveMarc}`);
      }
    } else if (marcField) {
      parts.push(`MARC: ${marcField}`);
    }
    const metaRow = document.createElement("div");
    metaRow.style.display = "flex";
    metaRow.style.alignItems = "center";
    metaRow.style.gap = "4px";
    metaRow.style.minWidth = "0";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "ssc-hold-btn";
    editBtn.textContent = "✎";
    editBtn.title = "Edit traits & MARC mapping";
    editBtn.style.flexShrink = "0";
    editBtn.addEventListener("pointerdown", (e) => e.stopPropagation());
    editBtn.addEventListener("mousedown", (e) => e.stopPropagation());
    editBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (typeof emitEvent === "function") {
        emitEvent("ssc_edit_field", { index: idx, items: state.items });
      } else {
        const host = document.getElementById("ssc-ui-editor-host");
        if (host) {
          host.dispatchEvent(
            new CustomEvent("editfield", {
              detail: { index: idx, items: state.items },
            })
          );
        }
      }
    });
    metaRow.appendChild(editBtn);

    if (parts.length) {
      const meta = document.createElement("div");
      meta.className = marcInvalid ? "ssc-card-meta ssc-card-meta-warn" : "ssc-card-meta";
      meta.style.flex = "1 1 auto";
      meta.style.minWidth = "0";
      meta.textContent = parts.join(" | ");
      meta.title = parts.join(" | ");
      metaRow.appendChild(meta);
    }
    card.appendChild(metaRow);

    if (!isHolding) {
      const handle = document.createElement("div");
      handle.className = "ssc-resize-handle";
      handle.title = "Drag to resize";
      handle.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        e.stopPropagation();
        startDrag(e, idx, "resize", card);
      });
      card.appendChild(handle);
    }

    return card;
  }

  function cellFromPoint(clientX, clientY) {
    const canvas = document.getElementById("ssc-grid-canvas");
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    if (clientX < rect.left || clientX > rect.right || clientY < rect.top || clientY > rect.bottom) {
      return null;
    }
    const rows = visibleRowCount();
    const colW = rect.width / state.cols;
    const rowH = rect.height / rows;
    const col = Math.max(0, Math.min(state.cols - 1, Math.floor((clientX - rect.left) / colW)));
    const row = Math.max(0, Math.min(state.maxRows - 1, Math.floor((clientY - rect.top) / rowH)));
    return { row, col, colW, rowH };
  }

  function isOverHolding(clientX, clientY) {
    const hold = document.getElementById("ssc-holding-zone");
    if (!hold) return false;
    const r = hold.getBoundingClientRect();
    return clientX >= r.left && clientX <= r.right && clientY >= r.top && clientY <= r.bottom;
  }

  function isOverDelete(clientX, clientY) {
    const del = document.getElementById("ssc-delete-zone");
    if (!del) return false;
    const r = del.getBoundingClientRect();
    return clientX >= r.left && clientX <= r.right && clientY >= r.top && clientY <= r.bottom;
  }

  function updateGhost(sr, sc, rs, cs, valid) {
    const ghost = document.getElementById("ssc-grid-ghost");
    if (!ghost) return;
    if (sr === null) {
      ghost.style.display = "none";
      return;
    }
    ghost.style.display = "block";
    ghost.style.gridRow = `${sr + 1} / span ${rs}`;
    ghost.style.gridColumn = `${sc + 1} / span ${cs}`;
    ghost.className = "ssc-ghost " + (valid ? "ssc-ghost-valid" : "ssc-ghost-invalid");
  }

  function startDrag(e, idx, mode, cardEl) {
    const item = state.items[idx];
    const rect = cardEl.getBoundingClientRect();
    cardEl.classList.add("ssc-dragging");

    let floatingEl = null;
    if (mode === "move") {
      floatingEl = cardEl.cloneNode(true);
      floatingEl.classList.remove("ssc-dragging");
      floatingEl.classList.add("ssc-drag-floating");
      floatingEl.style.width = `${rect.width}px`;
      floatingEl.style.left = `${rect.left}px`;
      floatingEl.style.top = `${rect.top}px`;
      document.body.appendChild(floatingEl);
    }

    dragState = {
      idx,
      mode,
      startX: e.clientX,
      startY: e.clientY,
      offsetX: e.clientX - rect.left,
      offsetY: e.clientY - rect.top,
      floatingEl,
      origRow: item.start_row,
      origCol: item.start_col,
      origRowSpan: item.row_span,
      origColSpan: item.col_span,
      origHolding: item.in_holding,
      origDelete: item.in_delete,
      targetRow: item.start_row,
      targetCol: item.start_col,
      targetRowSpan: item.row_span,
      targetColSpan: item.col_span,
      targetHolding: item.in_holding,
      targetDelete: item.in_delete,
      valid: true,
    };
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
  }

  function onPointerMove(e) {
    if (!dragState) return;
    const item = state.items[dragState.idx];
    const holdEl = document.getElementById("ssc-holding-zone");
    const delEl = document.getElementById("ssc-delete-zone");

    if (dragState.floatingEl) {
      dragState.floatingEl.style.left = `${e.clientX - dragState.offsetX}px`;
      dragState.floatingEl.style.top = `${e.clientY - dragState.offsetY}px`;
    }

    if (dragState.mode === "move") {
      if (isOverHolding(e.clientX, e.clientY)) {
        dragState.targetHolding = true;
        dragState.targetDelete = false;
        dragState.valid = true;
        if (holdEl) holdEl.classList.add("ssc-holding-over");
        if (delEl) delEl.classList.remove("ssc-delete-over");
        updateGhost(null);
        return;
      }
      if (isOverDelete(e.clientX, e.clientY)) {
        dragState.targetHolding = false;
        dragState.targetDelete = true;
        dragState.valid = true;
        if (holdEl) holdEl.classList.remove("ssc-holding-over");
        if (delEl) delEl.classList.add("ssc-delete-over");
        updateGhost(null);
        return;
      }
      if (holdEl) holdEl.classList.remove("ssc-holding-over");
      if (delEl) delEl.classList.remove("ssc-delete-over");
      const cell = cellFromPoint(e.clientX, e.clientY);
      if (!cell) {
        dragState.valid = false;
        updateGhost(null);
        return;
      }
      dragState.targetHolding = false;
      dragState.targetDelete = false;
      const cs = Math.min(item.col_span, state.cols);
      const sc = Math.max(0, Math.min(state.cols - cs, cell.col));
      const sr = cell.row;
      const valid = isValidPlacement(dragState.idx, sr, sc, item.row_span, cs);
      dragState.targetRow = sr;
      dragState.targetCol = sc;
      dragState.targetRowSpan = item.row_span;
      dragState.targetColSpan = cs;
      dragState.valid = valid;
      updateGhost(sr, sc, item.row_span, cs, valid);
    } else if (dragState.mode === "resize") {
      const cell = cellFromPoint(e.clientX, e.clientY);
      if (!cell) return;
      const newCs = Math.max(1, Math.min(state.cols - item.start_col, cell.col - item.start_col + 1));
      const newRs = Math.max(1, Math.min(state.maxRows - item.start_row, cell.row - item.start_row + 1));
      dragState.targetRow = item.start_row;
      dragState.targetCol = item.start_col;
      dragState.targetRowSpan = newRs;
      dragState.targetColSpan = newCs;
      dragState.valid = true;
      updateGhost(item.start_row, item.start_col, newRs, newCs, true);
    }
  }

  function onPointerUp() {
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("pointerup", onPointerUp);
    const holdEl = document.getElementById("ssc-holding-zone");
    const delEl = document.getElementById("ssc-delete-zone");
    if (holdEl) holdEl.classList.remove("ssc-holding-over");
    if (delEl) delEl.classList.remove("ssc-delete-over");
    updateGhost(null);

    if (!dragState) return;
    if (dragState.floatingEl && dragState.floatingEl.parentNode) {
      dragState.floatingEl.parentNode.removeChild(dragState.floatingEl);
    }
    const item = state.items[dragState.idx];
    if (dragState.valid) {
      item.in_holding = dragState.targetHolding;
      item.in_delete = dragState.targetDelete;
      if (!item.in_holding && !item.in_delete) {
        item.start_row = dragState.targetRow;
        item.start_col = dragState.targetCol;
        item.row_span = dragState.targetRowSpan;
        item.col_span = dragState.targetColSpan;

        if (dragState.mode === "resize") {
          const rEnd = item.start_row + item.row_span;
          const cEnd = item.start_col + item.col_span;
          for (let i = 0; i < state.items.length; i++) {
            if (i === dragState.idx) continue;
            const other = state.items[i];
            if (other.in_holding || other.in_delete) continue;
            if (
              item.start_row < other.start_row + other.row_span &&
              rEnd > other.start_row &&
              item.start_col < other.start_col + other.col_span &&
              cEnd > other.start_col
            ) {
              other.in_holding = true;
            }
          }
        }
      }
      emitState();
    }
    dragState = null;
    render();
  }

  function render() {
    const host = document.getElementById("ssc-ui-editor-host");
    if (!host) return;
    host.innerHTML = "";

    const workspace = document.createElement("div");
    workspace.className = "ssc-ui-workspace";

    const scroll = document.createElement("div");
    scroll.className = "ssc-grid-scroll";

    const rows = visibleRowCount();
    const canvas = document.createElement("div");
    canvas.id = "ssc-grid-canvas";
    canvas.className = "ssc-grid-canvas";
    canvas.style.gridTemplateColumns = `repeat(${state.cols}, minmax(120px, 1fr))`;
    canvas.style.gridTemplateRows = `repeat(${rows}, minmax(78px, auto))`;

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < state.cols; c++) {
        const bg = document.createElement("div");
        bg.className = "ssc-bg-cell";
        bg.style.gridRow = String(r + 1);
        bg.style.gridColumn = String(c + 1);
        canvas.appendChild(bg);
      }
    }

    const ghost = document.createElement("div");
    ghost.id = "ssc-grid-ghost";
    ghost.className = "ssc-ghost";
    ghost.style.display = "none";
    canvas.appendChild(ghost);

    state.items.forEach((item, idx) => {
      if (!item.in_holding && !item.in_delete) {
        canvas.appendChild(buildCard(item, idx, false));
      }
    });

    scroll.appendChild(canvas);
    workspace.appendChild(scroll);

    const sideStack = document.createElement("div");
    sideStack.className = "ssc-side-stack";

    const holding = document.createElement("div");
    holding.id = "ssc-holding-zone";
    holding.className = "ssc-holding-zone";

    const hHeader = document.createElement("div");
    hHeader.className = "ssc-holding-header";
    const hTitle = document.createElement("div");
    hTitle.className = "ssc-holding-title";
    const holdingCount = state.items.filter((it) => it.in_holding).length;
    hTitle.textContent = `Holding Area (${holdingCount})`;
    hHeader.appendChild(hTitle);

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "ssc-add-btn";
    addBtn.textContent = "+ Add Field";
    addBtn.addEventListener("click", () => {
      const existingNames = new Set(state.items.map((it) => String(it.name || "").trim()));
      let idx = state.items.length + 1;
      while (existingNames.has(`col_${idx}`)) {
        idx += 1;
      }
      state.items.push({
        number: state.items.length,
        name: `col_${idx}`,
        title: `Column ${idx}`,
        widget_type: "text",
        start_row: 0,
        start_col: 0,
        row_span: 1,
        col_span: 1,
        in_holding: true,
      });
      render();
      emitState();
    });
    hHeader.appendChild(addBtn);
    holding.appendChild(hHeader);

    const hSub = document.createElement("div");
    hSub.className = "ssc-holding-sub";
    hSub.textContent = "Drag fields here temporarily while rearranging. All fields must be returned before saving.";
    holding.appendChild(hSub);

    state.items.forEach((item, idx) => {
      if (item.in_holding) {
        holding.appendChild(buildCard(item, idx, true));
      }
    });

    sideStack.appendChild(holding);

    const deleteZone = document.createElement("div");
    deleteZone.id = "ssc-delete-zone";
    deleteZone.className = "ssc-delete-zone";

    const dTitle = document.createElement("div");
    dTitle.className = "ssc-holding-title";
    const deleteCount = state.items.filter((it) => it.in_delete).length;
    dTitle.textContent = `To delete (${deleteCount})`;
    dTitle.style.color = "#991b1b";
    deleteZone.appendChild(dTitle);

    const dSub = document.createElement("div");
    dSub.className = "ssc-holding-sub";
    dSub.textContent = "Drag fields here to delete on save.";
    deleteZone.appendChild(dSub);

    state.items.forEach((item, idx) => {
      if (item.in_delete) {
        deleteZone.appendChild(buildCard(item, idx, true));
      }
    });

    sideStack.appendChild(deleteZone);
    workspace.appendChild(sideStack);
    host.appendChild(workspace);
  }

  window.__sscUiEditorRender = function(nextState) {
    state = nextState;
    render();
  };

  window.__sscGetUiState = function() {
    return state;
  };

  window.__sscSetGridCols = function(nextCols) {
    state.cols = Math.max(1, Math.min(12, Number(nextCols) || 1));
    const occupied = new Set();
    const moved = [];
    for (const item of state.items) {
      if (item.in_holding) continue;
      if (item.start_col + item.col_span > state.cols || item.start_row + item.row_span > state.maxRows) {
        item.in_holding = true;
        moved.push(item.title || item.name);
        continue;
      }
      let collides = false;
      for (let r = item.start_row; r < item.start_row + item.row_span; r++) {
        for (let c = item.start_col; c < item.start_col + item.col_span; c++) {
          if (occupied.has(`${r},${c}`)) {
            collides = true;
            break;
          }
        }
        if (collides) break;
      }
      if (collides) {
        item.in_holding = true;
        moved.push(item.title || item.name);
      } else {
        for (let r = item.start_row; r < item.start_row + item.row_span; r++) {
          for (let c = item.start_col; c < item.start_col + item.col_span; c++) {
            occupied.add(`${r},${c}`);
          }
        }
      }
    }
    render();
    emitState();
    return moved;
  };
})();
</script>
"""


def register_ui_editor_page(
    user_provider: UserProvider,
    all_patterns: AllPatterns,
    active_sessions: dict[str, SessionConfig],
    pattern_data_dir: Path,
    user_patterns_root: Path | None = None,
) -> None:
    @ui.page("/editor/session/{session_id}/ui")
    async def ui_editor_page(session_id: str) -> None:
        ui.add_head_html(_UI_EDITOR_HEAD_HTML)
        user = await user_provider.get_current_user()
        session_config = active_sessions.get(session_id)
        if session_config is None or (
            session_config.owner_id and session_config.owner_id != user.user_id
        ):
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label("Session not found.").classes("text-h6")
                ui.button("Back to Home", on_click=lambda: ui.navigate.to("/")).props(
                    "color=primary"
                )
            return

        user_patterns_dir = (
            user_patterns_root / user.user_id
            if user_patterns_root is not None
            else pattern_data_dir
        )
        effective_patterns = load_user_patterns(
            all_patterns,
            user_patterns_dir if user_patterns_root is not None else None,
        )

        base_settings = session_config.settings
        if base_settings is None and session_config.pattern_name in effective_patterns:
            base_settings = effective_patterns[session_config.pattern_name]
        if base_settings is None:
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label("No pattern settings available to edit.").classes("text-body1")
                ui.button(
                    "Back to Editor",
                    on_click=lambda: ui.navigate.to(f"/editor/session/{session_id}"),
                ).props("color=primary")
            return

        draft_cols: list[EditableColumn] = [
            EditableColumn(
                number=col.number,
                name=col.name,
                title=col.title,
                widget_type=col.widget_type
                if col.widget_type in _VALID_WIDGET_TYPES
                else "text",
                start_row=col.start_row,
                start_col=col.start_col,
                row_span=col.row_span,
                col_span=col.col_span,
                in_holding=False,
                traits=col.traits,
                marc_field=col.marc_field,
            )
            for col in base_settings.gui.columns
        ]
        grid_cols = max(
            MIN_GRID_COLUMNS,
            min(MAX_GRID_COLUMNS, base_settings.gui.column_count),
        )
        enable_marc = base_settings.gui.enable_marc
        resolve_grid_resize_overlaps(draft_cols, grid_cols)

        def _serialize_state() -> dict[str, Any]:
            return {
                "cols": grid_cols,
                "maxRows": MAX_GRID_ROWS,
                "enableMarc": enable_marc,
                "validMarcFields": sorted(MARC21_EXPORTER.target_fields),
                "items": [
                    {
                        "number": c.number,
                        "name": c.name,
                        "title": c.title,
                        "widget_type": c.widget_type,
                        "start_row": c.start_row,
                        "start_col": c.start_col,
                        "row_span": c.row_span,
                        "col_span": c.col_span,
                        "in_holding": c.in_holding,
                        "in_delete": c.in_delete,
                        "traits": list(c.traits),
                        "marc_field": c.marc_field,
                    }
                    for c in draft_cols
                ],
            }

        def sync_js_state() -> None:
            payload = json.dumps(_serialize_state())
            ui.run_javascript(f"window.__sscUiEditorRender({payload});")

        def _apply_incoming_items(incoming: object) -> None:
            if not isinstance(incoming, list):
                return
            updated: list[EditableColumn] = []
            for idx, raw in enumerate(incoming):
                if not isinstance(raw, dict):
                    continue
                wt = str(raw.get("widget_type", "text"))
                if wt not in _VALID_WIDGET_TYPES:
                    wt = "text"
                updated.append(
                    EditableColumn(
                        number=idx,
                        name=str(raw.get("name", f"col_{idx + 1}")),
                        title=str(raw.get("title", f"Column {idx + 1}")),
                        widget_type=wt,
                        start_row=max(0, int(raw.get("start_row", 0))),
                        start_col=max(0, int(raw.get("start_col", 0))),
                        row_span=max(1, int(raw.get("row_span", 1))),
                        col_span=max(1, int(raw.get("col_span", 1))),
                        in_holding=bool(raw.get("in_holding", False)),
                        in_delete=bool(raw.get("in_delete", False)),
                        traits=tuple(str(t) for t in raw.get("traits", ()) if str(t)),
                        marc_field=str(raw.get("marc_field", "")),
                    )
                )
            draft_cols[:] = updated

        def on_grid_change(e: GenericEventArguments) -> None:
            detail = e.args
            if isinstance(detail, list) and detail:
                detail = detail[0]
            if not isinstance(detail, dict):
                return
            _apply_incoming_items(detail.get("items"))

        def on_grid_cols_change(new_val: object) -> None:
            nonlocal grid_cols
            if new_val is None:
                return
            clamped = max(
                MIN_GRID_COLUMNS, min(MAX_GRID_COLUMNS, int(float(str(new_val))))
            )
            if clamped != grid_cols:
                grid_cols = clamped
                ui.run_javascript(f"window.__sscSetGridCols({clamped});")

        def on_auto_pack() -> None:
            pack_columns_into_grid(draft_cols, grid_cols)
            sync_js_state()

        can_edit_in_place = base_settings.editable and base_settings.name != "unknown"
        initial_pattern_name = (
            base_settings.name
            if can_edit_in_place
            else _suggest_pattern_name(
                base_settings.name, effective_patterns, user_patterns_dir
            )
        )
        allow_overwrite = base_settings.name if can_edit_in_place else None

        with ui.column().classes("w-full max-w-7xl mx-auto gap-3 px-3 py-2"):
            with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(
                        f"Edit UI Layout — {session_config.pattern_name} ({user.display_name})"
                    ).classes("text-h6")
                    if not base_settings.editable:
                        ui.badge(
                            f"Locked pattern — saving as editable copy '{initial_pattern_name}'",
                            color="info",
                        ).props("outline")
                with ui.row().classes("items-center gap-2"):
                    pattern_name_input = ui.input(
                        label="Pattern Name" if can_edit_in_place else "New Pattern Name",
                        value=initial_pattern_name,
                    ).props("dense outlined").classes("w-48")
                    ui.number(
                        label="Grid Columns (1–12)",
                        value=grid_cols,
                        min=MIN_GRID_COLUMNS,
                        max=MAX_GRID_COLUMNS,
                        step=1,
                        precision=0,
                        on_change=lambda e: on_grid_cols_change(e.value),
                    ).props("dense outlined").classes("w-36")

                    def on_enable_marc_change(val: object) -> None:
                        nonlocal enable_marc
                        enable_marc = bool(val)
                        sync_js_state()

                    ui.switch(
                        "Enable MARC",
                        value=enable_marc,
                        on_change=lambda e: on_enable_marc_change(e.value),
                    ).props("dense")
                    ui.button("Auto-pack Grid", on_click=on_auto_pack).props(
                        "outline dense"
                    )

                    async def on_save_pattern() -> None:
                        latest = await ui.run_javascript(
                            "return window.__sscGetUiState();", timeout=3.0
                        )
                        if isinstance(latest, dict):
                            _apply_incoming_items(latest.get("items"))

                        name = str(pattern_name_input.value or "").strip()
                        name_err = validate_new_pattern_name(
                            name,
                            effective_patterns,
                            user_patterns_dir,
                            allow_overwrite_name=allow_overwrite,
                        )
                        if name_err is not None:
                            ui.notify(name_err, type="warning")
                            return

                        try:
                            new_settings = build_pattern_settings_from_drafts(
                                name,
                                grid_cols,
                                draft_cols,
                                nav_position=base_settings.gui.nav_position,
                                help_position=base_settings.gui.help_position,
                                show_table_view=base_settings.gui.show_table_view,
                                enable_marc=enable_marc,
                                mandatory_marc_fields=base_settings.mandatory_marc_fields,
                            )
                            yaml_path = user_patterns_dir / f"{name}_settings.yaml"
                            new_settings.save_yaml(yaml_path)
                            reloaded = PatternSettings.from_yaml(yaml_path)
                        except ValueError as exc:
                            ui.notify(str(exc), type="warning")
                            return
                        except OSError as exc:
                            ui.notify(f"Could not save pattern: {exc}", type="negative")
                            return

                        effective_patterns[name] = reloaded
                        active_sessions[session_id] = SessionConfig.from_settings(
                            reloaded,
                            records=session_config.records,
                            source_filename=session_config.source_filename,
                            owner_id=user.user_id,
                        )
                        ui.notify(f"Saved pattern '{name}'.", type="positive")
                        ui.navigate.to(f"/editor/session/{session_id}")

                    ui.button("Save & Return to Editor", on_click=on_save_pattern).props(
                        "color=positive dense"
                    )
                    ui.button(
                        "Cancel",
                        on_click=lambda: ui.navigate.to(f"/editor/session/{session_id}"),
                    ).props("outline dense")

            ui.label(
                "Drag fields by their header to move, drag the bottom-right corner to resize, "
                "or edit titles/names directly inside each card."
            ).classes("text-caption text-grey-7")

            selected_for_delete: set[str] = set()

            with ui.dialog() as delete_patterns_dialog, ui.card().classes("w-96"):
                ui.label("Delete Patterns").classes("text-h6")
                delete_confirm_label = ui.label("").classes("text-body2")
                with ui.row().classes("w-full justify-end gap-2 mt-2"):
                    ui.button("Cancel", on_click=delete_patterns_dialog.close).props(
                        "flat"
                    )

                    def confirm_delete_patterns() -> None:
                        targets = sorted(selected_for_delete)
                        try:
                            deleted = delete_editable_patterns(
                                targets, effective_patterns, user_patterns_dir
                            )
                        except OSError as exc:
                            ui.notify(f"Could not delete pattern(s): {exc}", type="negative")
                            return
                        if session_config.pattern_name in deleted:
                            headers = [col.title for col in base_settings.gui.columns]
                            session_config.pattern_name = "unknown"
                            session_config.settings = PatternSettings.for_unknown_columns(
                                headers
                            )
                        selected_for_delete.clear()
                        delete_patterns_dialog.close()
                        refresh_patterns_list()
                        if deleted:
                            ui.notify(
                                f"Deleted pattern(s): {', '.join(deleted)}.",
                                type="positive",
                            )

                    ui.button("Delete", on_click=confirm_delete_patterns).props(
                        "color=negative"
                    )

            with (
                ui.expansion("Manage Patterns", value=False)
                .classes("w-full border rounded bg-grey-1")
                .props("dense")
            ):
                patterns_list_col = ui.column().classes("w-full gap-1 p-2")

                def refresh_patterns_list() -> None:
                    patterns_list_col.clear()
                    with patterns_list_col:
                        for pname in sorted(effective_patterns):
                            psettings = effective_patterns[pname]
                            with ui.row().classes("items-center gap-2"):
                                if psettings.editable:
                                    ui.checkbox(
                                        pname,
                                        value=pname in selected_for_delete,
                                        on_change=lambda e, n=pname: (
                                            selected_for_delete.add(n)
                                            if e.value
                                            else selected_for_delete.discard(n)
                                        ),
                                    ).props("dense")
                                else:
                                    ui.label(f"{pname} (locked)").classes(
                                        "text-body2 text-grey-7 pl-7"
                                    )

                def on_delete_patterns_click() -> None:
                    if not selected_for_delete:
                        ui.notify(
                            "Select at least one editable pattern to delete.",
                            type="warning",
                        )
                        return
                    names_str = ", ".join(sorted(selected_for_delete))
                    delete_confirm_label.set_text(
                        f"Are you sure you want to permanently delete: {names_str}?"
                    )
                    delete_patterns_dialog.open()

                with ui.row().classes("w-full justify-end px-2 pb-2"):
                    ui.button(
                        "Delete",
                        icon="delete",
                        on_click=on_delete_patterns_click,
                    ).props("color=negative outline dense")

                refresh_patterns_list()

            inspector_idx: int | None = None
            inspector_extra_traits: list[str] = []

            with ui.dialog() as field_inspector_dialog, ui.card().classes("w-[540px] max-w-full"):
                inspector_heading = ui.label("Field Settings").classes("text-h6")
                with ui.row().classes(
                    "w-full items-center gap-1.5 flex-wrap px-2 py-1.5 rounded bg-grey-1 border"
                ):
                    ui.label("Active:").classes("text-caption text-weight-bold text-grey-8")
                    active_traits_row = ui.row().classes("items-center gap-1 flex-wrap")
                with ui.column().classes("w-full gap-2"):
                    ui.label("Traits").classes("text-subtitle2 text-weight-bold")
                    with ui.row().classes("w-full gap-3 flex-wrap"):
                        flag_checkboxes = {
                            spec.key: ui.checkbox(spec.label).props("dense")
                            for spec in FLAG_TRAITS
                        }

                    with ui.row().classes("w-full items-center gap-2"):
                        val_options: dict[str, str] = {"": "None"}
                        for k in sorted(VALIDATION_KINDS):
                            val_options[k] = k
                        tr_val_kind = ui.select(
                            options=val_options,
                            value="",
                            label="Validation type",
                        ).props("dense outlined options-dense").classes("w-44")
                        tr_multi = ui.checkbox("Multi").props("dense")
                        tr_unsure = ui.checkbox("Unsure (?)").props("dense")

                    with ui.row().classes("w-full items-center gap-2"):
                        tr_diag_mode = ui.select(
                            options={
                                "": "None",
                                "exact": "Exact header (diagnostic)",
                                "contains": "Contains text (diagnostic_...)",
                            },
                            value="",
                            label="Diagnostic matching",
                        ).props("dense outlined options-dense").classes("w-56")
                        tr_diag_text = ui.input(
                            label="Diagnostic text"
                        ).props("dense outlined").classes("flex-1")

                    with ui.row().classes("w-full items-center gap-2"):
                        tr_fill = ui.input(
                            label="Auto-fill on new (fill_...)"
                        ).props("dense outlined").classes("flex-1")
                        tr_parent = ui.select(
                            options={"": "None"},
                            value="",
                            label="Parent combo (parent_...)",
                        ).props("dense outlined options-dense").classes("w-52")

                    with ui.row().classes("w-full items-center gap-2"):
                        tr_fns = ui.select(
                            options=sorted(SPECIAL_FIELD_FUNCTIONS.keys()),
                            multiple=True,
                            label="Special functions (fn_...)",
                        ).props("dense outlined use-chips options-dense").classes("flex-1")
                        tr_fn_arg = ui.input(
                            label="Target/arg (optional)"
                        ).props("dense outlined").classes("w-44")

                    with ui.row().classes("w-full items-center gap-2"):
                        tr_hints = ui.select(
                            options=sorted(HINT_SPECS.keys()),
                            multiple=True,
                            label="Field hints (hint_...)",
                        ).props("dense outlined use-chips options-dense").classes("flex-1")
                        tr_snippets = ui.select(
                            options=sorted(SNIPPET_SPECS.keys()),
                            multiple=True,
                            label="Field snippets (snippet_...)",
                        ).props("dense outlined use-chips options-dense").classes("flex-1")

                    with ui.column().classes("w-full gap-2") as marc_mapping_section:
                        ui.separator()
                        ui.label("MARC Mapping (Optional)").classes(
                            "text-subtitle2 text-weight-bold"
                        )
                        marc_options: dict[str, str] = {
                            "": "(same as column name)",
                            "ignore": "ignore (exclude from MARC)",
                        }
                        for mf in sorted(MARC21_EXPORTER.target_fields):
                            marc_options[mf] = mf
                        tr_marc_field = ui.select(
                            options=marc_options,
                            value="",
                            label="MARC field",
                        ).props("dense outlined options-dense").classes("w-full")

                def _style_checkbox(cb: ui.checkbox, active: bool) -> None:
                    if active:
                        cb.classes(
                            add="text-primary text-weight-bold bg-blue-1 rounded px-2 py-0.5 border border-blue-3",
                            remove="text-grey-7",
                        )
                    else:
                        cb.classes(
                            add="text-grey-7 px-2 py-0.5",
                            remove="text-primary text-weight-bold bg-blue-1 rounded border border-blue-3",
                        )

                def _style_field_control(ctrl: Any, active: bool) -> None:
                    if active:
                        ctrl.props('bg-color="blue-1" label-color="primary"')
                    else:
                        ctrl.props(remove="bg-color label-color")

                def _refresh_inspector_highlights(_e: Any = None) -> None:
                    active_list: list[str] = []
                    for spec in FLAG_TRAITS:
                        cb = flag_checkboxes[spec.key]
                        is_on = bool(cb.value)
                        _style_checkbox(cb, is_on)
                        if is_on:
                            active_list.append(spec.key)

                    vkind_val = str(tr_val_kind.value or "")
                    _style_field_control(tr_val_kind, bool(vkind_val))
                    if vkind_val:
                        active_list.append(vkind_val)

                    multi_on = bool(tr_multi.value)
                    _style_checkbox(tr_multi, multi_on)
                    if multi_on:
                        active_list.append("multi")

                    unsure_on = bool(tr_unsure.value)
                    _style_checkbox(tr_unsure, unsure_on)
                    if unsure_on:
                        active_list.append("unsure")

                    dmode_val = str(tr_diag_mode.value or "")
                    dtext_val = str(tr_diag_text.value or "").strip()
                    _style_field_control(tr_diag_mode, bool(dmode_val))
                    _style_field_control(
                        tr_diag_text, dmode_val == "contains" and bool(dtext_val)
                    )
                    if dmode_val == "exact":
                        active_list.append("diagnostic")
                    elif dmode_val == "contains" and dtext_val:
                        active_list.append(f"diagnostic_{dtext_val.replace(' ', '_')}")

                    ftext_val = str(tr_fill.value or "").strip()
                    _style_field_control(tr_fill, bool(ftext_val))
                    if ftext_val:
                        active_list.append(f"fill_{ftext_val.replace(' ', '_')}")

                    pcol_val = str(tr_parent.value or "").strip()
                    _style_field_control(tr_parent, bool(pcol_val))
                    if tr_parent.visible and pcol_val:
                        active_list.append(f"parent_{pcol_val}")

                    fns_val = list(tr_fns.value or [])
                    fn_arg_val = str(tr_fn_arg.value or "").strip()
                    _style_field_control(tr_fns, bool(fns_val))
                    _style_field_control(tr_fn_arg, bool(fns_val) and bool(fn_arg_val))
                    for fn_name in fns_val:
                        active_list.append(
                            f"fn_{fn_name}:{fn_arg_val}" if fn_arg_val else f"fn_{fn_name}"
                        )

                    hints_val = list(tr_hints.value or [])
                    _style_field_control(tr_hints, bool(hints_val))
                    if tr_hints.visible:
                        active_list.extend(str(h) for h in hints_val)

                    snippets_val = list(tr_snippets.value or [])
                    _style_field_control(tr_snippets, bool(snippets_val))
                    if tr_snippets.visible:
                        active_list.extend(str(s) for s in snippets_val)

                    active_list.extend(inspector_extra_traits)

                    active_traits_row.clear()
                    with active_traits_row:
                        if active_list:
                            for t in active_list:
                                ui.badge(t, color="primary").props("dense")
                        else:
                            ui.label("None").classes("text-caption text-grey-6")

                for _cb in flag_checkboxes.values():
                    _cb.on_value_change(_refresh_inspector_highlights)
                for _ctrl in (
                    tr_val_kind,
                    tr_multi,
                    tr_unsure,
                    tr_diag_mode,
                    tr_diag_text,
                    tr_fill,
                    tr_parent,
                    tr_fns,
                    tr_fn_arg,
                    tr_hints,
                    tr_snippets,
                ):
                    _ctrl.on_value_change(_refresh_inspector_highlights)

                with ui.row().classes("w-full justify-end gap-2 mt-2"):
                    ui.button("Cancel", on_click=field_inspector_dialog.close).props(
                        "flat"
                    )

                    def apply_field_inspector() -> None:
                        if inspector_idx is None or not (0 <= inspector_idx < len(draft_cols)):
                            field_inspector_dialog.close()
                            return
                        col = draft_cols[inspector_idx]
                        new_traits: list[str] = []
                        for spec in FLAG_TRAITS:
                            if flag_checkboxes[spec.key].value:
                                new_traits.append(spec.key)

                        vkind = str(tr_val_kind.value or "")
                        if vkind in VALIDATION_KINDS:
                            new_traits.append(vkind)
                            if tr_multi.value:
                                new_traits.append("multi")
                            if tr_unsure.value:
                                new_traits.append("unsure")

                        dmode = str(tr_diag_mode.value or "")
                        if dmode == "exact":
                            new_traits.append("diagnostic")
                        elif dmode == "contains":
                            dtext = str(tr_diag_text.value or "").strip().replace(" ", "_")
                            if dtext:
                                new_traits.append(f"diagnostic_{dtext}")

                        ftext = str(tr_fill.value or "").strip().replace(" ", "_")
                        if ftext:
                            new_traits.append(f"fill_{ftext}")

                        pcol = str(tr_parent.value or "").strip()
                        if col.widget_type == "combo" and pcol:
                            new_traits.append(f"parent_{pcol}")

                        fn_arg = str(tr_fn_arg.value or "").strip()
                        for fn_name in tr_fns.value or []:
                            new_traits.append(
                                f"fn_{fn_name}:{fn_arg}" if fn_arg else f"fn_{fn_name}"
                            )

                        if col.widget_type != "combo":
                            for hint_key in tr_hints.value or []:
                                new_traits.append(str(hint_key))
                            for snippet_key in tr_snippets.value or []:
                                new_traits.append(str(snippet_key))

                        new_traits.extend(inspector_extra_traits)
                        col.traits = tuple(new_traits)
                        if enable_marc:
                            col.marc_field = str(tr_marc_field.value or "")
                        field_inspector_dialog.close()
                        sync_js_state()

                    ui.button("Apply", on_click=apply_field_inspector).props(
                        "color=primary"
                    )

            def open_field_inspector(e: GenericEventArguments) -> None:
                nonlocal inspector_idx, inspector_extra_traits
                try:
                    detail = e.args
                    if isinstance(detail, list) and detail:
                        detail = detail[0]
                    if not isinstance(detail, dict):
                        return
                    if "items" in detail:
                        _apply_incoming_items(detail.get("items"))
                    idx = detail.get("index")
                    if not isinstance(idx, int) or not (0 <= idx < len(draft_cols)):
                        return
                    inspector_idx = idx
                    col = draft_cols[idx]
                    inspector_heading.set_text(
                        f"Field Settings — {col.title or col.name}"
                    )

                    traits = list(col.traits)
                    for key, cb in flag_checkboxes.items():
                        cb.set_value(key in traits)

                    vkind = next((t for t in traits if t in VALIDATION_KINDS), "")
                    tr_val_kind.set_value(vkind)
                    tr_multi.set_value("multi" in traits)
                    tr_unsure.set_value("unsure" in traits)

                    diag_contains = next(
                        (t for t in traits if t.startswith("diagnostic_")), None
                    )
                    if diag_contains is not None:
                        tr_diag_mode.set_value("contains")
                        tr_diag_text.set_value(
                            diag_contains.removeprefix("diagnostic_").replace("_", " ")
                        )
                    elif "diagnostic" in traits:
                        tr_diag_mode.set_value("exact")
                        tr_diag_text.set_value("")
                    else:
                        tr_diag_mode.set_value("")
                        tr_diag_text.set_value("")

                    fill_trait = next((t for t in traits if t.startswith("fill_")), None)
                    tr_fill.set_value(
                        fill_trait.removeprefix("fill_").replace("_", " ")
                        if fill_trait
                        else ""
                    )

                    combo_parents: dict[str, str] = {"": "None"}
                    for other in draft_cols:
                        if other.name != col.name and other.widget_type == "combo":
                            combo_parents[other.name] = f"{other.title} ({other.name})"
                    tr_parent.set_options(combo_parents)
                    parent_trait = next(
                        (t for t in traits if t.startswith("parent_")), None
                    )
                    parent_val = (
                        parent_trait.removeprefix("parent_") if parent_trait else ""
                    )
                    tr_parent.set_value(
                        parent_val if parent_val in combo_parents else ""
                    )
                    tr_parent.visible = col.widget_type == "combo"

                    fn_vals: list[str] = []
                    fn_args: list[str] = []
                    unknown_fn_traits: list[str] = []
                    for t in traits:
                        if not t.startswith("fn_"):
                            continue
                        raw_spec = t.removeprefix("fn_")
                        try:
                            fn_name, fn_arg = parse_special_function_spec(raw_spec)
                        except ValueError:
                            unknown_fn_traits.append(t)
                            continue
                        if fn_name in SPECIAL_FIELD_FUNCTIONS:
                            fn_vals.append(fn_name)
                            if fn_arg:
                                fn_args.append(fn_arg)
                        else:
                            unknown_fn_traits.append(t)
                    tr_fns.set_value(fn_vals)
                    tr_fn_arg.set_value(fn_args[0] if fn_args else "")

                    hint_vals = [t for t in traits if t in HINT_SPECS]
                    unknown_hint_traits = [
                        t for t in traits if t.startswith("hint_") and t not in HINT_SPECS
                    ]
                    snippet_vals = [t for t in traits if t in SNIPPET_SPECS]
                    unknown_snippet_traits = [
                        t
                        for t in traits
                        if t.startswith("snippet_") and t not in SNIPPET_SPECS
                    ]
                    tr_hints.set_value(hint_vals)
                    tr_snippets.set_value(snippet_vals)
                    tr_hints.visible = col.widget_type != "combo"
                    tr_snippets.visible = col.widget_type != "combo"

                    inspector_extra_traits = (
                        [t for t in traits if not is_known_trait(t)]
                        + unknown_fn_traits
                        + unknown_hint_traits
                        + unknown_snippet_traits
                    )

                    marc_mapping_section.visible = enable_marc
                    tr_marc_field.set_value(
                        col.marc_field if col.marc_field in marc_options else ""
                    )
                    _refresh_inspector_highlights()
                    field_inspector_dialog.open()
                except Exception as exc:
                    ui.notify(f"Could not open field settings: {exc}", type="negative")

            grid_host = (
                ui.element("div")
                .props('id="ssc-ui-editor-host"')
                .classes("w-full")
            )
            grid_host.on("gridchange", on_grid_change, args=["detail"])
            grid_host.on("editfield", open_field_inspector, args=["detail"])
            ui.on("ssc_edit_field", open_field_inspector)

        ui.timer(0.05, sync_js_state, once=True)
