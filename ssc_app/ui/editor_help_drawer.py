from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Literal

from nicegui import ui

from ssc_app.domain.models import PatternSettings
from ssc_app.ports.exporter import RecordExporter


def resolve_help_side(help_position: str) -> Literal["left", "right"]:
    return "left" if help_position == "left" else "right"


def resolve_help_file(settings: PatternSettings) -> Path | None:
    if settings.help_file is not None and settings.help_file.is_file():
        return settings.help_file
    fallback = (
        Path(__file__).resolve().parent.parent
        / "pattern_data"
        / "unknown_help.html"
    )
    if fallback.is_file():
        return fallback
    return None


def load_help_html(settings: PatternSettings) -> str | None:
    help_path = resolve_help_file(settings)
    if help_path is None:
        return None
    return help_path.read_text(encoding="utf-8")


class HelpMrkDrawer:
    """Encapsulates the editor Help & MARC (.mrk) preview drawer."""

    def __init__(
        self,
        settings: PatternSettings,
        exporter: RecordExporter,
        *,
        get_current_idx: Callable[[], int],
        is_draft: Callable[[], bool],
        get_marc_index_map: Callable[[], dict[int, int]],
    ) -> None:
        self._get_current_idx = get_current_idx
        self._is_draft = is_draft
        self._get_marc_index_map = get_marc_index_map
        self.has_exported_marc = False
        self.last_focused_field: str | None = None

        help_side = resolve_help_side(settings.gui.help_position)
        self.help_html = load_help_html(settings)

        if help_side == "left":
            self.drawer: ui.left_drawer | ui.right_drawer = (
                ui.left_drawer(value=False, fixed=False)
                .props("width=420")
                .classes("bg-grey-1 border-r")
            )
        else:
            self.drawer = (
                ui.right_drawer(value=False, fixed=False)
                .props("width=420")
                .classes("bg-grey-1 border-l")
            )

        with self.drawer:
            with ui.row().classes("w-full items-center justify-between px-3 pt-2"):
                if settings.gui.enable_marc:
                    self.drawer_mode: ui.toggle | None = ui.toggle(
                        {"help": "Help", "mrk": "MARC (.mrk)"}, value="help"
                    ).props("dense no-caps unelevated")
                else:
                    self.drawer_mode = None
                    ui.label("Help").classes("text-subtitle1 text-weight-bold")
                ui.button(icon="close", on_click=self.drawer.toggle).props(
                    "flat dense round"
                )

            with ui.column().classes("w-full flex-1 gap-0") as self.help_pane:
                if self.help_html is not None:
                    help_frame = (
                        ui.element("iframe")
                        .props('id="ssc-pattern-help-frame"')
                        .classes("w-full flex-1 border-0")
                        .style("height: calc(100vh - 64px);")
                    )
                    help_frame._props["srcdoc"] = self.help_html
                else:
                    ui.label("No help file is available for this pattern.").classes(
                        "text-body2 text-grey-7 p-3"
                    )

            with ui.column().classes("w-full flex-1 p-2 gap-1") as self.mrk_pane:
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    self.mrk_filename_label = ui.label(
                        "No .mrk file generated yet."
                    ).classes("text-caption text-grey-7")
                    self.mrk_view_toggle = ui.toggle(
                        {"pretty": "Pretty", "raw": "Raw"}, value="pretty"
                    ).props("dense no-caps unelevated")
                self.mrk_stale_badge = (
                    ui.badge(
                        "Out of date — click Save as MARC 21 to refresh",
                        color="warning",
                    )
                    .props("outline")
                    .classes("self-start")
                )
                self.mrk_stale_badge.visible = False

                self.mrk_pretty_frame = (
                    ui.element("iframe")
                    .props('id="ssc-mrk-pretty-frame"')
                    .classes("w-full flex-1 border rounded bg-white")
                    .style("height: calc(100vh - 132px);")
                )
                self.mrk_pretty_frame._props["srcdoc"] = exporter.render_preview_html(
                    ""
                )

                with (
                    ui.scroll_area()
                    .classes("w-full flex-1 border rounded bg-white p-2")
                    .style("height: calc(100vh - 132px);")
                ) as self.mrk_raw_scroll:
                    self.mrk_raw_label = (
                        ui.label("")
                        .classes("text-xs text-grey-9")
                        .style(
                            "white-space: pre-wrap; "
                            "font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;"
                        )
                    )
                self.mrk_raw_scroll.visible = False
            self.mrk_pane.visible = False

        self.mrk_view_toggle.on_value_change(
            lambda e: self.set_mrk_view(str(e.value or "pretty"))
        )
        if self.drawer_mode is not None:
            self.drawer_mode.on_value_change(
                lambda e: self.set_drawer_mode(str(e.value or "help"))
            )

    def mark_mrk_stale(self) -> None:
        if self.has_exported_marc:
            self.mrk_stale_badge.visible = True

    def set_mrk_view(self, view: str) -> None:
        is_pretty = view == "pretty"
        self.mrk_pretty_frame.visible = is_pretty
        self.mrk_raw_scroll.visible = not is_pretty
        if self.mrk_view_toggle.value != view:
            self.mrk_view_toggle.value = view
        if (
            is_pretty
            and self.drawer.value
            and self.mrk_pane.visible
            and not self._is_draft()
        ):
            self.scroll_mrk_to_record(self._get_current_idx())

    def scroll_mrk_to_record(self, target_idx: int) -> None:
        if (
            not self.drawer.value
            or not self.mrk_pane.visible
            or not self.mrk_pretty_frame.visible
        ):
            return
        export_idx = self._get_marc_index_map().get(target_idx)
        target_id_js = (
            f'doc.getElementById("mrk-rec-{export_idx}")'
            if export_idx is not None
            else "null"
        )
        ui.run_javascript(f"""
            try {{
                const frame = document.getElementById("ssc-mrk-pretty-frame");
                const doc = frame && (frame.contentDocument || (frame.contentWindow && frame.contentWindow.document));
                if (doc) {{
                    doc.querySelectorAll(".mrk-record-active").forEach((el) => {{
                        el.classList.remove("mrk-record-active");
                    }});
                    const target = {target_id_js};
                    if (target) {{
                        target.classList.add("mrk-record-active");
                        target.scrollIntoView({{ behavior: "smooth", block: "start" }});
                    }}
                }}
            }} catch (_err) {{}}
        """)

    def set_drawer_mode(self, mode: str) -> None:
        is_mrk = mode == "mrk"
        self.help_pane.visible = not is_mrk
        self.mrk_pane.visible = is_mrk
        if self.drawer_mode is not None and self.drawer_mode.value != mode:
            self.drawer_mode.value = mode
        if is_mrk and not self._is_draft():
            self.scroll_mrk_to_record(self._get_current_idx())

    def scroll_help_to_field(self, field_name: str) -> None:
        self.last_focused_field = field_name
        if not self.drawer.value or self.help_html is None:
            return
        ui.run_javascript(f"""
            try {{
                const frame = document.getElementById("ssc-pattern-help-frame");
                const doc = frame && (frame.contentDocument || (frame.contentWindow && frame.contentWindow.document));
                if (doc) {{
                    doc.querySelectorAll(".active-help-heading").forEach((el) => {{
                        el.classList.remove("active-help-heading");
                    }});
                    doc.querySelectorAll(".active-help-body").forEach((el) => {{
                        el.classList.remove("active-help-body");
                    }});
                    const target = doc.getElementById({field_name!r});
                    if (target) {{
                        const heading = target.tagName === "H2" ? target : (target.closest("h2") || target);
                        heading.classList.add("active-help-heading");
                        let sibling = heading.nextElementSibling;
                        while (sibling && sibling.tagName !== "H2") {{
                            if (sibling.tagName !== "BR") {{
                                sibling.classList.add("active-help-body");
                            }}
                            sibling = sibling.nextElementSibling;
                        }}
                        heading.scrollIntoView({{ behavior: "smooth", block: "start" }});
                    }}
                }}
            }} catch (_err) {{}}
        """)

    def toggle_help_drawer(self) -> None:
        self.drawer.toggle()
        if self.drawer.value and self.last_focused_field is not None:
            self.scroll_help_to_field(self.last_focused_field)

    def update_mrk_output(
        self, mrk_filename: str, mrk_text: str, exporter: RecordExporter
    ) -> None:
        self.has_exported_marc = True
        self.mrk_stale_badge.visible = False
        self.mrk_filename_label.set_text(mrk_filename)
        self.mrk_raw_label.set_text(mrk_text)
        self.mrk_pretty_frame._props["srcdoc"] = exporter.render_preview_html(mrk_text)
        self.mrk_pretty_frame.update()

    def open_mrk_view(self) -> None:
        if not self.drawer.value:
            self.drawer.show()
        self.set_drawer_mode("mrk")
        self.set_mrk_view("pretty")
