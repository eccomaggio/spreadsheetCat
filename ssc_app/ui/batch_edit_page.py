from __future__ import annotations

from dataclasses import replace as dc_replace
from pathlib import Path
from typing import Any

from nicegui import ui

from ssc_app.application.batch_edit import (
    BATCH_TRANSFORMS,
    BatchOperationStep,
    BatchTransformContext,
    apply_batch_steps,
    detect_matching_pattern,
    validate_batch_records,
)
from ssc_app.domain.models import AllPatterns, PatternSettings, SessionConfig
from ssc_app.io.spreadsheet_loader import (
    save_records_csv_and_xlsx,
    serialize_records_csv_bytes,
    serialize_records_xlsx_bytes,
)
from ssc_app.ports.auth import UserProvider
from ssc_app.ports.storage import StorageBackend


def _extract_headers_and_rows(
    session_config: SessionConfig,
) -> tuple[list[str], list[dict[str, str]]]:
    settings = session_config.settings
    records = session_config.records

    if settings is not None and settings.gui.columns:
        headers = [col.title for col in settings.gui.columns]
    elif records:
        headers = list(records[0].keys())
    else:
        headers = []

    normalized_rows: list[dict[str, str]] = []
    for rec in records:
        row: dict[str, str] = {}
        if settings is not None and settings.gui.columns:
            keys = list(rec.keys())
            for col in settings.gui.columns:
                if col.title in rec:
                    row[col.title] = rec[col.title]
                elif col.name in rec:
                    row[col.title] = rec[col.name]
                elif col.number < len(keys):
                    row[col.title] = rec[keys[col.number]]
                else:
                    row[col.title] = ""
        else:
            for h in headers:
                row[h] = rec.get(h, "")
        normalized_rows.append(row)

    return headers, normalized_rows


def register_batch_edit_page(
    user_provider: UserProvider,
    storage: StorageBackend,
    all_patterns: AllPatterns,
    active_sessions: dict[str, SessionConfig],
) -> None:
    @ui.page("/editor/session/{session_id}/batch")
    async def batch_edit_page(session_id: str) -> None:
        user = await user_provider.get_current_user()
        session_config = active_sessions.get(session_id)
        if session_config is None:
            with ui.column().classes("w-full max-w-2xl mx-auto mt-12 items-center gap-3"):
                ui.label("Session not found.").classes("text-h6")
                ui.button("Back to Home", on_click=lambda: ui.navigate.to("/")).props(
                    "color=primary"
                )
            return

        original_records = [dict(r) for r in session_config.records]
        original_pattern_name = session_config.pattern_name
        original_settings = session_config.settings

        headers, working_rows = _extract_headers_and_rows(session_config)
        selected_column: str | None = None
        matched_pattern: tuple[str, PatternSettings] | None = None
        invalid_cells: dict[tuple[int, str], str] = {}

        palette_contexts: dict[str, BatchTransformContext] = {
            key: BatchTransformContext() for key in BATCH_TRANSFORMS
        }
        pipeline_steps: list[BatchOperationStep] = []
        undo_snapshot: tuple[list[str], list[dict[str, str]], str | None] | None = None

        drag_source_palette_key: str | None = None
        drag_source_pipeline_idx: int | None = None

        def get_output_target() -> tuple[Path, str]:
            source = session_config.source_filename or "records"
            safe_stem = Path(source).stem or "records"
            base_dir = getattr(storage, "root_dir", None)
            if isinstance(base_dir, Path):
                output_dir = base_dir / user.user_id / safe_stem
            else:
                output_dir = Path("./.local_data/files") / user.user_id / safe_stem
            return output_dir, safe_stem

        def build_table_columns() -> list[dict[str, Any]]:
            cols: list[dict[str, Any]] = [
                {
                    "name": "__row_num",
                    "label": "#",
                    "field": "__row_num",
                    "align": "right",
                    "headerStyle": "position: relative; white-space: nowrap; width: 48px;",
                    "style": "width: 48px; white-space: nowrap;",
                    "selected": False,
                }
            ]
            for h in headers:
                cols.append(
                    {
                        "name": h,
                        "label": h,
                        "field": h,
                        "align": "left",
                        "headerStyle": "position: relative; white-space: nowrap; width: 180px;",
                        "style": "padding: 2px 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;",
                        "selected": h == selected_column,
                    }
                )
            return cols

        def build_table_rows() -> list[dict[str, Any]]:
            table_rows: list[dict[str, Any]] = []
            for idx, rec in enumerate(working_rows):
                err_map = {
                    col: msg
                    for (r_idx, col), msg in invalid_cells.items()
                    if r_idx == idx
                }
                row: dict[str, Any] = {
                    "__idx": idx,
                    "__row_num": idx + 1,
                    "__errors": err_map,
                }
                for h in headers:
                    row[h] = rec.get(h, "")
                table_rows.append(row)
            return table_rows

        def refresh_pattern_status() -> None:
            nonlocal matched_pattern
            matched_pattern = detect_matching_pattern(headers, all_patterns)
            if matched_pattern is not None:
                pname, _ = matched_pattern
                pattern_badge.set_text(f"Matches pattern: {pname}")
                pattern_badge.props("color=positive outline")
                validate_btn.visible = True
            else:
                pattern_badge.set_text("No matching pattern (unknown)")
                pattern_badge.props("color=grey-7 outline")
                validate_btn.visible = False

        def refresh_selected_label() -> None:
            if selected_column and selected_column in headers:
                selected_cols_label.set_text(f"Selected column: {selected_column}")
            else:
                selected_cols_label.set_text(
                    "Selected column: none (click a header checkbox)"
                )

        def refresh_table() -> None:
            records_table.columns = build_table_columns()
            records_table.rows = build_table_rows()
            records_table.update()
            ui.run_javascript("window.__sscReapplyColWidths && window.__sscReapplyColWidths();")

        def on_cell_change(e: Any) -> None:
            args = getattr(e, "args", None)
            if not isinstance(args, dict):
                return
            idx = args.get("idx")
            col = args.get("col")
            val = args.get("val")
            if (
                isinstance(idx, int)
                and 0 <= idx < len(working_rows)
                and isinstance(col, str)
                and col in headers
                and isinstance(val, str)
            ):
                working_rows[idx][col] = val
                invalid_cells.pop((idx, col), None)

        def on_col_select_toggle(e: Any) -> None:
            nonlocal selected_column
            args = getattr(e, "args", None)
            if not isinstance(args, dict):
                return
            col = args.get("col")
            selected = args.get("selected")
            if isinstance(col, str) and col in headers and isinstance(selected, bool):
                selected_column = col if selected else (None if selected_column == col else selected_column)
                refresh_selected_label()
                refresh_palette()
                refresh_pipeline_box()
                refresh_table()

        def on_col_rename(e: Any) -> None:
            nonlocal selected_column
            args = getattr(e, "args", None)
            if not isinstance(args, dict):
                return
            old_name = args.get("oldName")
            raw_new = args.get("newName")
            if not isinstance(old_name, str) or not isinstance(raw_new, str):
                return
            new_name = raw_new.strip()
            if old_name not in headers:
                return
            if not new_name:
                ui.notify("Column name cannot be empty.", type="warning")
                refresh_table()
                return
            if new_name == old_name:
                return
            if new_name in headers:
                ui.notify(f"Column '{new_name}' already exists.", type="warning")
                refresh_table()
                return
            idx = headers.index(old_name)
            headers[idx] = new_name
            if selected_column == old_name:
                selected_column = new_name
            for i, rec in enumerate(working_rows):
                working_rows[i] = {
                    h: (rec.get(old_name, "") if h == new_name else rec.get(h, ""))
                    for h in headers
                }
            invalid_cells.clear()
            refresh_selected_label()
            refresh_pattern_status()
            refresh_palette()
            refresh_pipeline_box()
            refresh_table()

        def on_validate_click() -> None:
            nonlocal invalid_cells
            if matched_pattern is None:
                ui.notify("Current columns do not match a known pattern.", type="warning")
                return
            _, psettings = matched_pattern
            invalid_cells = validate_batch_records(headers, working_rows, psettings)
            refresh_table()
            if invalid_cells:
                ui.notify(
                    f"Found {len(invalid_cells)} invalid cell(s).", type="warning"
                )
            else:
                ui.notify("All cells are valid.", type="positive")

        def update_palette_ctx(key: str, field_name: str, value: str) -> None:
            palette_contexts[key] = dc_replace(
                palette_contexts[key], **{field_name: value}
            )

        def update_step_ctx(step_idx: int, field_name: str, value: str) -> None:
            if 0 <= step_idx < len(pipeline_steps):
                step = pipeline_steps[step_idx]
                step.context = dc_replace(step.context, **{field_name: value})

        def add_step_from_palette(op_key: str) -> None:
            if op_key not in BATCH_TRANSFORMS:
                return
            if any(step.key == op_key for step in pipeline_steps):
                return
            pipeline_steps.append(
                BatchOperationStep(key=op_key, context=palette_contexts[op_key])
            )
            refresh_palette()
            refresh_pipeline_box()

        def start_palette_drag(op_key: str) -> None:
            nonlocal drag_source_palette_key, drag_source_pipeline_idx
            drag_source_palette_key = op_key
            drag_source_pipeline_idx = None

        def start_pipeline_drag(idx: int) -> None:
            nonlocal drag_source_palette_key, drag_source_pipeline_idx
            drag_source_palette_key = None
            drag_source_pipeline_idx = idx

        def drop_on_pipeline_box() -> None:
            nonlocal drag_source_palette_key, drag_source_pipeline_idx
            if drag_source_palette_key is not None:
                add_step_from_palette(drag_source_palette_key)
            elif drag_source_pipeline_idx is not None and 0 <= drag_source_pipeline_idx < len(
                pipeline_steps
            ):
                item = pipeline_steps.pop(drag_source_pipeline_idx)
                pipeline_steps.append(item)
                refresh_pipeline_box()
            drag_source_palette_key = None
            drag_source_pipeline_idx = None

        def drop_on_pipeline_item(target_idx: int) -> None:
            nonlocal drag_source_palette_key, drag_source_pipeline_idx
            if drag_source_palette_key is not None:
                if not any(step.key == drag_source_palette_key for step in pipeline_steps):
                    pipeline_steps.insert(
                        target_idx,
                        BatchOperationStep(
                            key=drag_source_palette_key,
                            context=palette_contexts[drag_source_palette_key],
                        ),
                    )
                    refresh_palette()
                    refresh_pipeline_box()
            elif drag_source_pipeline_idx is not None and 0 <= drag_source_pipeline_idx < len(
                pipeline_steps
            ):
                if drag_source_pipeline_idx != target_idx:
                    item = pipeline_steps.pop(drag_source_pipeline_idx)
                    pipeline_steps.insert(target_idx, item)
                    refresh_pipeline_box()
            drag_source_palette_key = None
            drag_source_pipeline_idx = None

        def remove_step_at(pos: int) -> None:
            if 0 <= pos < len(pipeline_steps):
                pipeline_steps.pop(pos)
                refresh_palette()
                refresh_pipeline_box()

        def clear_pipeline() -> None:
            pipeline_steps.clear()
            refresh_palette()
            refresh_pipeline_box()

        def _render_step_inputs(
            spec_key: str,
            ctx: BatchTransformContext,
            on_change: Any,
        ) -> None:
            spec = BATCH_TRANSFORMS[spec_key]
            stop_drag_prop = 'onmousedown="event.stopPropagation()"'
            if spec.requires_delete_text:
                ui.input(
                    placeholder="Text to delete",
                    value=ctx.delete_text,
                    on_change=lambda e: on_change("delete_text", e.value or ""),
                ).props(f"dense outlined {stop_drag_prop}").classes(
                    "w-28 bg-white ssc-compact-param"
                )
            if spec.requires_replace_text:
                ui.input(
                    placeholder="Search",
                    value=ctx.search_text,
                    on_change=lambda e: on_change("search_text", e.value or ""),
                ).props(f"dense outlined {stop_drag_prop}").classes(
                    "w-20 bg-white ssc-compact-param"
                )
                ui.input(
                    placeholder="Replace",
                    value=ctx.replace_text,
                    on_change=lambda e: on_change("replace_text", e.value or ""),
                ).props(f"dense outlined {stop_drag_prop}").classes(
                    "w-20 bg-white ssc-compact-param"
                )
            if spec.requires_fill_text:
                ui.input(
                    placeholder="Fill text",
                    value=ctx.fill_text,
                    on_change=lambda e: on_change("fill_text", e.value or ""),
                ).props(f"dense outlined {stop_drag_prop}").classes(
                    "w-24 bg-white ssc-compact-param"
                )
            if spec.requires_add_column:
                ui.select(
                    options=["before", "after"],
                    value=ctx.column_position,
                    on_change=lambda e: on_change("column_position", e.value or "after"),
                ).props(f"dense outlined options-dense {stop_drag_prop}").classes(
                    "w-20 bg-white ssc-compact-param"
                )
                ui.input(
                    placeholder="New column name",
                    value=ctx.new_column_name,
                    on_change=lambda e: on_change("new_column_name", e.value or ""),
                ).props(f"dense outlined {stop_drag_prop}").classes(
                    "w-28 bg-white ssc-compact-param"
                )
            if spec.requires_move_column:
                move_targets = [h for h in headers if h != selected_column]
                target_val = (
                    ctx.target_column_name
                    if ctx.target_column_name in move_targets
                    else None
                )
                ui.select(
                    options=["before", "after"],
                    value=ctx.column_position,
                    on_change=lambda e: on_change("column_position", e.value or "after"),
                ).props(f"dense outlined options-dense {stop_drag_prop}").classes(
                    "w-20 bg-white ssc-compact-param"
                )
                ui.select(
                    options=move_targets,
                    value=target_val,
                    label=None,
                    on_change=lambda e: on_change("target_column_name", e.value or ""),
                ).props(
                    f'dense outlined options-dense placeholder="Target column" {stop_drag_prop}'
                ).classes("w-32 bg-white ssc-compact-param")

        def refresh_palette() -> None:
            palette_grid.clear()
            used_keys = {step.key for step in pipeline_steps}
            with palette_grid:
                for op_key, spec in BATCH_TRANSFORMS.items():
                    if op_key in used_keys:
                        with ui.row().classes(
                            "items-center justify-center border border-dashed border-grey-4 "
                            "rounded px-2 py-0.5 bg-grey-2"
                        ).style("min-height: 30px;"):
                            ui.label(spec.label).classes("text-caption text-grey-4")
                        continue
                    p_chip = (
                        ui.row()
                        .classes(
                            "items-center justify-between gap-1 bg-white border rounded "
                            "px-2 py-0.5 cursor-grab"
                        )
                        .props(
                            f'draggable="true" '
                            f"ondragstart=\"event.dataTransfer.setData('text/plain', '{op_key}')\""
                        )
                        .tooltip(spec.description)
                    )
                    p_chip.on(
                        "dragstart",
                        lambda _e, k=op_key: start_palette_drag(k),
                    )
                    with p_chip:
                        with ui.row().classes(
                            "items-center gap-1 flex-wrap flex-1 min-w-0"
                        ):
                            ui.icon("drag_indicator", size="xs").classes(
                                "text-grey-6"
                            )
                            ui.label(spec.label).classes("text-caption")
                            _render_step_inputs(
                                op_key,
                                palette_contexts[op_key],
                                lambda field_name, val, k=op_key: update_palette_ctx(
                                    k, field_name, val
                                ),
                            )
                        ui.button(
                            icon="add",
                            on_click=lambda _e, k=op_key: add_step_from_palette(k),
                        ).props("flat dense round size=xs").tooltip(
                            "Add to Batch Edit box"
                        )

        def refresh_pipeline_box() -> None:
            pipeline_drop_box.clear()
            with pipeline_drop_box:
                if not pipeline_steps:
                    ui.label(
                        "Drop function chips here (or click +) to build your batch."
                    ).classes("text-caption text-grey-6 p-1")
                else:
                    for idx, step in enumerate(pipeline_steps):
                        spec = BATCH_TRANSFORMS[step.key]
                        with ui.row().classes("w-full items-center gap-2 no-wrap"):
                            ui.label(f"{idx + 1}.").classes(
                                "text-body2 text-weight-bold text-blue-9 shrink-0 w-5 text-right"
                            )
                            chip = (
                                ui.row()
                                .classes(
                                    "flex-1 items-center justify-between gap-1 bg-blue-1 "
                                    "border border-blue-4 rounded px-2 py-0.5 cursor-grab"
                                )
                                .props(
                                    f'draggable="true" '
                                    f"ondragstart=\"event.dataTransfer.setData('text/plain', 'pipe:{idx}')\""
                                )
                            )
                            chip.on("dragstart", lambda _e, i=idx: start_pipeline_drag(i))
                            chip.on("dragover.prevent", lambda _e: None)
                            chip.on(
                                "drop.stop", lambda _e, i=idx: drop_on_pipeline_item(i)
                            )
                            with chip:
                                with ui.row().classes(
                                    "items-center gap-1.5 flex-wrap flex-1 min-w-0"
                                ):
                                    ui.icon("drag_indicator", size="xs").classes(
                                        "text-blue-8"
                                    )
                                    ui.label(spec.label).classes(
                                        "text-caption text-weight-medium"
                                    )
                                    _render_step_inputs(
                                        step.key,
                                        step.context,
                                        lambda field_name, val, i=idx: update_step_ctx(
                                            i, field_name, val
                                        ),
                                    )
                                ui.button(
                                    icon="close",
                                    on_click=lambda _e, i=idx: remove_step_at(i),
                                ).props("flat dense round size=xs")

        def on_apply_batch_edit() -> None:
            nonlocal undo_snapshot, selected_column
            if not selected_column or selected_column not in headers:
                ui.notify(
                    "Select a target column using its header checkbox.",
                    type="warning",
                )
                return
            if not pipeline_steps:
                ui.notify(
                    "Drag at least one function into the Batch Edit box.",
                    type="warning",
                )
                return
            undo_snapshot = (
                list(headers),
                [dict(r) for r in working_rows],
                selected_column,
            )
            changed = apply_batch_steps(
                working_rows, [selected_column], pipeline_steps, headers=headers
            )
            for step in pipeline_steps:
                if step.key == "add_column":
                    added_name = step.context.new_column_name.strip()
                    if added_name in headers:
                        selected_column = added_name
                elif step.key == "remove_column" and selected_column not in headers:
                    selected_column = None
            if selected_column not in headers:
                selected_column = None
            invalid_cells.clear()
            undo_btn.set_enabled(True)
            refresh_selected_label()
            refresh_pattern_status()
            refresh_palette()
            refresh_pipeline_box()
            refresh_table()
            ui.notify(
                f"Batch edit complete: updated {changed} item(s).", type="positive"
            )

        def on_undo_batch_edit() -> None:
            nonlocal undo_snapshot, selected_column
            if undo_snapshot is None:
                return
            prev_headers, prev_rows, prev_selected = undo_snapshot
            headers.clear()
            headers.extend(prev_headers)
            working_rows.clear()
            working_rows.extend(prev_rows)
            selected_column = prev_selected
            undo_snapshot = None
            invalid_cells.clear()
            undo_btn.set_enabled(False)
            refresh_selected_label()
            refresh_pattern_status()
            refresh_palette()
            refresh_pipeline_box()
            refresh_table()
            ui.notify("Undid last batch edit.", type="info")

        async def on_overwrite_save() -> None:
            output_dir, safe_stem = get_output_target()
            csv_path, xlsx_path = save_records_csv_and_xlsx(
                output_dir, safe_stem, headers, working_rows
            )
            source_name = Path(session_config.source_filename or f"{safe_stem}.csv").name
            ext = Path(source_name).suffix.lower()
            if ext in {".xlsx", ".xlsm"}:
                workspace_name = f"{safe_stem}.xlsx"
                payload = serialize_records_xlsx_bytes(headers, working_rows)
            else:
                workspace_name = (
                    source_name if ext in {".csv", ".tsv", ".txt"} else f"{safe_stem}.csv"
                )
                payload = serialize_records_csv_bytes(headers, working_rows)
            await storage.write_bytes(user, workspace_name, payload)
            ui.notify(
                f"Overwrote {csv_path.name} and {xlsx_path.name} in {output_dir}/ (and updated workspace '{workspace_name}').",
                type="positive",
            )

        with ui.dialog() as copy_dialog, ui.card().classes("w-96"):
            ui.label("Save as Copy").classes("text-h6")
            ui.label(
                "A new folder will be created in the output folder containing both .csv and .xlsx files."
            ).classes("text-caption text-grey-7")
            _, default_stem = get_output_target()
            copy_name_input = ui.input(
                "New file / folder name", value=f"{default_stem}_copy"
            ).classes("w-full")
            with ui.row().classes("w-full justify-end gap-2 mt-2"):
                ui.button("Cancel", on_click=copy_dialog.close).props("flat")

                async def confirm_save_copy() -> None:
                    raw_name = (copy_name_input.value or "").strip()
                    safe_name = Path(raw_name).stem
                    if not safe_name:
                        ui.notify("Enter a valid name for the copy.", type="warning")
                        return
                    output_dir, _ = get_output_target()
                    copy_dir = output_dir / safe_name
                    csv_path, xlsx_path = save_records_csv_and_xlsx(
                        copy_dir, safe_name, headers, working_rows
                    )
                    ext = Path(session_config.source_filename or "").suffix.lower()
                    if ext in {".xlsx", ".xlsm"}:
                        workspace_name = f"{safe_name}.xlsx"
                        payload = serialize_records_xlsx_bytes(headers, working_rows)
                    else:
                        workspace_name = f"{safe_name}.csv"
                        payload = serialize_records_csv_bytes(headers, working_rows)
                    await storage.write_bytes(user, workspace_name, payload)
                    copy_dialog.close()
                    ui.notify(
                        f"Saved copy to {copy_dir}/ ({csv_path.name}, {xlsx_path.name}) and workspace '{workspace_name}'.",
                        type="positive",
                    )

                ui.button("Save Copy", on_click=confirm_save_copy).props(
                    "color=primary"
                )

        def on_cancel_and_return() -> None:
            session_config.records = original_records
            session_config.pattern_name = original_pattern_name
            session_config.settings = original_settings
            ui.navigate.to(f"/editor/session/{session_id}")

        def on_return_with_changes() -> None:
            session_config.records = [dict(r) for r in working_rows]
            matched = detect_matching_pattern(headers, all_patterns)
            if matched is not None:
                pname, psettings = matched
                session_config.pattern_name = pname
                session_config.settings = psettings
            else:
                session_config.pattern_name = "unknown"
                session_config.settings = PatternSettings.for_unknown_columns(headers)
            ui.navigate.to(f"/editor/session/{session_id}")

        ui.add_head_html(
            """
            <style>
            .ssc-compact-param .q-field__control,
            .ssc-compact-param .q-field__marginal {
                height: 24px !important;
                min-height: 24px !important;
            }
            .ssc-compact-param .q-field__native {
                padding: 0 2px !important;
                min-height: 22px !important;
                font-size: 12px !important;
                line-height: 22px !important;
            }
            </style>
            <script>
            window.__sscColWidths = window.__sscColWidths || {};
            window.__sscApplyWidthsToTable = function(table) {
                const widths = window.__sscColWidths || {};
                const tr = table.querySelector('thead tr');
                if (!tr) return;
                let totalW = 0;
                Array.from(tr.children).forEach((th) => {
                    const marker = th.querySelector('[data-col-name]');
                    const name = marker ? marker.getAttribute('data-col-name') : null;
                    const w = (name && widths[name]) ? widths[name] : Math.round(th.getBoundingClientRect().width);
                    if (w > 0) {
                        th.style.width = w + 'px';
                        th.style.minWidth = w + 'px';
                        th.style.maxWidth = w + 'px';
                        totalW += w;
                    }
                });
                if (totalW > 0) {
                    table.style.tableLayout = 'fixed';
                    table.style.width = totalW + 'px';
                }
            };
            window.__sscReapplyColWidths = function() {
                const apply = () => {
                    if (!Object.keys(window.__sscColWidths || {}).length) return;
                    document.querySelectorAll('.q-table').forEach(window.__sscApplyWidthsToTable);
                };
                apply();
                requestAnimationFrame(apply);
                setTimeout(apply, 50);
            };
            window.__sscStartColResize = function(ev) {
                ev.preventDefault();
                ev.stopPropagation();
                const th = ev.target.closest('th');
                if (!th) return;
                const table = th.closest('table');
                const tr = th.parentElement;
                if (!table || !tr) return;
                let totalW = 0;
                Array.from(tr.children).forEach((cell) => {
                    const cw = Math.round(cell.getBoundingClientRect().width);
                    cell.style.width = cw + 'px';
                    cell.style.minWidth = cw + 'px';
                    cell.style.maxWidth = cw + 'px';
                    totalW += cw;
                    const marker = cell.querySelector('[data-col-name]');
                    const cname = marker ? marker.getAttribute('data-col-name') : null;
                    if (cname && !(cname in window.__sscColWidths)) {
                        window.__sscColWidths[cname] = cw;
                    }
                });
                table.style.tableLayout = 'fixed';
                table.style.width = totalW + 'px';

                const startX = ev.clientX;
                const startW = th.getBoundingClientRect().width;
                const baseTotalW = totalW - startW;
                const marker = th.querySelector('[data-col-name]');
                const colName = marker ? marker.getAttribute('data-col-name') : null;

                const onMove = (e) => {
                    const w = Math.max(50, Math.round(startW + (e.clientX - startX)));
                    th.style.width = w + 'px';
                    th.style.minWidth = w + 'px';
                    th.style.maxWidth = w + 'px';
                    table.style.width = (baseTotalW + w) + 'px';
                    if (colName) window.__sscColWidths[colName] = w;
                };
                const onUp = () => {
                    document.removeEventListener('mousemove', onMove);
                    document.removeEventListener('mouseup', onUp);
                };
                document.addEventListener('mousemove', onMove);
                document.addEventListener('mouseup', onUp);
            };
            </script>
            """
        )

        with ui.column().classes("w-full gap-2 px-3 py-2 no-wrap").style(
            "height: calc(100vh - 32px); overflow: hidden;"
        ):
            with ui.row().classes("w-full items-center justify-between shrink-0"):
                with ui.row().classes("items-center gap-3"):
                    ui.label(
                        f"Batch Edit: {session_config.source_filename or session_config.pattern_name}"
                    ).classes("text-subtitle1 text-weight-bold")
                    pattern_badge = ui.badge("").props("outline")
                with ui.row().classes("items-center gap-2"):
                    validate_btn = ui.button(
                        "Validate", icon="check_circle", on_click=on_validate_click
                    ).props("color=warning outline dense")
                    ui.button(
                        "Overwrite Original",
                        icon="save",
                        on_click=on_overwrite_save,
                    ).props("color=positive outline dense")
                    ui.button(
                        "Save as Copy",
                        icon="file_copy",
                        on_click=copy_dialog.open,
                    ).props("outline dense")
                    ui.button(
                        "Cancel",
                        icon="close",
                        on_click=on_cancel_and_return,
                    ).props("outline dense color=negative")
                    ui.button(
                        "Apply & Return to Editor",
                        icon="arrow_back",
                        on_click=on_return_with_changes,
                    ).props("color=primary dense")

            with ui.element("div").classes(
                "w-full border rounded bg-grey-1 shrink-0"
            ):
                with ui.row().classes(
                    "w-full items-stretch gap-4 p-2 flex-wrap md:flex-nowrap"
                ):
                    with ui.column().classes("flex-1 min-w-72 gap-1.5"):
                        palette_grid = ui.element("div").style(
                            "display: grid; "
                            "grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); "
                            "gap: 6px; "
                            "width: 100%;"
                        )

                    with ui.column().classes(
                        "w-full md:w-2/5 min-w-72 gap-1.5 justify-between"
                    ):
                        with ui.column().classes("w-full gap-0.5"):
                            selected_cols_label = ui.label("").classes(
                                "text-body2 text-weight-bold text-blue-9"
                            )
                            ui.label(
                                "Drag a function into the box and press 'Run' to apply it to the selected header"
                            ).classes("text-caption text-weight-medium text-grey-8")

                        pipeline_drop_box = (
                            ui.column()
                            .classes(
                                "w-full flex-1 min-h-24 items-stretch gap-1.5 "
                                "border-2 border-dashed border-blue-3 rounded bg-white p-2"
                            )
                        )
                        pipeline_drop_box.on("dragover.prevent", lambda _e: None)
                        pipeline_drop_box.on("drop", lambda _e: drop_on_pipeline_box())

                        with ui.row().classes("w-full items-center justify-end gap-2"):
                            undo_btn = ui.button(
                                "Undo",
                                icon="undo",
                                on_click=on_undo_batch_edit,
                            ).props("outline dense size=sm")
                            undo_btn.set_enabled(False)
                            ui.button(
                                "Clear box", on_click=clear_pipeline
                            ).props("outline dense size=sm")
                            ui.button(
                                "Run",
                                icon="play_arrow",
                                on_click=on_apply_batch_edit,
                            ).props("color=primary dense size=sm")

            with ui.column().classes(
                "w-full flex-1 min-h-0 border rounded overflow-auto bg-grey-2"
            ):
                records_table = (
                    ui.table(
                        columns=build_table_columns(),
                        rows=build_table_rows(),
                        row_key="__idx",
                        pagination={"rowsPerPage": 0},
                    )
                    .props('dense flat bordered hide-bottom table-style="table-layout: fixed; width: max-content;"')
                    .classes("w-full bg-grey-2")
                )
                records_table.add_slot(
                    "header-cell",
                    r"""
                    <q-th
                        :props="props"
                        :class="props.col.selected ? 'bg-blue-2' : 'bg-grey-3'"
                    >
                        <template v-if="props.col.name === '__row_num'">
                            #
                        </template>
                        <template v-else>
                            <div class="row items-center no-wrap q-gutter-xs">
                                <input
                                    type="checkbox"
                                    :checked="props.col.selected"
                                    title="Select column for batch edit"
                                    class="cursor-pointer"
                                    @click.stop
                                    @change="$parent.$emit('colSelectToggle', {col: props.col.name, selected: $event.target.checked})"
                                />
                                <input
                                    type="text"
                                    :value="props.col.label"
                                    title="Click to rename column"
                                    class="bg-transparent outline-none text-weight-bold text-caption flex-1"
                                    style="min-width: 90px;"
                                    @click.stop
                                    @change="$parent.$emit('colRename', {oldName: props.col.name, newName: $event.target.value})"
                                    @keydown.enter="$event.target.blur()"
                                />
                            </div>
                        </template>
                        <div
                            :data-col-name="props.col.name"
                            style="position: absolute; top: 0; right: 0; width: 6px; height: 100%; cursor: col-resize; user-select: none;"
                            onmousedown="window.__sscStartColResize && window.__sscStartColResize(event)"
                            @click.stop
                        ></div>
                    </q-th>
                    """,
                )
                records_table.add_slot(
                    "body-cell",
                    r"""
                    <q-td
                        :props="props"
                        :class="props.row.__errors && props.row.__errors[props.col.name] ? 'bg-red-2' : ''"
                    >
                        <template v-if="props.col.name === '__row_num'">
                            {{ props.value }}
                        </template>
                        <template v-else>
                            <input
                                type="text"
                                :value="props.value"
                                :title="(props.row.__errors && props.row.__errors[props.col.name]) || ''"
                                class="w-full bg-transparent outline-none px-1 py-0.5 text-body2"
                                @change="$parent.$emit('cellChange', {idx: props.row.__idx, col: props.col.name, val: $event.target.value})"
                            />
                        </template>
                    </q-td>
                    """,
                )
                records_table.on("cellChange", on_cell_change)
                records_table.on("colSelectToggle", on_col_select_toggle)
                records_table.on("colRename", on_col_rename)

        refresh_selected_label()
        refresh_pattern_status()
        refresh_palette()
        refresh_pipeline_box()
