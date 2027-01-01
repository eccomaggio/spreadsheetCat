from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timezone
import logging
import re

from pymarc import Field, Indicators, Leader, Record as PyRecord, Subfield

from ssc_app.application.marc21.normalize import Record, emit_warning
from ssc_app.application.marc21.tables import ISBD, split_marker

logger = logging.getLogger(__name__)


@dataclass
class Result:
    """
    holds the successfully acquired data OR
    the MARC field tag (as an int) where the problem occurred and an error message
    """

    is_ok: list[Field] | Field | None
    is_err: tuple[int, str] | None


class MissingFieldError(Exception):
    pass


def build_000(record: Record) -> Result:
    """leader (0 is only for sorting purposes; should read 'LDR')"""
    tag = 0
    record_len_00 = "00000"
    record_status_05 = "n"
    record_type_06 = "a"
    biblio_level_07 = "m"
    type_of_ctrl_08 = ISBD["BLANK"]
    char_coding_09 = "a"
    indicator_count_10 = "2"
    subfield_count_11 = "2"
    base_address_12 = "00000"
    encoding_level_17 = "3"
    cat_conventions_18 = "i"
    multipart_indic_19 = ISBD["BLANK"]
    field_len_20 = "4"
    start_character_len_21 = "5"
    implementation_len_22 = "0"
    undefined_23 = "0"
    data: str = (
        record_len_00
        + record_status_05
        + record_type_06
        + biblio_level_07
        + type_of_ctrl_08
        + char_coding_09
        + indicator_count_10
        + subfield_count_11
        + base_address_12
        + encoding_level_17
        + cat_conventions_18
        + multipart_indic_19
        + field_len_20
        + start_character_len_21
        + implementation_len_22
        + undefined_23
    )
    success = Field(tag=link_num(tag), data=data)
    return Result(success, None)


def build_005(record: Record) -> Result:
    tag = 5
    standard_time = record.timestamp.now(timezone.utc)
    timestamp = str(standard_time).translate(str.maketrans("", "", " -:"))[:16]
    return Result(Field(tag=link_num(tag), data=timestamp), None)


def build_008(record: Record) -> Result:
    blank = ISBD["BLANK"]
    tag = 8
    t = record.timestamp
    date_entered_on_file = str(t.year)[2:] + str(t.month).zfill(2) + str(t.day).zfill(2)
    pub_status = "s"
    date_1 = record.pub_year
    date_2 = 4 * "|"
    region = record.country_code
    place_of_pub = f"{region:{blank}<3}"

    illustrations = "||||" if record.illustrations.lower() == "none" else "|a||"
    target_audience = "|"
    form_of_item = "|"
    nature_of_contents = "||||"
    government_publication = "|"
    conference_publication = "|"
    festschrift = "|"
    index = "|"
    undefined = " "
    literary_form = "|"
    biography = "|"

    books_configuration = [
        illustrations,
        target_audience,
        form_of_item,
        nature_of_contents,
        government_publication,
        conference_publication,
        festschrift,
        index,
        undefined,
        literary_form,
        biography,
    ]

    first_lang = record.langs[0] if record.langs else ""
    lang = f"{first_lang:{blank}<3}"
    modified_and_cataloging = 2 * "|"

    content = [
        date_entered_on_file,
        pub_status,
        date_1,
        date_2,
        place_of_pub,
        *books_configuration,
        lang,
        modified_and_cataloging,
    ]
    return Result(Field(tag=link_num(tag), data="".join(content)), None)


def build_033(record: Record) -> Result:
    tag = 33
    if record.sale_dates:
        i1 = "0" if len(record.sale_dates) == 1 else "1"
        i2 = ISBD["BLANK"]
        return Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=d, code="a") for d in record.sale_dates],
            ),
            None,
        )
    return Result(None, (tag, ""))


def build_040(record: Record) -> Result:
    tag = 40
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="UkOxU", code="a"),
        Subfield(value="eng", code="b"),
        Subfield(value="rda", code="e"),
        Subfield(value="UkOxU", code="c"),
    ]
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def build_245(record: Record) -> Result:
    tag = 245
    i1 = "1" if record.authors else "0"
    nonfiling = "0"
    error = None
    alt_title = ""
    alt_title_field: Field | None = None
    has_chinese_title = bool(record.title.transliteration)
    if has_chinese_title:
        title, subtitle = record.title.transliteration, record.subtitle.transliteration
        linkage = deal_with_chinese_titles(
            record, record.title.original, record.subtitle.original, i1, nonfiling, tag
        )
    else:
        title, subtitle = record.title.original, record.subtitle.original
        check_for_alt_title = title.split(split_marker, 1)
        if len(check_for_alt_title) > 1:
            title, alt_title = [normalise_title(el) for el in check_for_alt_title]
            first_lang = record.langs[0] if record.langs else "eng"
            alt_title_field = create_alternative_title(alt_title, first_lang)
        nonfiling, title = check_for_nonfiling(title)
        linkage = None
    i2 = nonfiling
    if title:
        content: list[Subfield] = []
        if linkage:
            content.append(linkage)
        if subtitle:
            content.append(Subfield(value=title + ISBD[":"], code="a"))
            subtitle = normalise_title(subtitle)
            subtitle = add_period_if_necessary(subtitle)
            content.append(Subfield(value=subtitle, code="b"))
        else:
            title = add_period_if_necessary(title)
            content.append(Subfield(value=title, code="a"))
        title_field = Field(
            tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content
        )
        if alt_title and alt_title_field is not None:
            return Result([title_field, alt_title_field], error)
        return Result(title_field, error)
    return Result(None, (tag, ""))


def deal_with_chinese_titles(
    record: Record,
    title_original: str,
    subtitle_original: str | None,
    i1: str,
    i2: str,
    tag: int,
) -> Subfield:
    if subtitle_original:
        if tag == 245:
            subtitle_original = add_period_if_necessary(subtitle_original)
        full_title = [
            Subfield(value=title_original + ISBD[":"], code="a"),
            Subfield(value=subtitle_original, code="b"),
        ]
    else:
        if tag == 245:
            title_original = add_period_if_necessary(title_original)
        full_title = [Subfield(value=title_original, code="a")]
    internal_link_number = link_num(record.internal_link_number)
    linkage = Subfield(value=f"880-{internal_link_number}", code="6")
    build_880(record, full_title, i1, i2, tag, internal_link_number)
    return linkage


def build_264(record: Record) -> Result:
    tag = 264
    i1 = ISBD["BLANK"]
    i2 = "1"
    error = None
    copyright_symbol = "\u00a9"
    place_name = record.place if record.place else record.state
    place = Subfield(value=place_name + ISBD[":"], code="a")
    publisher = Subfield(value=record.publisher + ISBD[","], code="b")
    pub_year = Subfield(
        value=f"[{record.pub_year}?]" if record.pub_year_is_approx else record.pub_year,
        code="c",
    )
    content = Field(
        tag=link_num(tag),
        indicators=Indicators(i1, i2),
        subfields=[place, publisher, pub_year],
    )
    if record.copyright:
        _copyright = Field(
            tag=link_num(tag),
            indicators=Indicators(i1, "4"),
            subfields=[
                Subfield(value=f"{copyright_symbol}{record.copyright}", code="c")
            ],
        )
        return Result([content, _copyright], error)
    return Result(content, error)


def build_300(record: Record) -> Result:
    tag = 300
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    pages_content = (
        f"approximately {record.pagination} pages"
        if record.pagination_is_approx
        else f"{record.pagination} pages"
    )
    punctuation = ISBD["."] if record.series_title else ""
    size = Subfield(value=f"{record.size} cm{punctuation}", code="c")
    if record.illustrations and record.illustrations.lower() != "none":
        pages = Subfield(value=pages_content + ISBD[":"], code="a")
        illustrations = Subfield(value=f"illustrations{ISBD[';']}", code="b")
        content = [pages, illustrations, size]
    else:
        pages = Subfield(value=pages_content + ISBD[";"], code="a")
        content = [pages, size]
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def build_336(record: Record) -> Result:
    tag = 336
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    text_content = [
        Subfield(value="text", code="a"),
        Subfield(value="rdacontent", code="2"),
    ]
    text_field = Field(
        tag=link_num(tag), indicators=Indicators(i1, i2), subfields=text_content
    )
    if record.illustrations.lower() == "full":
        illus_content = [
            Subfield(value="still image", code="a"),
            Subfield(value="rdacontent", code="2"),
        ]
        illus_field = Field(
            tag=link_num(tag), indicators=Indicators(i1, i2), subfields=illus_content
        )
        return Result([text_field, illus_field], None)
    return Result(text_field, None)


def build_337(record: Record) -> Result:
    tag = 337
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="unmediated", code="a"),
        Subfield(value="rdamedia", code="2"),
    ]
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def build_338(record: Record) -> Result:
    tag = 338
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="volume", code="a"),
        Subfield(value="rdacarrier", code="2"),
    ]
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def build_876(record: Record, warnings: list[str] | None = None) -> Result:
    tag = 876
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [Subfield(value=record.barcode, code="p")]
    if record.donation:
        donation = create_art_tay_donation_note(record, warnings=warnings)
        if not donation:
            donation = record.donation
        else:
            logger.info(f"876 donor note formatted in Art / Tay style: {donation}")
        content.append(Subfield(value=donation, code="z"))
    if notes := record.hol_notes:
        content.append(Subfield(value=notes, code="z"))
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def create_art_tay_donation_note(
    record: Record, warnings: list[str] | None = None
) -> str:
    note = record.donation.strip()
    trigger = "@@"
    note_split: list[str] = []
    name = ""
    library = record.sublib if record.sublib else "ARTBL"
    if note.startswith(trigger):
        note_split = [el for el in note[len(trigger) :].split(trigger) if el]
        if note_split:
            name = note_split[0]
    match len(note_split):
        case 0:
            out = ""
        case 1:
            standard_time = record.timestamp.now(timezone.utc)
            formatted_date = standard_time.strftime("%b %Y")
            out = f"{library} {name} donation {formatted_date}"
        case 2:
            out = f"{library} {name} donation {note_split[1]}"
        case _:
            emit_warning(
                f"Record {record.id} contains a malformed ART / TAY donation note: {note}",
                warnings,
            )
            out = note
    return out


def build_904(record: Record) -> Result:
    tag = 904
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [Subfield(value="Oxford Local Record", code="a")]
    return Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )


def build_020(record: Record) -> Result:
    tag = 20
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    contents: list[Subfield] = []
    if record.isbn:
        contents.append(Subfield(value=record.isbn, code="a"))
        if record.volume:
            contents.append(Subfield(value=f"volume {record.volume}", code="q"))
    if contents:
        return Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents),
            None,
        )
    return Result(None, (tag, ""))


def build_852(record: Record) -> Result:
    tag = 852
    i1, i2 = "0", "1"
    contents: list[Subfield] = []
    if value := record.call_number:
        contents.append(Subfield(value=value, code="h"))
        return Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents),
            None,
        )
    return Result(None, (tag, ""))


def build_100(record: Record) -> Result:
    tag = 100
    i1 = "1"
    i2 = ISBD["BLANK"]
    if record.authors:
        principle_author = get_author_subfields(record.authors[0])
        return Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=principle_author,
            ),
            None,
        )
    return Result(None, (tag, ""))


def build_700(record: Record) -> Result:
    tag = 700
    i1 = "1"
    i2 = ISBD["BLANK"]
    if len(record.authors) > 1:
        non_principle_authors = record.authors[1:]
        fields: list[Field] = []
        for author in non_principle_authors:
            contents = get_author_subfields(author)
            fields.append(
                Field(
                    tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents
                )
            )
        return Result(fields, None)
    return Result(None, (tag, ""))


def get_author_subfields(author: tuple[str, str]) -> list[Subfield]:
    contents: list[Subfield] = []
    name, dates = author
    if dates:
        dates += ISBD["."]
    else:
        name += ISBD["."]
    contents.append(Subfield(value=name, code="a"))
    if dates:
        contents.append(Subfield(value=dates, code="d"))
    return contents


def build_024(record: Record) -> Result:
    tag = 24
    i1 = "8"
    i2 = ISBD["BLANK"]
    if record.sales_code:
        return Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=record.sales_code, code="a")],
            ),
            None,
        )
    return Result(None, (tag, ""))


def build_041(record: Record) -> Result:
    tag = 41
    i1 = "0"
    i2 = ISBD["BLANK"]
    if len(record.langs) > 1:
        return Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[
                    Subfield(value=language, code="a") for language in record.langs
                ],
            ),
            None,
        )
    return Result(None, (tag, ""))


def build_246(
    record: Record,
    alternative_form: str = "",
    language: str = "eng",
    warnings: list[str] | None = None,
) -> Result:
    if alternative_form:
        return Result(create_alternative_title(alternative_form, language), None)
    return create_parallel_title(record, warnings=warnings)


def create_parallel_title(
    record: Record, warnings: list[str] | None = None
) -> Result:
    tag = 246
    i1 = "3"
    i2 = "1"
    has_parallel_title = bool(record.parallel_title.original)
    has_chinese_parallel_title = bool(record.parallel_title.transliteration)
    linkage: Subfield | None = None
    if has_chinese_parallel_title:
        linkage = deal_with_chinese_titles(
            record,
            record.parallel_title.original,
            record.parallel_subtitle.original,
            i1,
            i2,
            tag,
        )
        parallel_subtitle = normalise_title(record.parallel_subtitle.transliteration)
        parallel_title = normalise_title(record.parallel_title.transliteration)
    elif has_parallel_title:
        parallel_subtitle = normalise_title(record.parallel_subtitle.original)
        if len(record.langs) == 1:
            emit_warning(
                f"Record {record.id + 1}: There is parallel title ({parallel_subtitle}) but only one language; I will assume that this is an 'other' title (see the LLC notes on field 246) with an explanatory note",
                warnings,
            )
            i1 = "1"
            i2 = "3"
        lang = (
            record.langs[1]
            if len(record.langs) > 1
            else (record.langs[0] if record.langs else "eng")
        )
        _, parallel_title_without_initial_article = check_for_nonfiling(
            record.parallel_title.original, lang
        )
        parallel_title = parallel_title_without_initial_article
        if parallel_title:
            parallel_title = parallel_title[0].upper() + parallel_title[1:]
    else:
        parallel_title, parallel_subtitle = "", ""
    if parallel_title:
        if parallel_subtitle:
            parallel_title += ISBD[":"]
        parallel_title_sub = Subfield(value=parallel_title, code="a")
        if linkage:
            content = [linkage, parallel_title_sub]
        else:
            content = [parallel_title_sub]
        if parallel_subtitle:
            content.append(Subfield(value=parallel_subtitle, code="b"))
        return Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
            None,
        )
    return Result(None, (tag, ""))


def normalise_title(raw_title: str) -> str:
    title = raw_title.strip()
    if not title:
        return title
    return title.replace("--", "—")


def create_alternative_title(alternative_form: str, lang: str = "eng") -> Field:
    tag = 246
    i1 = "3"
    i2 = ISBD["BLANK"]
    content: list[Subfield] = []
    if alternative_form.startswith("%%CORRECTION%%"):
        alternative_form = alternative_form[14:]
        i1 = "1"
        content.append(Subfield(value="Title should read: ", code="i"))
        logger.info("Title correction recorded.")

    _, alternative_title = check_for_nonfiling(alternative_form, lang)
    content.append(Subfield(value=alternative_title, code="a"))
    return Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content)


def build_490(record: Record) -> Result:
    tag = 490
    i1 = "0"
    i2 = ISBD["BLANK"]
    series_title_text = record.series_title
    series_enum_text = record.series_enum
    if series_title_text and series_enum_text:
        series_title_text += ISBD[";"]
    series_title = Subfield(value=series_title_text, code="a")
    series_enum = Subfield(value=series_enum_text, code="v")
    content: list[Subfield] = []
    if series_title_text and series_enum_text:
        content.extend([series_title, series_enum])
    elif series_title_text:
        content.append(series_title)
    elif series_enum_text:
        content.append(series_enum)
    if content:
        return Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
            None,
        )
    return Result(None, (tag, ""))


def build_500(record: Record) -> Result:
    tag = 500
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    if record.notes:
        split_notes = record.notes.split(split_marker)
        contents: list[Field] = []
        for note in split_notes:
            note = add_period_if_necessary(note)
            note_field = Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=note, code="a")],
            )
            contents.append(note_field)
        return Result(contents, None)
    return Result(None, (tag, ""))


def build_880(
    record: Record,
    title_subfield: list[Subfield],
    i1: str,
    i2: str,
    caller: int,
    internal_link_number: str,
) -> None:
    tag = 880
    blank = ISBD["BLANK"]
    record.internal_link_number += 1
    content = [Subfield(value=f"{str(caller):{blank}<3}-{internal_link_number}", code="6")]
    content.extend(title_subfield)
    field = Field(tag=str(tag), indicators=Indicators(i1, i2), subfields=content)
    record.links.append(field)


def add_period_if_necessary(title: str) -> str:
    if title and title.rstrip()[-1] not in "?!.":
        title += ISBD["."]
    return title


def check_if_mandatory(
    result: Result,
    is_mandatory: bool,
    *,
    record_num: int | None = None,
    warnings: list[str] | None = None,
) -> list[Field] | None:
    output: list[Field] | None = None
    if result.is_err:
        numeric_tag, error_msg = result.is_err
        output = None
        if is_mandatory:
            msg = (
                error_msg
                if error_msg
                else f"Data for required field {str(numeric_tag).zfill(3)} is required."
            )
            prefix = f"Record {record_num}: " if record_num is not None else ""
            emit_warning(f"{prefix}{msg}", warnings)
    elif result.is_ok:
        if isinstance(result.is_ok, list):
            output = result.is_ok
        else:
            output = [result.is_ok]
    return output


def line_prefix(numeric_tag: int) -> str:
    display_tag = "LDR" if numeric_tag == 0 else link_num(numeric_tag)
    return f"={expand_tag(display_tag)}  "


def expand_tag(field_number: str) -> str:
    return str(field_number).zfill(3)


def link_num(internal_link_number: int) -> str:
    return str(internal_link_number).zfill(2)


def check_for_nonfiling(title: str, lang: str = "eng") -> tuple[str, str]:
    nonfiling_words = {
        "eng": ("the", "a", "an"),
        "fre": ("le", "la", "les", "l'", "un", "une"),
        "ita": ("lo", "il", "i", "l'", "gli", "le", "un", "una", "un'"),
        "spa": ("el", "la", "las", "los", "un", "una", "unos", "unas"),
        "ger": ("der", "die", "das", "ein", "eine"),
        "dut": ("de", "het"),
        "swe": ("en", "ett", "den", "det", "de"),
        "dan": ("en", "et"),
        "nob": ("en", "ei", "et"),
        "por": ("o", "a", "os", "as", "um", "uma", "uns", "umas"),
        "chi": (),
    }
    break_char = "@@"
    nonfiling = title.find(break_char)
    result = ("0", title)
    if nonfiling > 0:
        result = (str(nonfiling), title.replace(break_char, "", 1))
    else:
        if lang not in nonfiling_words:
            logger.critical(f"The language {lang} is not recognised for non-filing.")
            return result
        for article in nonfiling_words[lang]:
            test = re.match(f"({article}\\s+)[^\\w\\s]?\\w", title, re.I)
            if test:
                index = test.span()[1] - 1
                title_without_initial_article = title[index:]
                result = (str(index), title_without_initial_article)
                break
    return result


FIELD_BUILDERS: tuple[tuple[int, Callable[[Record], Result]], ...] = (
    (0, build_000),
    (40, build_040),
    (336, build_336),
    (337, build_337),
    (338, build_338),
    (904, build_904),
    (5, build_005),
    (8, build_008),
    (33, build_033),
    (245, build_245),
    (264, build_264),
    (300, build_300),
    (490, build_490),
    (876, build_876),
    (20, build_020),
    (24, build_024),
    (41, build_041),
    (246, build_246),
    (500, build_500),
    (100, build_100),
    (700, build_700),
    (852, build_852),
)


def _lookup_mandatory(
    mandatory_marc_fields: Mapping[str, bool] | Mapping[int, bool] | Mapping[str | int, bool],
    field_num: int,
) -> bool:
    tag_key = f"{field_num:03d}"
    for key, val in mandatory_marc_fields.items():
        if key == tag_key or key == field_num:
            return bool(val)
    return False


def apply_marc_logic(
    record: Record,
    mandatory_marc_fields: Mapping[str, bool] | Mapping[int, bool] | Mapping[str | int, bool],
    warnings: list[str] | None = None,
) -> PyRecord:
    pymarc_record = PyRecord()
    for field_num, builder in FIELD_BUILDERS:
        is_mandatory = _lookup_mandatory(mandatory_marc_fields, field_num)
        if field_num == 876:
            build_output = build_876(record, warnings=warnings)
        elif field_num == 246:
            build_output = build_246(record, warnings=warnings)
        else:
            build_output = builder(record)

        returned_fields = check_if_mandatory(
            build_output,
            is_mandatory,
            record_num=record.id + 1,
            warnings=warnings,
        )
        if returned_fields:
            if field_num == 0:
                pymarc_record.leader = Leader(returned_fields[0].value())
            else:
                for pyfield in returned_fields:
                    pymarc_record.add_ordered_field(pyfield)
    for link in record.links:
        if link is not None:
            pymarc_record.add_ordered_field(link)
    return pymarc_record


def build_marc_records(
    records: list[Record],
    mandatory_marc_fields: Mapping[str, bool] | Mapping[int, bool] | Mapping[str | int, bool],
    warnings: list[str] | None = None,
) -> list[PyRecord]:
    marc_records: list[PyRecord] = []
    for i, record in enumerate(records):
        logger.info(f"Building marc record no.{i + 1}")
        marc = apply_marc_logic(record, mandatory_marc_fields, warnings=warnings)
        marc_records.append(marc)
    return marc_records
