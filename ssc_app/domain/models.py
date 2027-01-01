from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
import math
from pathlib import Path
from typing import Any, Literal, Self, cast, overload

import yaml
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
    initials: str = ""
    email: str = ""
    groups: frozenset[str] = frozenset()

    def can_review(self, reviewer_group: str) -> bool:
        return reviewer_group in self.groups


class FileRecord(BaseModel):
    file_id: str
    owner_id: str
    filename: str
    status: WorkflowStatus = WorkflowStatus.DRAFT
    updated_at: datetime
    size_bytes: int = 0

MARC_INPUT_FIELDS: frozenset[str] = frozenset(
    {
        "sublib",
        "langs",
        "isbn",
        "title",
        "tr_title",
        "subtitle",
        "tr_subtitle",
        "parallel_title",
        "tr_parallel_title",
        "parallel_subtitle",
        "tr_parallel_subtitle",
        "country_name",
        "place",
        "publisher",
        "pub_year",
        "copyright",
        "pagination",
        "size",
        "illustrations",
        "series_title",
        "series_enum",
        "volume",
        "notes",
        "sales_code",
        "sale_dates",
        "hol_notes",
        "donation",
        "barcode",
        "authors",
        "artist",
        "call_number",
    }
)


@dataclass(frozen=True)
class ColumnInfo:
    number: int
    row_span: int
    col_span: int
    start_row: int
    start_col: int
    widget_type: str
    name: str
    title: str
    traits: tuple[str, ...]
    marc_field: str = ""


class Columns:
    def __init__(self, rows: Iterable[Sequence[Any]]) -> None:
        # Column values: row_span, col_span, start_row, start_col, widget-type, name, title, [traits], [marc_field]
        self._columns = tuple(
            ColumnInfo(
                number,
                values[0],
                values[1],
                values[2],
                values[3],
                values[4],
                values[5],
                values[6],
                tuple(values[7]),
                str(values[8]).strip() if len(values) > 8 and values[8] is not None else "",
            )
            for number, values in enumerate(rows)
        )
        self._by_name = {col.name: col for col in self._columns}

    @overload
    def __getitem__(self, key: str) -> ColumnInfo: ...

    @overload
    def __getitem__(self, key: int) -> ColumnInfo: ...

    def __getitem__(self, key: str | int) -> ColumnInfo:
        if isinstance(key, str):
            return self._by_name[key]
        return self._columns[key]

    def __iter__(self) -> Iterator[ColumnInfo]:
        return iter(self._columns)

    def __len__(self) -> int:
        return len(self._columns)


@dataclass(frozen=True)
class GuiSettings:
    column_count: int
    nav_position: Literal["top", "bottom", "left", "right"]
    help_position: Literal["left", "right", "bottom"]
    show_table_view: bool
    enable_marc: bool
    columns: Columns


ValidationKind = Literal["isbn", "barcode", "ou_id", "year", "date", "int"]
VALIDATION_KINDS: frozenset[str] = frozenset({"isbn", "barcode", "ou_id", "year", "date", "int"})

TraitKind = Literal["flag", "validation_kind", "validation_modifier", "prefix"]


@dataclass(frozen=True)
class TraitSpec:
    key: str
    kind: TraitKind
    label: str
    description: str = ""
    ui_group: Literal[
        "flag", "validation", "diagnostic", "auto_fill", "combo", "function", "hint", "snippet"
    ] = "flag"
    implemented: bool = True


FLAG_TRAITS: tuple[TraitSpec, ...] = (
    TraitSpec("req", "flag", "Required (req)", "Field must be non-empty."),
    TraitSpec("unique", "flag", "Unique", "Value must be unique across records."),
    TraitSpec("clear", "flag", "Clear on new", "Clear field when creating a new record."),
    TraitSpec(
        "ignore",
        "flag",
        "Ignore",
        "Skip editor validation and MARC export when value begins with @@ignore.",
    ),
)

VALIDATION_MODIFIER_TRAITS: tuple[TraitSpec, ...] = (
    TraitSpec(
        "multi",
        "validation_modifier",
        "Multi",
        "Allow multiple values separated by spaces, ', ', or '/'.",
        ui_group="validation",
    ),
    TraitSpec(
        "unsure",
        "validation_modifier",
        "Unsure (?)",
        "Allow '?' and spaces for uncertain values.",
        ui_group="validation",
    ),
)

PREFIX_TRAITS: tuple[TraitSpec, ...] = (
    TraitSpec(
        "diagnostic_",
        "prefix",
        "Contains text (diagnostic_...)",
        "Header substring match for pattern detection.",
        ui_group="diagnostic",
    ),
    TraitSpec(
        "fill_",
        "prefix",
        "Auto-fill on new (fill_...)",
        "Default value when creating a new record.",
        ui_group="auto_fill",
    ),
    TraitSpec(
        "parent_",
        "prefix",
        "Parent combo (parent_...)",
        "Parent combo box for dependent options.",
        ui_group="combo",
    ),
    TraitSpec(
        "fn_",
        "prefix",
        "Special functions (fn_...)",
        "Special field functions triggered on validation/save.",
        ui_group="function",
    ),
    TraitSpec(
        "hint_",
        "prefix",
        "Field hints (hint_...)",
        "Inline editor button that inserts or toggles MARC hint markers.",
        ui_group="hint",
    ),
    TraitSpec(
        "snippet_",
        "prefix",
        "Field snippets (snippet_...)",
        "Inline editor button that opens a snippet builder dialog.",
        ui_group="snippet",
    ),
)

DIAGNOSTIC_EXACT_TRAIT = TraitSpec(
    "diagnostic",
    "flag",
    "Exact header (diagnostic)",
    "Exact header match for pattern detection.",
    ui_group="diagnostic",
)

TRAIT_SPECS: tuple[TraitSpec, ...] = (
    *FLAG_TRAITS,
    *VALIDATION_MODIFIER_TRAITS,
    DIAGNOSTIC_EXACT_TRAIT,
    *PREFIX_TRAITS,
)

FLAG_TRAIT_KEYS: frozenset[str] = frozenset(t.key for t in FLAG_TRAITS)
KNOWN_SINGLE_TRAITS: frozenset[str] = (
    frozenset(t.key for t in TRAIT_SPECS if t.kind != "prefix") | VALIDATION_KINDS
)
KNOWN_PREFIX_TRAITS: tuple[str, ...] = tuple(
    t.key for t in TRAIT_SPECS if t.kind == "prefix"
)


def is_known_trait(trait: str) -> bool:
    return trait in KNOWN_SINGLE_TRAITS or any(
        trait.startswith(prefix) for prefix in KNOWN_PREFIX_TRAITS
    )


def parse_special_function_spec(spec: str) -> tuple[str, str | None]:
    raw = spec.strip()
    if not raw:
        raise ValueError("Special function specification cannot be empty")
    if ":" not in raw:
        return raw, None
    fn_name, arg = raw.split(":", 1)
    fn_name = fn_name.strip()
    arg = arg.strip()
    if not fn_name or not arg:
        raise ValueError(
            f"Invalid special function specification {spec!r}; expected 'name' or 'name:arg'"
        )
    return fn_name, arg


@dataclass(frozen=True)
class FieldValidationRule:
    kind: ValidationKind
    multi: bool = False
    unsure: bool = False


@dataclass(frozen=True)
class ValidationSettings:
    required_fields: frozenset[str]
    field_rules: dict[str, FieldValidationRule]
    unique_cols: frozenset[str]
    ignore_fields: frozenset[str]
    diagnostic_columns: frozenset[str]
    clear_on_new: frozenset[str]
    auto_fill_on_new: dict[str, str]
    special_functions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    diagnostic_patterns: dict[str, str] = field(default_factory=dict)
    parent_combos: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_columns(cls, columns: Columns) -> Self:
        required: set[str] = set()
        field_rules: dict[str, FieldValidationRule] = {}
        unique: set[str] = set()
        ignore: set[str] = set()
        diagnostic: set[str] = set()
        diagnostic_patterns: dict[str, str] = {}
        clear: set[str] = set()
        auto_fill: dict[str, str] = {}
        special_functions: dict[str, tuple[str, ...]] = {}
        parent_combos: dict[str, str] = {}

        for col in columns:
            kinds: list[ValidationKind] = []
            fn_specs: list[str] = []
            multi = False
            unsure = False
            for trait in col.traits:
                if trait == "req":
                    required.add(col.name)
                elif trait == "unique":
                    unique.add(col.name)
                elif trait == "ignore":
                    ignore.add(col.name)
                elif trait == "diagnostic":
                    diagnostic.add(col.name)
                elif trait.startswith("diagnostic_"):
                    needle = trait.removeprefix("diagnostic_").replace("_", " ").strip()
                    if not needle:
                        raise ValueError(
                            f"Column {col.name!r} has an empty 'diagnostic_' trait"
                        )
                    diagnostic.add(col.name)
                    diagnostic_patterns[col.name] = needle
                elif trait == "clear":
                    clear.add(col.name)
                elif trait.startswith("fill_"):
                    auto_fill[col.name] = trait.removeprefix("fill_").replace("_", " ")
                elif trait.startswith("fn_"):
                    raw_spec = trait.removeprefix("fn_")
                    if not raw_spec.strip():
                        raise ValueError(
                            f"Column {col.name!r} has an empty 'fn_' trait"
                        )
                    fn_name, fn_arg = parse_special_function_spec(raw_spec)
                    fn_specs.append(f"{fn_name}:{fn_arg}" if fn_arg is not None else fn_name)
                elif trait.startswith("parent_"):
                    parent_col = trait.removeprefix("parent_").strip()
                    if not parent_col:
                        raise ValueError(
                            f"Column {col.name!r} has an empty 'parent_' trait"
                        )
                    parent_combos[col.name] = parent_col
                elif trait in VALIDATION_KINDS:
                    kinds.append(cast(ValidationKind, trait))
                elif trait == "multi":
                    multi = True
                elif trait == "unsure":
                    unsure = True

            if len(kinds) > 1:
                raise ValueError(
                    f"Column {col.name!r} has multiple validation types: {kinds}"
                )
            if (multi or unsure) and not kinds:
                raise ValueError(
                    f"Column {col.name!r} has 'multi'/'unsure' without a validation type"
                )
            if kinds:
                field_rules[col.name] = FieldValidationRule(
                    kind=kinds[0],
                    multi=multi,
                    unsure=unsure,
                )
            if fn_specs:
                special_functions[col.name] = tuple(fn_specs)

        return cls(
            required_fields=frozenset(required),
            field_rules=field_rules,
            unique_cols=frozenset(unique),
            ignore_fields=frozenset(ignore),
            diagnostic_columns=frozenset(diagnostic),
            clear_on_new=frozenset(clear),
            auto_fill_on_new=auto_fill,
            special_functions=special_functions,
            diagnostic_patterns=diagnostic_patterns,
            parent_combos=parent_combos,
        )


@dataclass(frozen=True)
class PatternSettings:
    name: str
    gui: GuiSettings
    validation: ValidationSettings
    mandatory_marc_fields: dict[str, bool] = field(default_factory=dict)
    help_file: Path | None = None
    combos: dict[str, tuple[str, ...]] | None = None
    editable: bool = True

    @classmethod
    def from_yaml(
        cls,
        path: Path,
        *,
        help_file: Path | None = None,
        combo_file: Path | None = None,
    ) -> Self:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        pattern = raw["pattern"]
        raw_gui = pattern["gui"]
        columns = Columns(raw_gui["column_info"])

        gui = GuiSettings(
            column_count=raw_gui["column_count"],
            nav_position=raw_gui["nav_position"],
            help_position=raw_gui["help_position"],
            show_table_view=raw_gui["show_table_view"],
            enable_marc=raw_gui["enable_marc"],
            columns=columns,
        )
        validation = ValidationSettings.from_columns(columns)

        if gui.enable_marc:
            for col in columns:
                if col.marc_field == "ignore":
                    continue
                target = col.marc_field or col.name
                if target not in MARC_INPUT_FIELDS:
                    raise ValueError(
                        f"Column {col.name!r} maps to unknown MARC field {target!r}"
                    )

        raw_marc = raw.get("mandatory_marc_fields", {})
        mandatory_marc = {
            str(tag).zfill(3): bool(is_mandatory)
            for tag, is_mandatory in raw_marc.items()
        }

        combos: dict[str, tuple[str, ...]] | None = None
        if combo_file is not None:
            raw_combos = yaml.safe_load(combo_file.read_text(encoding="utf-8")) or {}
            combos = {
                str(col_name): tuple(str(opt) for opt in options)
                for col_name, options in raw_combos.items()
            }

        return cls(
            name=pattern["name"],
            gui=gui,
            validation=validation,
            mandatory_marc_fields=mandatory_marc,
            help_file=help_file,
            combos=combos,
            editable=bool(pattern.get("editable", True)),
        )

    @classmethod
    def for_unknown_columns(cls, headers: Sequence[str]) -> Self:
        total = max(1, len(headers))
        grid_cols = max(1, math.ceil(math.sqrt(total / 2)))
        rows = [
            [
                1,
                1,
                idx // grid_cols,
                idx % grid_cols,
                "text",
                f"col_{idx + 1}",
                header.strip() if header.strip() else f"Column {idx + 1}",
                (),
            ]
            for idx, header in enumerate(headers)
        ]
        columns = Columns(rows)
        gui = GuiSettings(
            column_count=grid_cols,
            nav_position="bottom",
            help_position="right",
            show_table_view=False,
            enable_marc=False,
            columns=columns,
        )
        validation = ValidationSettings.from_columns(columns)
        return cls(
            name="unknown",
            gui=gui,
            validation=validation,
        )

    def to_yaml_dict(self) -> dict[str, Any]:
        col_rows: list[list[Any]] = []
        for col in self.gui.columns:
            entry: list[Any] = [
                col.row_span,
                col.col_span,
                col.start_row,
                col.start_col,
                col.widget_type,
                col.name,
                col.title,
                list(col.traits),
            ]
            if col.marc_field:
                entry.append(col.marc_field)
            col_rows.append(entry)

        data: dict[str, Any] = {
            "pattern": {
                "name": self.name,
                "editable": self.editable,
                "gui": {
                    "column_count": self.gui.column_count,
                    "nav_position": self.gui.nav_position,
                    "help_position": self.gui.help_position,
                    "show_table_view": self.gui.show_table_view,
                    "enable_marc": self.gui.enable_marc,
                    "column_info": col_rows,
                },
            }
        }
        if self.mandatory_marc_fields:
            data["mandatory_marc_fields"] = dict(self.mandatory_marc_fields)
        return data

    def save_yaml(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            yaml.safe_dump(self.to_yaml_dict(), sort_keys=False),
            encoding="utf-8",
        )


@dataclass(frozen=True)
class AllPatterns:
    _patterns: dict[str, PatternSettings]

    def __getitem__(self, name: str) -> PatternSettings:
        return self._patterns[name]

    def __setitem__(self, name: str, settings: PatternSettings) -> None:
        self._patterns[name] = settings

    def __delitem__(self, name: str) -> None:
        del self._patterns[name]

    def __contains__(self, name: object) -> bool:
        return name in self._patterns

    def __iter__(self) -> Iterator[str]:
        return iter(self._patterns)

    def __len__(self) -> int:
        return len(self._patterns)

    def keys(self) -> Iterable[str]:
        return self._patterns.keys()

    def values(self) -> Iterable[PatternSettings]:
        return self._patterns.values()

    def items(self) -> Iterable[tuple[str, PatternSettings]]:
        return self._patterns.items()

    @classmethod
    def from_directory(cls, directory: Path) -> Self:
        grouped: dict[str, dict[str, Path]] = {}

        for path in sorted(directory.iterdir()):
            if not path.is_file() or "_" not in path.stem:
                continue
            pattern_name, kind = path.stem.rsplit("_", 1)
            if kind not in {"settings", "help", "combo"}:
                continue
            grouped.setdefault(pattern_name, {})[kind] = path

        patterns: dict[str, PatternSettings] = {}
        for pattern_name, files in grouped.items():
            settings_path = files.get("settings")
            if settings_path is None:
                continue
            settings = PatternSettings.from_yaml(
                settings_path,
                help_file=files.get("help"),
                combo_file=files.get("combo"),
            )
            if settings.name != pattern_name:
                raise ValueError(
                    f"Pattern name mismatch in {settings_path.name}: "
                    f"filename indicates {pattern_name!r}, YAML has {settings.name!r}"
                )
            patterns[pattern_name] = settings

        return cls(_patterns=patterns)


def load_user_patterns(
    base_patterns: AllPatterns,
    user_patterns_dir: Path | None,
) -> AllPatterns:
    merged: dict[str, PatternSettings] = dict(base_patterns.items())
    if user_patterns_dir is not None and user_patterns_dir.exists():
        user_patterns = AllPatterns.from_directory(user_patterns_dir)
        for name, settings in user_patterns.items():
            merged[name] = settings
    return AllPatterns(_patterns=merged)


@dataclass
class SessionConfig:
    pattern_name: str = "unknown"
    settings: PatternSettings | None = None
    nav_position: Literal["top", "bottom", "left", "right"] = "bottom"
    help_position: Literal["left", "right", "bottom"] = "right"
    records: list[dict[str, str]] = field(default_factory=list)
    source_filename: str | None = None
    owner_id: str = ""

    @classmethod
    def from_settings(
        cls,
        settings: PatternSettings,
        records: list[dict[str, str]] | None = None,
        source_filename: str | None = None,
        owner_id: str = "",
    ) -> Self:
        return cls(
            pattern_name=settings.name,
            settings=settings,
            nav_position=settings.gui.nav_position,
            help_position=settings.gui.help_position,
            records=list(records) if records is not None else [],
            source_filename=source_filename,
            owner_id=owner_id,
        )
