from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from nicegui import ui

from ssc_app.ui.field_traits import (
    HintSpec,
    SnippetSpec,
    append_snippet,
    format_donor_note,
    has_prefix_marker,
    insert_at_cursor,
    toggle_prefix_marker,
)


def set_widget_error(widget: Any, error_msg: str | None) -> None:
    if error_msg:
        safe_msg = error_msg.replace('"', "'")
        widget.props(f'error error-message="{safe_msg}"')
    else:
        widget.props(remove="error error-message")


def set_widget_hint(widget: Any, hint_msg: str | None) -> None:
    if hint_msg:
        safe_msg = hint_msg.replace('"', "'")
        widget.props(f'hint="{safe_msg}"')
    else:
        widget.props(remove="hint")


def set_widget_bg_color(widget: Any, bg_color: str | None) -> None:
    if bg_color:
        widget.props(f'bg-color="{bg_color}"')
    else:
        widget.props(remove="bg-color")


def open_donor_note_dialog(target_widget: Any, widgets: dict[str, Any]) -> None:
    sublib_widget = widgets.get("sublib")
    initial_sublib = (
        ""
        if sublib_widget is None or sublib_widget.value is None
        else str(sublib_widget.value).strip()
    )
    today_iso = date.today().strftime("%Y-%m-%d")

    with ui.dialog() as dlg, ui.card().classes("w-[420px] max-w-full"):
        ui.label("Insert Donor Note").classes("text-subtitle1 text-weight-bold")
        sublib_input = (
            ui.input(label="Sublibrary (optional)", value=initial_sublib)
            .props("dense outlined clearable")
            .classes("w-full")
        )
        donor_input = (
            ui.input(label="Donor name", placeholder="anonymous")
            .props("dense outlined autofocus")
            .classes("w-full")
        )
        with (
            ui.input(label="Date", value=today_iso)
            .props("dense outlined")
            .classes("w-full") as date_input
        ):
            with date_input.add_slot("append"):
                with ui.icon("event").classes("cursor-pointer"):
                    with ui.menu() as date_menu:
                        ui.date().bind_value(date_input).on(
                            "update:model-value",
                            lambda _e: date_menu.close(),
                        )

        preview_label = ui.label().classes("text-caption text-grey-7")

        def _update_preview(_e: Any = None) -> None:
            preview_label.set_text(
                "Output: "
                + format_donor_note(
                    str(sublib_input.value or ""),
                    str(donor_input.value or ""),
                    str(date_input.value or ""),
                )
            )

        _update_preview()
        sublib_input.on_value_change(_update_preview)
        donor_input.on_value_change(_update_preview)
        date_input.on_value_change(_update_preview)

        def _confirm() -> None:
            note = format_donor_note(
                str(sublib_input.value or ""),
                str(donor_input.value or ""),
                str(date_input.value or ""),
            )
            current_val = (
                "" if target_widget.value is None else str(target_widget.value)
            )
            target_widget.set_value(append_snippet(current_val, note))
            dlg.close()

        with ui.row().classes("w-full justify-end gap-2 mt-2"):
            ui.button("Cancel", on_click=dlg.close).props("flat")
            ui.button("Insert", on_click=_confirm).props("color=primary")

    dlg.open()


def attach_field_trait_icons(
    *,
    col_name: str,
    widget: Any,
    hint_specs: list[HintSpec],
    snippet_specs: list[SnippetSpec],
    widgets: dict[str, Any],
    hint_toggle_updaters: dict[str, list[Callable[[str], None]]],
) -> None:
    with widget.add_slot("append"):
        with ui.row().classes("items-center gap-0.5 no-wrap"):
            for spec in hint_specs:
                btn = (
                    ui.button(icon=spec.icon)
                    .props("flat dense round size=xs")
                    .classes("text-grey-6 hover:text-primary")
                )
                btn.tooltip(spec.tooltip)

                if spec.mode == "toggle_prefix":

                    def _update_visual(
                        val: str,
                        b: ui.button = btn,
                        marker: str = spec.text,
                    ) -> None:
                        if has_prefix_marker(val, marker):
                            b.classes(add="text-primary", remove="text-grey-6")
                        else:
                            b.classes(add="text-grey-6", remove="text-primary")

                    hint_toggle_updaters.setdefault(col_name, []).append(
                        _update_visual
                    )

                    def _on_toggle(
                        _e: Any,
                        w: Any = widget,
                        marker: str = spec.text,
                        upd: Callable[[str], None] = _update_visual,
                    ) -> None:
                        cur = "" if w.value is None else str(w.value)
                        new_val, _ = toggle_prefix_marker(cur, marker)
                        w.set_value(new_val)
                        upd(new_val)

                    btn.on_click(_on_toggle)
                else:
                    btn.on("mousedown.prevent", lambda: None)

                    async def _on_insert_cursor(
                        _e: Any,
                        w: Any = widget,
                        insertion: str = spec.text,
                    ) -> None:
                        start: int | None = None
                        end: int | None = None
                        try:
                            sel = await ui.run_javascript(
                                f"""
                                (() => {{
                                    const root = document.getElementById({w.html_id!r});
                                    const inp = root ? root.querySelector('input, textarea') : null;
                                    if (!inp) return null;
                                    return [inp.selectionStart, inp.selectionEnd];
                                }})()
                                """,
                                timeout=1.0,
                            )
                            if isinstance(sel, list) and len(sel) == 2:
                                start = int(sel[0]) if sel[0] is not None else None
                                end = int(sel[1]) if sel[1] is not None else None
                        except Exception:
                            start, end = None, None

                        cur = "" if w.value is None else str(w.value)
                        new_val, new_pos = insert_at_cursor(
                            cur, insertion, start, end
                        )
                        w.set_value(new_val)
                        try:
                            await ui.run_javascript(
                                f"""
                                (() => {{
                                    const root = document.getElementById({w.html_id!r});
                                    const inp = root ? root.querySelector('input, textarea') : null;
                                    if (!inp) return;
                                    inp.focus();
                                    inp.setSelectionRange({new_pos}, {new_pos});
                                }})()
                                """,
                                timeout=1.0,
                            )
                        except Exception:
                            pass

                    btn.on_click(_on_insert_cursor)

            for s_spec in snippet_specs:
                s_btn = (
                    ui.button(icon=s_spec.icon)
                    .props("flat dense round size=xs")
                    .classes("text-grey-6 hover:text-primary")
                )
                s_btn.tooltip(s_spec.tooltip)
                if s_spec.handler == "donor_note":
                    s_btn.on_click(
                        lambda _e, w=widget: open_donor_note_dialog(w, widgets)
                    )
