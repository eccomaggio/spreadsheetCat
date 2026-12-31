from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
import re

from ssc_app.domain.models import (
    FieldValidationRule,
    ValidationKind,
    ValidationSettings,
    parse_special_function_spec,
)

_ISBN_RE = re.compile(r"(?:\d{9}[\dXx]|\d{13})")
_BARCODE_RE = re.compile(r"[367]\d{8}")
_OU_ID_RE = re.compile(r"[24]\d{8}")
_YEAR_RE = re.compile(r"\d{4}")
_DATE_RE = re.compile(r"\d{8}")
_INT_RE = re.compile(r"-?\d+")
_MULTI_SPLIT_RE = re.compile(r"\s*,\s*|\s*/\s*|\s+")
_IGNORE_PREFIX_RE = re.compile(r"^\s*@@ignore\b", re.IGNORECASE)


def is_record_ignored(
    record: Mapping[str, str], settings: ValidationSettings
) -> bool:
    for field_name in settings.ignore_fields:
        value = record.get(field_name) or ""
        if _IGNORE_PREFIX_RE.match(value):
            return True
    return False


def _validate_single_token(
    token: str, kind: ValidationKind, *, unsure: bool
) -> str | None:
    candidate = re.sub(r"[?\s]+", "", token) if unsure else token
    if not candidate:
        return f"Invalid {kind} value."

    if kind == "isbn":
        normalized = candidate.replace("-", "")
        if not _ISBN_RE.fullmatch(normalized):
            return "ISBN must be 10 or 13 digits."
        return None

    if kind == "barcode":
        if not _BARCODE_RE.fullmatch(candidate):
            return "Barcode must be 9 digits beginning with 3, 6, or 7."
        return None

    if kind == "ou_id":
        if not _OU_ID_RE.fullmatch(candidate):
            return "OU ID must be 9 digits beginning with 2 or 4."
        return None

    if kind == "year":
        if not _YEAR_RE.fullmatch(candidate):
            return "Year must be 4 digits (YYYY)."
        return None

    if kind == "date":
        if not _DATE_RE.fullmatch(candidate):
            return "Date must be in YYYYMMDD format."
        try:
            datetime.strptime(candidate, "%Y%m%d")
        except ValueError:
            return "Date must be a valid YYYYMMDD calendar date."
        return None

    if kind == "int":
        if not _INT_RE.fullmatch(candidate):
            return "Value must be an integer."
        return None

    return None


def validate_field_value(value: str, rule: FieldValidationRule) -> str | None:
    stripped = value.strip()
    if not stripped:
        return None

    if rule.multi:
        tokens = _MULTI_SPLIT_RE.split(stripped)
        for token in tokens:
            if not token:
                return f"Invalid {rule.kind} list formatting."
            if err := _validate_single_token(token, rule.kind, unsure=rule.unsure):
                return err
        return None

    return _validate_single_token(stripped, rule.kind, unsure=rule.unsure)


def validate_record(
    record: Mapping[str, str], settings: ValidationSettings
) -> dict[str, str]:
    errors: dict[str, str] = {}

    for field_name in settings.required_fields:
        value = (record.get(field_name) or "").strip()
        if not value:
            errors[field_name] = "This field is required."

    for field_name, rule in settings.field_rules.items():
        if field_name in errors:
            continue
        value = (record.get(field_name) or "").strip()
        if not value:
            continue
        if err := validate_field_value(value, rule):
            errors[field_name] = err

    return errors


def validate_records(
    records: Sequence[Mapping[str, str]], settings: ValidationSettings
) -> dict[int, dict[str, str]]:
    return {
        idx: row_errs
        for idx, row_data in enumerate(records)
        if (row_errs := validate_record(row_data, settings))
    }


def validate_unique_fields(
    record: Mapping[str, str],
    other_records: Iterable[Mapping[str, str]],
    unique_cols: Iterable[str],
) -> dict[str, str]:
    errors: dict[str, str] = {}
    unique_list = tuple(unique_cols)
    if not unique_list:
        return errors

    seen_by_col: dict[str, set[str]] = {col: set() for col in unique_list}
    for other in other_records:
        for col in unique_list:
            other_val = (other.get(col) or "").strip()
            if other_val:
                seen_by_col[col].add(other_val)

    for col in unique_list:
        val = (record.get(col) or "").strip()
        if val and val in seen_by_col[col]:
            errors[col] = "Duplicate value; must be unique across records."

    return errors


def _ordinal_day(day: int) -> str:
    if 11 <= (day % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def format_date_hint(value: str, rule: FieldValidationRule) -> str | None:
    if rule.kind != "date":
        return None
    stripped = value.strip()
    if not stripped or validate_field_value(stripped, rule) is not None:
        return None

    first_token = _MULTI_SPLIT_RE.split(stripped)[0] if rule.multi else stripped
    if rule.unsure:
        first_token = re.sub(r"[?\s]+", "", first_token)

    try:
        dt = datetime.strptime(first_token, "%Y%m%d")
    except ValueError:
        return None
    return f"{_ordinal_day(dt.day)} {dt.strftime('%B')}, {dt.year}"


def _isbn_group_publisher_len(group: str, rest: str) -> int | None:
    if group == "0":
        n = int(rest[:7])
        if n <= 1999999:
            return 2
        if n <= 6999999:
            return 3
        if n <= 8499999:
            return 4
        if n <= 8999999:
            return 5
        if n <= 9499999:
            return 6
        return 7
    if group == "1":
        n = int(rest[:7])
        if n <= 999999:
            return 2
        if n <= 3999999:
            return 3
        if n <= 5499999:
            return 4
        if n <= 8697999:
            return 5
        if n <= 9989999:
            return 6
        return 7
    return None


def _format_isbn10_core(core: str) -> str:
    group = core[0]
    body = core[1:-1]
    check = core[-1]
    pub_len = _isbn_group_publisher_len(group, body)
    if pub_len is not None and pub_len < len(body):
        return f"{group}-{body[:pub_len]}-{body[pub_len:]}-{check}"
    return f"{group}-{body}-{check}"


def format_isbn_hint(value: str, rule: FieldValidationRule) -> str | None:
    if rule.kind != "isbn":
        return None
    stripped = value.strip()
    if not stripped or validate_field_value(stripped, rule) is not None:
        return None

    normalized = stripped.replace("-", "").upper()
    if len(normalized) == 10:
        return _format_isbn10_core(normalized)
    if len(normalized) == 13 and normalized[:3] in {"978", "979"}:
        return f"{normalized[:3]}-{_format_isbn10_core(normalized[3:])}"
    return None


def format_field_hint(value: str, rule: FieldValidationRule) -> str | None:
    if rule.kind == "date":
        return format_date_hint(value, rule)
    if rule.kind == "isbn":
        return format_isbn_hint(value, rule)
    return None


SpecialFieldFn = Callable[
    [str, Mapping[str, str], ValidationSettings, str | None],
    dict[str, str],
]


def send_year(
    source_col: str,
    record: Mapping[str, str],
    settings: ValidationSettings,
    target_col: str | None = None,
) -> dict[str, str]:
    dest_col = (target_col or "pub_year").strip()
    if not dest_col or (record.get(dest_col) or "").strip():
        return {}
    source_val = (record.get(source_col) or "").strip()
    if not source_val:
        return {}
    rule = settings.field_rules.get(source_col)
    if rule is not None and validate_field_value(source_val, rule) is not None:
        return {}
    first_token = (
        _MULTI_SPLIT_RE.split(source_val)[0]
        if rule is not None and rule.multi
        else source_val
    )
    if rule is not None and rule.unsure:
        first_token = re.sub(r"[?\s]+", "", first_token)
    if len(first_token) >= 4 and first_token[:4].isdigit():
        return {dest_col: first_token[:4]}
    return {}


SPECIAL_FIELD_FUNCTIONS: dict[str, SpecialFieldFn] = {
    "send_year": send_year,
    "send_to_pub_year": send_year,
}


def apply_special_functions(
    record: dict[str, str],
    settings: ValidationSettings,
    *,
    source_field: str | None = None,
) -> dict[str, str]:
    changed: dict[str, str] = {}
    if not settings.special_functions:
        return changed

    if source_field is not None:
        if source_field not in settings.special_functions:
            return changed
        field_names: tuple[str, ...] = (source_field,)
    else:
        field_names = tuple(settings.special_functions)

    for col_name in field_names:
        for fn_spec in settings.special_functions[col_name]:
            fn_name, fn_arg = parse_special_function_spec(fn_spec)
            fn = SPECIAL_FIELD_FUNCTIONS.get(fn_name)
            if fn is None:
                raise ValueError(f"Unknown special validation function: {fn_name!r}")
            updates = fn(col_name, record, settings, fn_arg)
            for target_col, new_val in updates.items():
                if new_val != record.get(target_col, ""):
                    record[target_col] = new_val
                    changed[target_col] = new_val

    return changed
