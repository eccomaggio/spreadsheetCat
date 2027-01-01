from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import re

from pymarc import Field

from ssc_app.application.marc21.tables import (
    ISBD,
    code_by_city,
    code_by_country,
    code_by_state,
    code_can_be_expanded,
)
from ssc_app.domain.models import FieldValidationRule, PatternSettings
from ssc_app.domain.validation import validate_field_value

logger = logging.getLogger(__name__)


def emit_warning(message: str, warnings: list[str] | None = None) -> None:
    logger.warning(message)
    if warnings is not None:
        warnings.append(message)


@dataclass
class Title:
    original: str
    transliteration: str


@dataclass
class Record:
    id: int
    sublib: str
    langs: list[str]
    isbn: str
    title: Title
    tr_title: str
    subtitle: Title
    tr_subtitle: str
    parallel_title: Title
    tr_parallel_title: str
    parallel_subtitle: Title
    tr_parallel_subtitle: str
    country_name: str
    country_code: str
    state: str
    place: str
    publisher: str
    pub_year: str
    copyright: str
    pagination: str
    size: int
    illustrations: str
    series_title: str
    series_enum: str
    volume: str
    notes: str
    sales_code: str
    sale_dates: list[str]
    hol_notes: str
    donation: str
    barcode: str

    authors: list[tuple[str, str]]
    artist: str
    call_number: str

    pub_year_is_approx: bool
    pagination_is_approx: bool
    timestamp: datetime
    item_policy: str

    internal_link_number: int
    links: list[Field | None]


def flexible_split(raw: str, ignore_commas: bool = False) -> list[str]:
    processed: list[str] = []
    raw = raw.strip()
    if not raw:
        return processed
    big_delimiters = re.compile(r"[;/&|]")
    has_comma = False if ignore_commas else raw.find(",") >= 0
    has_big_delimiter = big_delimiters.search(raw) is not None
    if has_big_delimiter or has_comma:
        if has_big_delimiter:
            expanded = big_delimiters.split(raw)
        else:
            expanded = raw.split(",")
        processed = [el.strip() for el in expanded if el]
    else:
        processed = [raw]
    return processed


def norm_langs(raw: str, warnings: list[str] | None = None) -> list[str]:
    code_by_language = {
        "english": "eng",
        "chinese": "chi",
        "german": "ger",
        "italian": "ita",
        "spanish": "spa",
        "french": "fre",
        "swedish": "swe",
        "danish": "dan",
        "norwegian": "nor",
        "dutch": "dut",
        "japanese": "jpn",
        "korean": "kor",
    }
    list_of_language_codes = set(code_by_language.values())
    list_of_languages: list[str] = []
    languages: list[str] = re.split("[,/]", raw.replace(" ", "").lower())
    for language in languages:
        lang_code = code_by_language.get(language, "")
        if not lang_code and language in list_of_language_codes:
            lang_code = language
        if lang_code:
            list_of_languages.append(lang_code)
        else:
            emit_warning(
                f"{language} is not a recognised language; it has been passed on unchanged.",
                warnings,
            )
    return list_of_languages


def norm_location(name: str) -> str:
    name = name.strip()
    if not name:
        return ""
    wip = name.lower()
    for word in ["the", "of", "in", "and"]:
        regex = re.compile(rf"\b{re.escape(word)}\b")
        wip = re.sub(regex, "", wip)
    wip = re.sub(r"[\s\-\.'&]", "", wip)
    return wip


def norm_place(raw_places: str) -> list[str]:
    raw_places = raw_places.strip()
    if not raw_places:
        return []
    split_raw_places = raw_places.split(",")
    if len(split_raw_places) > 2:
        split_raw_places = split_raw_places[:2]
    city_and_or_state: list[str] = []
    for raw_place_name in split_raw_places:
        normed_place = norm_location(raw_place_name)
        if normed_place:
            city_and_or_state.append(raw_place_name.strip())
    return city_and_or_state


def check_country(country: str) -> str:
    return code_by_country.get(norm_location(country), "")


def check_state(state: str) -> str:
    return code_by_state.get(norm_location(state), "")


def check_city(place: str) -> str:
    return code_by_city.get(norm_location(place), "")


def get_city_and_state(place: str) -> tuple[str, str, str]:
    undecided = norm_place(place)
    state, city, match = "", "", ""
    if undecided:
        if len(undecided) > 1:
            city, state = undecided
            match = check_state(state)
            if not match:
                state, city = city, state
                match = check_state(state)
                if not match:
                    match = check_city(city)
        else:
            state = undecided[0]
            match = check_state(state)
            if not match:
                city = state
                state = ""
                match = check_city(city)
    return (city, state, match)


def get_country_code(
    country: str,
    place: str,
    row_num: int,
    warnings: list[str] | None = None,
) -> tuple[str, str, str]:
    city, state, tmp_country_code = get_city_and_state(place)
    if len(country) < 4 and country.lower() not in ("us", "usa", "uk"):
        country_code = country.lower()
        if country_code:
            emit_warning(
                f"Record {row_num + 1}: the country '{country}' may already have been converted to a MARC code. Please check.",
                warnings,
            )
    else:
        country_code = check_country(country)
        if country.strip() and not country_code:
            emit_warning(
                f"Record {row_num + 1}: country '{country}' could not be identified.",
                warnings,
            )
    if country_code and country_code in code_can_be_expanded:
        country_code = tmp_country_code
        if not country_code:
            emit_warning(
                f"Record {row_num + 1}: place '{place}' could not be matched to a state/city MARC code for '{country}'.",
                warnings,
            )
    return (city, state, country_code)


def norm_size(raw: str) -> int:
    raw = strip_unwanted(r"cm", raw)
    return int(raw) if raw.isnumeric() else -1


def norm_illustrations(raw: str) -> str:
    illustrations = raw
    if isinstance(raw, bool):
        illustrations = "Full" if raw else "None"
    else:
        if raw.lower() == "true":
            illustrations = "Full"
        elif raw.lower() == "false":
            illustrations = "None"
    return illustrations


def norm_pages(pages_raw: str) -> tuple[str, bool]:
    pages = strip_unwanted(r"pages|\[|\]", pages_raw)
    if "approx" in pages:
        pages = re.sub(r"[^\d]", "", pages)
        pages = pages + "?"
    pagination, pagination_is_approx = check_for_approx(pages)
    return (pagination, pagination_is_approx)


def norm_copyright(raw: str) -> str:
    return raw.replace("©", "").strip()


def norm_year(year_raw: str) -> str:
    return strip_unwanted(r"[\[\]]", year_raw)


def norm_authors(authors_raw: str) -> list[str]:
    return flexible_split(authors_raw, True)


def norm_isbn(
    raw_isbn: str, row_num: int, warnings: list[str] | None = None
) -> str:
    isbn = re.sub(r"[\s-]", "", raw_isbn)
    if isbn and not (10 <= len(isbn) <= 13):
        emit_warning(
            f"Record {row_num + 1} has the non-standard isbn {raw_isbn}",
            warnings,
        )
    return isbn


def get_item_policy_from_hol_notes(raw_note: str) -> tuple[str, str]:
    trigger_string = "@@FIXED@@"
    if raw_note.lower().startswith(trigger_string.lower()):
        return (raw_note[len(trigger_string) :], "LUO-DIG-Y")
    return (raw_note, "")


def norm_barcode(
    raw_barcode: str, row_num: int, warnings: list[str] | None = None
) -> str:
    error_msg = validate_field_value(raw_barcode, FieldValidationRule(kind="barcode"))
    if error_msg:
        emit_warning(f"Record {row_num + 1}: {error_msg}", warnings)
    return raw_barcode


def strip_unwanted(pattern: str, raw: str) -> str:
    return re.sub(pattern, "", raw).strip()


def trim_mistaken_decimals(value: str | int) -> str:
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].lstrip("-").isdigit():
        return text[:-2]
    return text


def check_for_approx(raw_string: str) -> tuple[str, bool]:
    clean, is_approx = re.subn(r"\?", "", raw_string)
    clean = trim_mistaken_decimals(clean).strip()
    return (clean, bool(is_approx))


def create_date_list(dates_raw: str) -> list[str]:
    dates_raw = re.sub(r"\s|\.0", "", dates_raw)
    return flexible_split(dates_raw)


def process_authors(authors: list[str]) -> list[tuple[str, str]]:
    author_dates = re.compile(r"(^.*?)(\d.*$)")
    revised: list[tuple[str, str]] = []
    for author in authors:
        split = author_dates.search(author)
        if split:
            name = split.group(1).strip(" ,.") + ISBD[","]
            dates = split.group(2).strip(" ,.")
        else:
            name = author.strip(" ,.")
            dates = ""
        revised.append((name, dates))
    return revised


def _resolve_marc_row(
    row: Mapping[str, str], settings: PatternSettings
) -> dict[str, str]:
    resolved: dict[str, str] = {}
    for col in settings.gui.columns:
        if col.marc_field == "ignore":
            continue
        target = col.marc_field or col.name
        resolved[target] = row.get(col.name, "")
    return resolved


def parse_rows_into_records(
    sheet: list[dict[str, str]],
    settings: PatternSettings,
    warnings: list[str] | None = None,
) -> list[Record]:
    current_time = datetime.now(timezone.utc)
    records: list[Record] = []
    logger.info("\n\n++++ Validating records")
    for row_num, row in enumerate(sheet):
        if not any(v.strip() for v in row.values()):
            emit_warning(f"Row {row_num} is empty.", warnings)
            continue
        resolved = _resolve_marc_row(row, settings)
        record = parse_row(
            resolved,
            row_num,
            current_time,
            settings,
            warnings=warnings,
        )
        records.append(record)
    return records


def parse_row(
    row: dict[str, str],
    row_num: int,
    current_time: datetime,
    settings: PatternSettings,
    warnings: list[str] | None = None,
) -> Record:
    id_ = row_num
    sublibrary = row.get("sublib", "")
    langs = norm_langs(row.get("langs", ""), warnings=warnings)
    isbn = norm_isbn(row.get("isbn", ""), row_num, warnings=warnings)
    title_orig = row.get("title", "")
    title_tr = row.get("tr_title", "")
    subtitle_orig = row.get("subtitle", "")
    subtitle_tr = row.get("tr_subtitle", "")
    parallel_title_orig = row.get("parallel_title", "")
    parallel_title_tr = row.get("tr_parallel_title", "")
    parallel_subtitle_orig = row.get("parallel_subtitle", "")
    parallel_subtitle_tr = row.get("tr_parallel_subtitle", "")
    country_name = row.get("country_name", "")
    place = row.get("place", "")
    publisher = row.get("publisher", "")
    pub_date, pub_date_is_approx = check_for_approx(norm_year(row.get("pub_year", "")))
    copyright_ = norm_copyright(row.get("copyright", ""))
    pagination, pagination_is_approx = norm_pages(row.get("pagination", ""))
    size = norm_size(row.get("size", ""))
    illustrations = norm_illustrations(row.get("illustrations", ""))
    series_title = row.get("series_title", "")
    series_enum = row.get("series_enum", "")
    volume = row.get("volume", "")
    notes = row.get("notes", "")
    sales_code = row.get("sales_code", "")
    sale_dates = create_date_list(row.get("sale_dates", ""))
    hol_notes, item_policy = get_item_policy_from_hol_notes(row.get("hol_notes", ""))
    donation = row.get("donation", "")
    barcode = norm_barcode(row.get("barcode", ""), row_num, warnings=warnings)

    title = Title(title_orig, title_tr)
    subtitle = Title(subtitle_orig, subtitle_tr)
    parallel_title = Title(parallel_title_orig, parallel_title_tr)
    parallel_subtitle = Title(parallel_subtitle_orig, parallel_subtitle_tr)
    place, state, country_code = get_country_code(
        country_name, place, row_num, warnings=warnings
    )

    raw_authors = norm_authors(row.get("authors", ""))
    artist = row.get("artist", "")
    call_number = row.get("call_number", "")

    if not donation and settings.name == "artcats":
        donation = "Anonymous donation"

    if artist:
        if raw_authors:
            raw_authors = [artist, *raw_authors]
        else:
            raw_authors = [artist]
        artist = ""
    authors = process_authors(raw_authors)

    return Record(
        id_,
        sublibrary,
        langs,
        isbn,
        title,
        title_tr,
        subtitle,
        subtitle_tr,
        parallel_title,
        parallel_title_tr,
        parallel_subtitle,
        parallel_subtitle_tr,
        country_name,
        country_code,
        state,
        place,
        publisher,
        pub_date,
        copyright_,
        pagination,
        size,
        illustrations,
        series_title,
        series_enum,
        volume,
        notes,
        sales_code,
        sale_dates,
        hol_notes,
        donation,
        barcode,
        authors,
        artist,
        call_number,
        pub_date_is_approx,
        pagination_is_approx,
        current_time,
        item_policy,
        internal_link_number=1,
        links=[],
    )
