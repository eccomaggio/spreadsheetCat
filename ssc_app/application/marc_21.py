"""
Resources to build Marc 21 files and
import from / export to csv / excel files
"""

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
import html
from pathlib import Path

import openpyxl  # type: ignore
import openpyxl.styles
from openpyxl.utils import absolute_coordinate, quote_sheetname
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.worksheet import Worksheet  # type: ignore
from pymarc import (
    Field,
    Indicators,
    Leader,
    MARCWriter,
    Record as PyRecord,
    Subfield,
    TextWriter,
)

from ssc_app.domain.models import FieldValidationRule, PatternSettings, UserContext
from ssc_app.domain.validation import validate_field_value


logger = logging.getLogger(__name__)

# worksheet_row: TypeAlias = list[str]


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

    authors: list
    artist: str # not needed as Strachan artists == first author [handled in parse_row()]
    call_number: str

    pub_year_is_approx: bool
    pagination_is_approx: bool
    timestamp: datetime
    item_policy: str

    internal_link_number: int
    links: list[Field | None]


ISBD = {
    ":": " : ",
    ".": ". ",
    ",": ", ",
    ";": " ; ",
    "BLANK": " ",
}


@dataclass
class Result:
    """
    holds the successfully acquired data OR
    the MARC field tag (as an int) where the problem occurred and an error message
    """

    is_ok: list[Field] | Field | None  ## MARC field or list of same
    is_err: tuple[int, str] | None  ## [field number, error message]


class MissingFieldError(Exception):
    pass

split_marker = "*//*"

code_by_state = {
    "england": "enk",
    "northernireland": "nik",
    "ni": "nik",
    "scotland": "stk",
    "wales": "wlk",
    "alberta": "abc",
    "britishcolumbia": "bcc",
    "manitoba": "mbc",
    "newbrunswick": "nkc",
    "newfoundland": "nfc",
    "labrador": "nfc",
    "newfoundlandlabrador": "nfc",
    "northwestterritories": "ntc",
    "novascotia": "nsc",
    "nunavut": "nuc",
    "ontario": "onc",
    "princeedwardisland": "pic",
    "québecprovince": "quc",
    "québec": "quc",
    "quebecprovince": "quc",
    "quebec": "quc",
    "saskatchewan": "snc",
    "yukonterritory": "ykc",
    "yukon": "ykc",
    "alabama": "alu",
    "alaska": "aku",
    "arizona": "azu",
    "arkansas": "aru",
    "california": "cau",
    "colorado": "cou",
    "connecticut": "ctu",
    "delaware": "deu",
    "districtcolumbia": "dcu",
    "columbia": "dcu",
    "florida": "flu",
    "georgia": "gau",
    "hawaii": "hiu",
    "idaho": "idu",
    "illinois": "ilu",
    "indiana": "inu",
    "iowa": "iau",
    "kansas": "ksu",
    "kentucky": "kyu",
    "louisiana": "lau",
    "maine": "meu",
    "maryland": "mdu",
    "massachusetts": "mau",
    "michigan": "miu",
    "minnesota": "mnu",
    "mississippi": "msu",
    "missouri": "mou",
    "montana": "mtu",
    "nebraska": "nbu",
    "nevada": "nvu",
    "newhampshire": "nhu",
    "newjersey": "nju",
    "newmexico": "nmu",
    "newyork": "nyu",
    "newyorkstate": "nyu",
    "northcarolina": "ncu",
    "northdakota": "ndu",
    "ohio": "ohu",
    "oklahoma": "oku",
    "oregon": "oru",
    "pennsylvania": "pau",
    "rhodeisland": "riu",
    "southcarolina": "scu",
    "southdakota": "sdu",
    "tennessee": "tnu",
    "texas": "txu",
    "utah": "utu",
    "vermont": "vtu",
    "virginia": "vau",
    "washington": "wau",
    "washingtonstate": "wau",
    "westvirginia": "wvu",
    "wisconsin": "wiu",
    "wyoming": "wyu",
    "australiancapitalterritory": "aca",
    "queensland": "qea",
    "tasmania": "tma",
    "victoria": "vra",
    "westernaustralia": "wea",
    "newsouthwales": "xna",
    "northernterritory": "xoa",
    "southaustralia": "xra",
    "al": "alu",
    "ak": "aku",
    "az": "azu",
    "ar": "aru",
    "ca": "cau",
    "co": "cou",
    "ct": "ctu",
    "de": "deu",
    "dc": "dcu",
    "fl": "flu",
    "ga": "gau",
    "hi": "hiu",
    "id": "idu",
    "il": "ilu",
    "in": "inu",
    "ia": "iau",
    "ks": "ksu",
    "ky": "kyu",
    "la": "lau",
    "me": "meu",
    "md": "mdu",
    "ma": "mau",
    "mi": "miu",
    "mn": "mnu",
    "ms": "msu",
    "mo": "mou",
    "mt": "mtu",
    "ne": "nbu",
    "nv": "nvu",
    "nh": "nhu",
    "nj": "nju",
    "nm": "nmu",
    "ny": "nyu",
    "nc": "ncu",
    "nd": "ndu",
    "oh": "ohu",
    "ok": "oku",
    "or": "oru",
    "pa": "pau",
    "ri": "riu",
    "sc": "scu",
    "sd": "sdu",
    "tn": "tnu",
    "tx": "txu",
    "ut": "utu",
    "vt": "vtu",
    "va": "vau",
    "wv": "wvu",
    "wi": "wiu",
    "wy": "wyu",
    "act": "aca",
    "qld": "qea",
    "tas": "tma",
    "vic": "vra",
    "wa": "wea",
    "nsw": "xna",
    "nt": "xoa",
    "sa": "xra",
    "alb": "abc",
    "bc": "bcc",
    "man": "mbc",
    "nb": "nkc",
    "nfd": "nfc",
    "lab": "nfc",
    "nwt": "ntc",
    "ns": "nsc",
    "nu": "nuc",
    "ont": "onc",
    "pei": "pic",
    "que": "quc",
    "sas": "snc",
    "yt": "ykc",
}

code_by_country = {
    "usa": "xxu",
    "us": "xxu",
    "unitedstates": "xxu",
    "unitedstatesamerica": "xxu",
    "uk": "xxk",
    "unitedkingdom": "xxk",
    "england": "enk",
    "scotland": "stk",
    "wales": "wlk",
    "northernireland": "nik",
    "ni": "nik",
    "canada": "xxc",
    # "australia": "xxa",  # dummy 3-digit value to trigger detail; swap to "at" at output
    "australia": "at",
    "algeria": "ae",
    "angola": "ao",
    "benin": "dm",
    "botswana": "bs",
    "burkinafaso": "uv",
    "burundi": "bd",
    "cameroon": "cm",
    "centralafricanrepublic": "cx",
    "chad": "cd",
    "congo": "cf",
    "democraticrepubliccongo": "cg",
    "côtedivoire": "iv",
    "cotedivoire": "iv",
    "djibouti": "ft",
    "egypt": "ua",
    "equatorialguinea": "eg",
    "eritrea": "ea",
    "ethiopia": "et",
    "gabon": "go",
    "gambia": "gm",
    "ghana": "gh",
    "guinea": "gv",
    "guineabissau": "pg",
    "kenya": "ke",
    "lesotho": "lo",
    "liberia": "lb",
    "libya": "ly",
    "madagascar": "mg",
    "malawi": "mw",
    "mali": "ml",
    "mauritania": "mu",
    "morocco": "mr",
    "mozambique": "mz",
    "namibia": "sx",
    "niger": "ng",
    "nigeria": "nr",
    "rwanda": "rw",
    "saotomeprincipe": "sf",
    "senegal": "sg",
    "sierraleone": "sl",
    "somalia": "so",
    "southafrica": "sa",
    "southsudan": "sd",
    "spanishnorthafrica": "sh",
    "sudan": "sj",
    "swaziland": "sq",
    "tanzania": "tz",
    "togo": "tg",
    "tunisia": "ti",
    "uganda": "ug",
    "westernsahara": "ss",
    "zambia": "za",
    "zimbabwe": "rh",
    "afghanistan": "af",
    "armenia": "ai",
    "republicarmenia": "ar",
    "azerbaijan": "aj",
    "bahrain": "ba",
    "bangladesh": "bg",
    "bhutan": "bt",
    "brunei": "bx",
    "burma": "br",
    "cambodia": "cb",
    "china": "cc",
    "cyprus": "cy",
    "easttimor": "em",
    "gazastrip": "gz",
    "georgia": "gs",
    "georgianrepublic": "gs",
    "republicgeorgia": "gs",
    "india": "ii",
    "indonesia": "io",
    "iran": "ir",
    "iraq": "iq",
    "israel": "is",
    "japan": "ja",
    "jordan": "jo",
    "kazakhstan": "kz",
    "northkorea": "kn",
    "korea": "ko",
    "southkorea": "ko",
    "kuwait": "ku",
    "kyrgyzstan": "kg",
    "laos": "ls",
    "lebanon": "le",
    "malaysia": "my",
    "mongolia": "mp",
    "nepal": "np",
    "oman": "mk",
    "pakistan": "pk",
    "papuanewguinea": "pp",
    "paracelislands": "pf",
    "philippines": "ph",
    "qatar": "qa",
    "saudiarabia": "su",
    "singapore": "si",
    "spratlyisland": "xp",
    "srilanka": "ce",
    "syria": "sy",
    "tajikistan": "ta",
    "thailand": "th",
    "turkey": "tu",
    "turkmenistan": "tk",
    "unitedarabemirates": "ts",
    "uae": "ts",
    "uzbekistan": "uz",
    "vietnam": "vm",
    "westbankjordanriver": "wj",
    "westbank": "wj",
    "yemen": "ye",
    "bermudaislands": "bm",
    "bermuda": "bm",
    "bouvetisland": "bv",
    "caboverde": "cv",
    "faroeislands": "fa",
    "faroes": "fa",
    "falklandislands": "fk",
    "falklands": "fk",
    "sainthelena": "xj",
    "southgeorgiasouthsandwichislands": "xs",
    "southgeorgia": "xs",
    "southsandwichislands": "xs",
    "belize": "bh",
    "costarica": "cr",
    "elsalvador": "es",
    "guatemala": "gt",
    "honduras": "ho",
    "nicaragua": "nq",
    "panama": "pn",
    "albania": "aa",
    "andorra": "an",
    "austria": "au",
    "belarus": "bw",
    "belgium": "be",
    "bosnia": "bn",
    "bosniaherzegovina": "bn",
    "herzegovina": "bn",
    "bulgaria": "bu",
    "croatia": "ci",
    "czechrepublic": "xr",
    "czechia": "xr",
    "denmark": "dk",
    "estonia": "er",
    "finland": "fi",
    "france": "fr",
    "germany": "gw",
    "gibraltar": "gi",
    "greece": "gr",
    "guernsey": "gg",
    "hungary": "hu",
    "iceland": "ic",
    "ireland": "ie",
    "eire": "ie",
    "isleman": "im",
    "italy": "it",
    "jersey": "je",
    "kosovo": "kv",
    "latvia": "lv",
    "liechtenstein": "lh",
    "lithuania": "li",
    "luxembourg": "lu",
    "macedonia": "xn",
    "malta": "mm",
    "montenegro": "mo",
    "moldova": "mv",
    "monaco": "mc",
    "netherlands": "ne",
    "norway": "no",
    "poland": "pl",
    "portugal": "po",
    "serbia": "rb",
    "romania": "rm",
    "russia": "ru",
    "russianfederation": "ru",
    "sanmarino": "sm",
    "slovakia": "xo",
    "slovenia": "xv",
    "spain": "sp",
    "sweden": "sw",
    "switzerland": "sz",
    "ukraine": "un",
    "vaticancity": "vc",
    "serbiamontenegro": "yu",
    "britishindianoceanterritory": "bi",
    "christmasisland": "xa",
    "cocosislands": "xb",
    "keelingislands": "xb",
    "comoros": "cq",
    "heardmcdonaldislands": "hm",
    "maldives": "xc",
    "mauritius": "mf",
    "mayotte": "ot",
    "réunion": "re",
    "reunion": "re",
    "seychelles": "se",
    "americansamoa": "as",
    "cookislands": "cw",
    "fiji": "fj",
    "frenchpolynesia": "fp",
    "guam": "gu",
    "johnstonatoll": "ji",
    "kiribati": "gb",
    "marshallislands": "xe",
    "micronesia": "fm",
    "federatedstatesmicronesia": "fm",
    "midwayislands": "xf",
    "nauru": "nu",
    "newcaledonia": "nl",
    "niue": "xh",
    "northernmarianaislands": "nw",
    "palau": "pw",
    "pitcairnisland": "pc",
    "samoa": "ws",
    "solomonislands": "bp",
    "tokelau": "tl",
    "tonga": "to",
    "tuvalu": "tv",
    "vanuatu": "nn",
    "wakeisland": "wk",
    "wallisfutuna": "wf",
    "wallis": "wf",
    "futuna": "wf",
    "argentina": "ag",
    "bolivia": "bo",
    "brazil": "bl",
    "chile": "cl",
    "colombia": "ck",
    "ecuador": "ec",
    "frenchguiana": "fg",
    "guyana": "gy",
    "paraguay": "py",
    "peru": "pe",
    "surinam": "sr",
    "uruguay": "uy",
    "venezuela": "ve",
    "anguilla": "am",
    "antiguabarbuda": "aq",
    "antigua": "aq",
    "barbuda": "aq",
    "aruba": "aw",
    "bahamas": "bf",
    "barbados": "bb",
    "britishvirginislands": "vb",
    "caribbeannetherlands": "ca",
    "caymanislands": "cj",
    "cuba": "cu",
    "curaçao": "co",
    "curacao": "co",
    "dominica": "dq",
    "dominicanrepublic": "dr",
    "grenada": "gd",
    "guadeloupe": "gp",
    "haiti": "ht",
    "jamaica": "jm",
    "martinique": "mq",
    "montserrat": "mj",
    "puertorico": "pr",
    "saintbarthélemy": "sc",
    "saintbarthelemy": "sc",
    "saintkittsnevis": "xd",
    "saintkitts": "xd",
    "nevis": "xd",
    "saintlucia": "xk",
    "saintmartin": "st",
    "saintvincentgrenadines": "xm",
    "saintvincent": "xm",
    "grenadines": "xm",
    "sintmaarten": "sn",
    "trinidadtobago": "tr",
    "trinidad": "tr",
    "tobago": "tr",
    "turkscaicosislands": "tc",
    "virginislandsunitedstates": "vi",
    "antarctica": "ay",
    "noplace": "xx",
    "unknown": "xx",
    "undetermined": "xx",
    "variousplaces": "vp",
    "various": "vp",
}

all_country_codes = set(code_by_state.values())
all_country_codes.update(code_by_country.values())

code_by_city = {
    "newyork": "nyu",
    "london":"enk",
    "edinburgh":"stk",
    "glasgow":"stk",
    "belfast": "nik",
    "cardiff": "wlk",
    "toronto": "onc",
    "montreal": "quc",
    "montréal": "quc",
    "vancouver": "bcc",
    "calgary": "abc",
    "ottawa": "onc",
    "edmonton": "abc",
    "winnipeg": "mbc",
    "Sydney": "xna",
    "Melbourne": "vra",
    "Brisbane": "qea",
    "Perth": "wea",
    "Adelaide": "xra",
}

code_can_be_expanded = {"xxu", "xxk", "xxc", "at"}

def flexible_split(raw:str, ignore_commas=False) -> list[str]:
    """
    splits a given string according to a variety of delimiters:
    1) if ; / & | are present, it will split on these
    2) if none of the above, then it will split on commas
    3) otherwise returns empty list or list with single entry
    e.g.
    blah blah   -> ['blah blah'] (1)
    blah, blah  -> ['blah', 'blah'] (2)
    blah, blah & duhh   -> ['blah, blah', 'duhh'] (2)
    blah, a; blah, b;duhh,c -> ['blah, a', 'blah, b', 'duhh,c'] (3)
    """
    processed = []
    raw = raw.strip()
    if not raw:
        return processed
    big_delimiters = re.compile(r"[;/&|]")
    # has_comma = raw.find(",") >= 0
    has_comma = False if ignore_commas else raw.find(",") >= 0
    has_big_delimiter = big_delimiters.search(raw) != None
    if has_big_delimiter or has_comma:
        if has_big_delimiter:
            expanded = big_delimiters.split(raw)
        else:
            expanded = raw.split(",")
        processed = [el.strip() for el in expanded if el]
    else:
        processed = [raw]
    return processed


def norm_langs(raw: str) -> list[str]:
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
    list_of_languages = []
    languages: list[str] = re.split("[,/]", raw.replace(" ", "").lower())
    for language in languages:
        lang_code = code_by_language.get(language, "")
        if not lang_code and language in list_of_language_codes:
            lang_code = language
        if lang_code:
            list_of_languages.append(lang_code)
        else:
            logger.warning(
                f"{language} is not a recognised language; it has been passed on unchanged."
            )
        # try:
        #     list_of_languages.append(code_by_language[language])
        # except KeyError as e:
        #     logger.warning(
        #         f"Warning: {e} is not a recognised language; it has been passed on unchanged."
        #     )
        #     list_of_languages.append(language)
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
    city_and_or_state = []
    for raw_place_name in split_raw_places:
        normed_place = norm_location(raw_place_name)
        if normed_place:
            city_and_or_state.append(raw_place_name.strip())
    return city_and_or_state


def check_country(country:str) -> str:
    normed = norm_location(country)
    # print(f"normed country: {normed}")
    return code_by_country.get(normed, "")

def check_state(state:str) -> str:
    normed = norm_location(state)
    # print(f"normed state: {normed}")
    return code_by_state.get(normed, "")

def check_city(place:str) -> str:
    normed = norm_location(place)
    # print(f"normed place: {normed}")
    return code_by_city.get(normed, "")


def get_city_and_state(place:str) -> tuple[str, str, str]:
    """
    need to decide if place is state or city, or both
    returns: [city, state, country_code]
    """
    undecided = norm_place(place)
    state, city, match = "", "", ""
    # full_city, full_state = "", ""
    elements_in_place = len(undecided)
    if elements_in_place > 0:
        if len(undecided) > 1:
            # *states must have a match; only famous cities have match
            #* if state does not match, there is a problem, even if city does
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


def get_country_code(country:str, place:str, row_num:int) -> tuple[str, str, str]:
    city, state, tmp_country_code = get_city_and_state(place)
    if len(country) < 4 and country.lower() not in ("us", "usa", "uk"):
        country_code = country.lower()
        if country_code:
            logger.warning(
                f"Record {row_num + 1}: the country '{country}' may already have been converted to a MARC code. Please check."
            )
    else:
        country_code = check_country(country)
        if country.strip() and not country_code:
            logger.warning(
                f"Record {row_num + 1}: country '{country}' could not be identified."
            )
    if country_code and country_code in code_can_be_expanded:
        country_code = tmp_country_code
        if not country_code:
            logger.warning(
                f"Record {row_num + 1}: place '{place}' could not be matched to a state/city MARC code for '{country}'."
            )
    return (city, state, country_code)


# def validate_record(record: Record, record_num: int, settings:Default_settings) -> bool:
#     # mandatory = [
#     #     "sublib",
#     #     "langs",
#     #     "title",
#     #     "country",
#     #     # "place",
#     #     "publisher",
#     #     "pub_year",
#     #     "pagination",
#     #     "size",
#     #     "sale_dates",
#     #     "barcode",
#     # ]
#     mandatory = settings.validation.mandatory_marc_fields
#     is_valid = False
#     # place_state_check = 0
#     for field in fields(record):
#         name = field.name
#         is_valid = True
#         # if name in ("place", "state"):
#             # place_state_check += 1
#         if name in mandatory and not getattr(record, name):
#             logger.warning(
#                 f"Record no. {record_num} is missing the mandatory field '{name}'."
#             )
#             is_valid = False

#     # if not place_state_check:
#     #     logger.warning( "A record must have EITHER a place OR a state specified; this lacks both.")
#     return is_valid


def norm_dates(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",")]


def norm_size(raw: str) -> int:
    raw = strip_unwanted(r"cm", raw)
    clean_value = int(raw) if raw.isnumeric() else -1
    return clean_value


def norm_illustrations(raw: str) -> str:
    """
    This is to convert old boolean version into the 3-way version
    """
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
    year = strip_unwanted(r"[\[\]]", year_raw)
    return year


def norm_authors(authors_raw:str) -> list[str]:
    processed = flexible_split(authors_raw, True)
    # print(f"\tnormed authors: {processed}")
    return processed


def norm_isbn(raw_isbn: str, row_num: int) -> str:
    isbn = re.sub(r"[\s-]", "", raw_isbn)
    if 10 > len(isbn) > 13:
        msg = f"Record {row_num + 1} has the non-standard isbn {raw_isbn}"
        logger.warning(msg)
    return isbn


def get_item_policy_from_hol_notes(raw_note: str) -> tuple[str, str]:
    ## TODO: if keeping, put trigger_string into settings
    # trigger_string = "**lib only**"
    trigger_string = "@@FIXED@@"
    if raw_note.lower().startswith(trigger_string.lower()):
        return (raw_note[len(trigger_string):], "LUO-DIG-Y")
        # return (raw_note, "")
    else:
        return (raw_note, "")
        # return (raw_note[len(trigger_string):], "LUO-DIG-Y")


def norm_barcode(raw_barcode: str, row_num: int) -> str:
    error_msg = validate_field_value(raw_barcode, FieldValidationRule(kind="barcode"))
    if error_msg:
        logger.warning(f"Record {row_num + 1}: {error_msg}")
    return raw_barcode


def strip_unwanted(pattern: str, raw: str) -> str:
    clean = re.sub(pattern, "", raw).strip()
    return clean


def trim_mistaken_decimals(value: str | int) -> str:
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].lstrip("-").isdigit():
        return text[:-2]
    return text


def check_for_approx(raw_string: str) -> tuple[str, bool]:
    """
    take a question mark in any position to mean the information is not certain.
    """
    clean, is_approx = re.subn(r"\?", "", raw_string)
    clean = trim_mistaken_decimals(clean).strip()
    return (clean, bool(is_approx))


# def trim_mistaken_decimals(value: str | int) -> str:
#     if not isinstance(value, str):
#         value = str(value)
#     if value.endswith(".0"):
#         value = value[:-2]
#     return value


def create_date_list(dates_raw: str) -> list[str]:
    dates_raw = re.sub(r"\s|\.0", "", dates_raw)
    # dates = dates_raw.split(",")
    dates = flexible_split(dates_raw)
    return dates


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
) -> list[Record]:
    current_time = datetime.now(timezone.utc)
    records: list[Record] = []
    logger.info("\n\n++++ Validating records")
    for row_num, row in enumerate(sheet):
        if not any(v.strip() for v in row.values()):
            logger.warning(f"Row {row_num} is empty.")
            continue
        resolved = _resolve_marc_row(row, settings)
        record = parse_row(
            resolved,
            row_num,
            current_time,
            settings,
        )
        records.append(record)
    return records


def parse_row(
    row: dict[str, str],
    row_num: int,
    current_time: datetime,
    settings: PatternSettings,
) -> Record:
    """
    coerces data into expected types
    performs first-pass validation
    """
    id = row_num
    sublibrary = row.get("sublib", "")
    langs = norm_langs(row.get("langs", ""))
    isbn = norm_isbn(row.get("isbn", ""), row_num)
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
    barcode = norm_barcode(row.get("barcode", ""), row_num)

    title = Title(title_orig, title_tr)
    subtitle = Title(subtitle_orig, subtitle_tr)
    parallel_title = Title(parallel_title_orig, parallel_title_tr)
    parallel_subtitle = Title(parallel_subtitle_orig, parallel_subtitle_tr)
    place, state, country_code = get_country_code(country_name, place, row_num)

    authors = norm_authors(row.get("authors", ""))
    artist = row.get("artist", "")
    call_number = row.get("call_number", "")

    if not donation and settings.name == "artcats":
        donation = "Anonymous donation"


    ##* logic: if more than one author, the first goes in 100, the remainder in 700
    ##  For the Strachan donation, the separate artist field is considered the first author
    if artist:
        if authors:
            authors = [artist, *authors]
        else:
            authors = [artist]
        artist = ""
    authors = process_authors(authors)

    record = Record(
        id,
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
    # validate_record(record, row_num + 1)
    return record


# def build_leader(record: Record) -> Result:
def build_000(record: Record) -> Result:
    """leader (0 is only for sorting purposes; should read 'LDR')"""
    tag = 0
    # blank = " "
    # content = "00000nam a22000003i 4500"
    record_len_00 = "00000"  # placeholder for record length
    record_status_05 = "n"  # "n" for new record
    record_type_06 = "a"  # "a" for language material
    biblio_level_07 = "m"  # "m" for monograph
    type_of_ctrl_08 = ISBD["BLANK"]  # no type of control
    char_coding_09 = "a"  # Unicode
    indicator_count_10 = "2"  # no indicators
    subfield_count_11 = "2"  # no subfields
    base_address_12 = "00000"  # placeholder for base address of data
    encoding_level_17 = "3"  # "3" for abbrieviated level
    cat_conventions_18 = "i"  # ISBD punctuation included
    multipart_indic_19 = ISBD["BLANK"]  # no multipart
    field_len_20 = "4"  # placeholder for length of field
    start_character_len_21 = "5"  # placeholder for length of starting character
    implementation_len_22 = "0"  # placeholder for implementation length
    undefined_23 = "0"  # placeholder for undefined length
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
    """date & time of transaction
    "The date requires 8 numeric characters in the pattern yyyymmdd. The time requires 8 numeric characters in the pattern hhmmss.f, expressed in terms of the 24-hour (00-23) clock."
    """
    tag = 5
    standard_time = record.timestamp.now(timezone.utc)
    ## NB: python produces this format: YYYY-MM-DD HH:MM:SS.ffffff, e.g. 2020-09-30 12:37:55.713351
    timestamp = str(standard_time).translate(str.maketrans("", "", " -:"))[:16]
    result = Result(Field(tag=link_num(tag), data=timestamp), None)
    return result


def build_008(record: Record) -> Result:
    """place & year of pub & main language"""
    # blank = "\\"
    # blank = " "
    blank = ISBD["BLANK"]
    tag = 8
    t = record.timestamp
    date_entered_on_file = str(t.year)[2:] + str(t.month).zfill(2) + str(t.day).zfill(2)
    pub_status = "s"
    date_1 = record.pub_year
    date_2 = 4 * "|"
    # region = check_for_detailed_region(record.country_code, record.state, record.place)
    region = record.country_code
    place_of_pub = f"{region:{blank}<3}"

    # books_configuration = [14*"|", " ", 2*"|"]
    # illustrations = "|a||" if record.is_illustrated else "||||"  ## pos 18-21
    illustrations = "||||" if record.illustrations.lower() == "none" else "|a||"  ## pos 18-21
    target_audience = "|"  ## 22
    form_of_item = "|"  ## 23
    nature_of_contents = "||||"  ## 24-27
    government_publication = "|"  ## 28
    conference_publication = "|"  ## 29
    festschrift = "|"  ## 30
    index = "|"  ## 31
    undefined = " "  ## 32
    literary_form = "|"  ## 33
    biography = "|"  ## 34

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

    lang = f"{record.langs[0]:{blank}<3}"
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
    result = Result(Field(tag=link_num(tag), data="".join(content)), None)
    return result


def build_033(record: Record) -> Result:
    """sales dates"""
    tag = 33
    if record.sale_dates:
        i1 = "0" if len(record.sale_dates) == 1 else "1"
        # i2 = "\\"
        i2 = ISBD["BLANK"]
        result = Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=date, code="a") for date in record.sale_dates],
            ),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_040(record: Record) -> Result:
    """Cataloguing source (Oxford)"""
    tag = 40
    # i1, i2 = "\\", "\\"
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="UkOxU", code="a"),
        Subfield(value="eng", code="b"),
        Subfield(value="rda", code="e"),
        Subfield(value="UkOxU", code="c"),
    ]
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content), None
    )
    return result


def build_245(record: Record) -> Result:
    """Title
    Field 245 ends with a period, even when another mark of punctuation is present, unless the last word in the field is an abbreviation, initial/letter, or data that ends with final punctuation.
    If the source data contains an alternative title, this is separated into a 246 field.
    """
    ## TODO:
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
        ## TODO: inject settings.alt_title_signifier into this one function. (OR inject settings into all, but no others use them...)
        # check_for_alt_title = title.split(settings.alt_title_signifier)
        # check_for_alt_title = title.split("*//*")
        check_for_alt_title = title.split(split_marker)
        if len(check_for_alt_title) > 1:
            title, alt_title = [el.strip() for el in check_for_alt_title]
            title, alt_title = [normalise_title(el) for el in check_for_alt_title]
            # alt_title_field = create_alternative_title(alt_title, record.langs[0]).is_ok
            alt_title_field = create_alternative_title(alt_title, record.langs[0])
        nonfiling, title = check_for_nonfiling(title)
        linkage = None
    i2 = nonfiling
    if title:
        content = []
        if linkage:
            content.append(linkage)
        if subtitle:
            # title += " :"
            # content.append(Subfield(value=title + " :", code="a"))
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
            result = Result([title_field, alt_title_field], error)
        else:
            result = Result(title_field, error)
        # result = Result(Field(tag=seq_num(tag), indicators=Indicators(i1, i2), subfields=content), error)
    else:
        result = Result(None, (tag, ""))
    return result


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
    """publisher & copyright"""
    tag = 264
    # i1 = "\\"
    i1 = ISBD["BLANK"]
    i2 = "1"  ## "Publication: Field contains a statement relating to the publication, release, or issuing of a resource."
    # i2 = 0  ## "Production: Field contains a statement relating to the production of a resource."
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
        result = Result([content, _copyright], error)
    else:
        result = Result(content, error)
    return result


def build_300(record: Record) -> Result:
    """physical description"""
    tag = 300
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]  ## "undefined"
    pages_content = (
        f"approximately {record.pagination} pages"
        if record.pagination_is_approx
        else f"{record.pagination} pages"
    )
    punctuation = ISBD["."] if record.series_title else ""
    size = Subfield(value=f"{record.size} cm{punctuation}", code="c")
    # if record.is_illustrated:
    if record.illustrations and record.illustrations.lower() != "none":
        pages = Subfield(value=pages_content + ISBD[":"], code="a")
        illustrations = Subfield(value=f"illustrations{ISBD[";"]}", code="b")
        content = [pages, illustrations, size]
    else:
        pages = Subfield(value=pages_content + ISBD[";"], code="a")
        content = [pages, size]
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content), None
    )
    return result


def build_336(record: Record) -> Result:
    """content type (boilerplate)"""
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
        result = Result([text_field, illus_field], None)
    else:
        result = Result(text_field, None)
    return result


def build_337(record: Record) -> Result:
    """media type (boilerplate)"""
    tag = 337
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="unmediated", code="a"),
        Subfield(value="rdamedia", code="2"),
    ]
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content), None
    )
    return result


def build_338(record: Record) -> Result:
    """carrier type (boilerplate)"""
    tag = 338
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [
        Subfield(value="volume", code="a"),
        Subfield(value="rdacarrier", code="2"),
    ]
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content), None
    )
    return result


def build_876(record: Record) -> Result:
    """
    notes / donations / barcode
    mandatory because of barcode
    """
    tag = 876
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [Subfield(value=record.barcode, code="p")]
    # if donation := record.donation:
    if record.donation:
        donation = create_art_tay_donation_note(record)
        if not donation:
            donation = record.donation
        else:
            logger.info(f"876 donor note formatted in Art / Tay style: {donation}")
        content.append(Subfield(value=donation, code="z"))
    if notes := record.hol_notes:
        content.append(Subfield(value=notes, code="z"))
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content), None
    )
    return result


def create_art_tay_donation_note(record:Record) -> str:
    """
    given the correct trigger at the beginning of a donation note,
    creates a standard Art & Taylorian Libraries donation note:
    ARTBL / TAYBL <donor> donation <Mmm YYYY> (= donation or accession date)
    If no trigger found, simply returns the
    """
    note = record.donation.strip()
    trigger = "@@"
    note_split: list[str] = []
    name = ""
    library = record.sublib if record.sublib else "ARTBL"
    if note.startswith(trigger):
        note_split = note[len(trigger):].split(trigger)
        note_split = [el for el in note_split if el]
        if note_split:
            name = note_split[0]
    match len(note_split):
        case 0:
            # out = note
            out = ""
        case 1:
            standard_time = record.timestamp.now(timezone.utc)
            formatted_date = standard_time.strftime("%b %Y")
            out = f"{library} {name} donation {formatted_date}"
        case 2:
            out = f"{library} {name} donation {note_split[1]}"
        case _:
            logger.warning(f"Record {record.id} contains a malformed ART / TAY donation note: {note}")
            out = note
    return out


def build_904(record: Record) -> Result:
    """authority (boilerplate)"""
    tag = 904
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    content = [Subfield(value="Oxford Local Record", code="a")]
    result = Result(
        Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
        None,
    )
    return result


def build_020(record: Record) -> Result:  ##optional
    """isbn (if exists) & volume (if there is an isbn)"""
    tag = 20
    # i1, i2 = "\\", "\\"
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    contents = []
    if record.isbn:
        contents.append(Subfield(value=record.isbn, code="a"))
        if record.volume:
            contents.append(Subfield(value=f"volume {record.volume}", code="q"))
    if contents:
        result = Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_852(record: Record) -> Result:  ##optional
    """call number (if exists)"""
    tag = 852
    i1, i2 = "0", "1"
    # i1, i2 = isbd["blank"], isbd["blank"]
    contents = []
    if value := record.call_number:
        contents.append(Subfield(value=value, code="h"))
        result = Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_100(record: Record) -> Result:  ##optional
    """Person chiefly responsible for the work (usually first author)
    where authors = [ [name, dates], ...]"""
    tag = 100
    i1 = "1"
    i2 = ISBD["BLANK"]
    ##* logic: if more than one author, the first goes in 100, the remainder in 700
    if record.authors:
        principle_author = get_author_subfields(record.authors[0])
        result = Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=principle_author), None,)
    else:
        result = Result(None, (tag, ""))
    return result


def build_700(record: Record) -> Result:  ##optional
    """Author(s) (if exists) where authors = [ [name, dates], ...]"""
    tag = 700
    i1 = "1"
    i2 = ISBD["BLANK"]
    ##* logic: if more than one author, the first goes in 100, the remainder in 700
    if len(record.authors) > 1:
        non_principle_authors = record.authors[1:]
        fields = []
        for author in non_principle_authors:
            contents = get_author_subfields(author)
            fields.append(
                Field(
                    tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents
                )
            )
        result = Result(
            fields,
            None
        )
    else:
        result = Result(None, (tag, ""))
    return result


def get_author_subfields(author: tuple[str, str]) -> list[Subfield]:
    contents = []
    name, dates = author
    if dates:
        dates += ISBD["."]
    else:
        name += ISBD["."]
    contents.append(Subfield(value=name, code="a"))
    if dates:
        contents.append(Subfield(value=dates, code="d"))
    return contents

# def build_951(record: Record) -> Result:  ##optional
#     """Holding (if exists)"""
#     tag = 951
#     i1 = ISBD["BLANK"]
#     i2 = ISBD["BLANK"]
#     contents = []
#     if value := record.hol_notes:
#         contents.append(Subfield(value=value, code="a"))
#         result = Result(
#             Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=contents), None,)
#     else:
#         result = Result(None, (tag, ""))
#     return result


def build_024(record: Record) -> Result:  ##optional
    """sales code (if exists)"""
    tag = 24
    i1 = "8"
    # i2 = "\\"
    i2 = ISBD["BLANK"]
    if record.sales_code:
        result = Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=record.sales_code, code="a")],
            ),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_041(record: Record) -> Result:  ##optional
    """language codes if not monolingual"""
    tag = 41
    i1 = "0"  ## "Item not a translation/does not include a translation."
    i2 = ISBD["BLANK"]  ## "(followed by) MARC language code"
    is_multi_lingual = len(record.langs) > 1
    if is_multi_lingual:
        ## OPTION 1
        # if record.title.transliteration:
        #     main_lang = record.langs[0]
        #     others = record.langs[1:]
        #     lang_list = f"$a{"$a".join(others)}$h{main_lang}"
        # else:
        #     lang_list = f"$a{"$a".join(record.lang)}"
        ## OPTION 2
        # main_lang = record.langs[0]
        # others = record.langs[1:]
        # lang_list = f"$a{"$a".join(others)}$h{main_lang}"
        # result = (build_field(41, [[i1,i2, lang_list]]))
        ## OPTION 3
        result = Result(
            Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[
                    Subfield(value=language, code="a") for language in record.langs
                ],
            ),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_246(
    record: Record, alternative_form="", language="eng"
) -> Result:  ##optional
    """
    Varying Form of Title
    Holds parallel Western title AND/OR original Chinese character title
    NB: Initial articles (e.g., The, La) are generally not recorded in field 246 unless the intent is to file on the article. [https://www.loc.gov/marc/bibliographic/bd246.html]
    """
    # tag = 246
    # i1 = "3"  ## "No note, added entry"
    if alternative_form:
        result = Result(create_alternative_title(alternative_form, language), None)
    else:
        result = create_parallel_title(record)
    return result


def create_parallel_title(record: Record) -> Result:
    tag = 246
    i1 = "3"  ## "No note, added entry"
    i2 = "1"  ## parallel title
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
    elif has_parallel_title:  ## (i.e. Western script)
        parallel_subtitle = normalise_title(record.parallel_subtitle.original)
        if len(record.langs) == 1:
            ## This arose in a catalogue with a second cover on the back with a different title
            ## TODO: However, it is a cludge and could produce incorrect results...
            logger.warning(f"Record {record.id + 1}: There is parallel title ({parallel_subtitle}) but only one language; I will assume that this is an 'other' title (see the LLC notes on field 246) with an explanatory note")
            i1 = "1"    ## Note, added entry
            i2 = "3"    ## Another title that appears ... that is not more appropriately indicated by one of the other values.
        lang = record.langs[1] if len(record.langs) > 1 else record.langs[0]
        _, parallel_title_without_initial_article = check_for_nonfiling(
            record.parallel_title.original, lang
        )
        parallel_title = parallel_title_without_initial_article
        parallel_title = (
            parallel_title[0].upper() + parallel_title[1:]
        )  # parallel titles must begin with capital letter even if article supressed

        # print(f"\t>>> (has p_t){lang=}: {parallel_title_without_article} <- {parallel_title}")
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
        result = Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def normalise_title(raw_title:str) -> str:
    title = raw_title.strip()
    if not title:
        return title
    # mappings = str.maketrans({
    #     "/": "—",
    # })
    title = title.replace("--","—")
    # title = title.replace("/","—")
    # title = title.translate(mappings)
    return title


def create_alternative_title(alternative_form: str, lang="eng") -> Field:
    ## Deals with alternative forms of a title, e.g. 1984*//*Nineteen Eighty-four
    ## NB. this doesn't deal with non-Western scripts (yet)
    tag = 246
    i1 = "3"  ## "No note, added entry"
    i2 = ISBD["BLANK"]  ## No type specified
    content = []
    if alternative_form.startswith("%%CORRECTION%%"):
        alternative_form = alternative_form[14:]
        i1 = "1"
        content.append(Subfield(value="Title should read: ", code="i"))
        logger.info("Title correction recorded.")

    _, alternative_title = check_for_nonfiling(alternative_form, lang)
    # content = [Subfield(value=alternative_title, code="a")]
    content.append(Subfield(value=alternative_title, code="a"))
    alternative_title_field = Field(
        tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content
    )
    return alternative_title_field


def build_490(record: Record) -> Result:  ## optional
    """Series Statement"""
    tag = 490
    i1 = "0"  ## Series not traced: No series added entry is desired for the series.
    # i2 = "\\"
    i2 = ISBD["BLANK"]
    series_title_text = record.series_title
    series_enum_text = record.series_enum
    if series_title_text and series_enum_text:
        series_title_text += ISBD[";"]
    series_title = Subfield(value=series_title_text, code="a")
    series_enum = Subfield(value=series_enum_text, code="v")
    content = []
    if series_title_text and series_enum_text:
        content.extend([series_title, series_enum])
    elif series_title_text:
        content.append(series_title)
    elif series_enum_text:
        content.append(series_enum)
    if content:
        result = Result(
            Field(tag=link_num(tag), indicators=Indicators(i1, i2), subfields=content),
            None,
        )
    else:
        result = Result(None, (tag, ""))
    return result


def build_500(record: Record) -> Result:  ##optional
    """general notes
    Punctuation - Field 500 ends with a period unless another mark of punctuation is present. If the final subfield is subfield $5, the mark of punctuation precedes that subfield.
    """
    tag = 500
    # i1, i2 = "\\", "\\"
    i1, i2 = ISBD["BLANK"], ISBD["BLANK"]
    # notes_text = add_period_if_necessary(record.notes)
    if record.notes:
        # notes_text = notes_text[0] + notes_text[1:]
        # split_notes = notes_text.split(split_marker)
        split_notes = record.notes.split(split_marker)
        contents = []
        for note in split_notes:
            note = add_period_if_necessary(note)
            note_field = Field(
                tag=link_num(tag),
                indicators=Indicators(i1, i2),
                subfields=[Subfield(value=note, code="a")],
            )
            contents.append(note_field)
        result = Result(
            contents,
            None,
        )
        # result = Result(
        #     Field(
        #         tag=link_num(tag),
        #         indicators=Indicators(i1, i2),
        #         subfields=[Subfield(value=notes_text, code="a")],
        #     ),
        #     None,
        # )
    else:
        result = Result(None, (tag, ""))
    return result


# TODO: need an item with both a Chinese title and subtitle to test the sequence number logic.
def build_880(
    record: Record, title_subfield, i1: str, i2: str, caller: int, internal_link_number: str
) -> None:  ##optional
    """Alternate Graphic Representation
    NB. unlike the other fields, this isn't called directly but by the linked field
    looks like: =880  31$6246-01$a中國書畫、陶瓷及藝術品拍賣會
    """
    tag = 880
    # blank = "\\"
    blank = ISBD["BLANK"]
    record.internal_link_number += 1
    # content = [Subfield(value=f"{str(caller):{"\\"}<3}-{internal_link_number}", code="6")]
    content = [Subfield(value=f"{str(caller):{blank}<3}-{internal_link_number}", code="6")]
    content.extend(title_subfield)
    field = Field(tag=str(tag), indicators=Indicators(i1, i2), subfields=content)
    record.links.append(field)


def process_authors(authors: list[str])-> list[tuple[str, str]]:
    """returns normalised name, dates; if no dates, then returns dates as empty string"""
    author_dates = re.compile(r"(^.*?)(\d.*$)")
    revised = []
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


def add_period_if_necessary(title: str) -> str:
    if title and title.rstrip()[-1] not in "?!.":
        # title += "."
        title += ISBD["."]
    return title


def check_if_mandatory(
    result: Result, is_mandatory: bool, *, record_num: int | None = None
) -> list[Field] | None:
    """
    silently suppresses optional fields if empty;
    stops with error if required field is empty
    """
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
            logger.warning(f"{prefix}{msg}")
            # raise MissingFieldError(msg)
    elif result.is_ok:
        if isinstance(result.is_ok, list):
            output = result.is_ok
        else:
            output = [result.is_ok]
    return output


# def line_prefix(numeric_tag: int) -> str:
#     display_tag = seq_num(numeric_tag)
# return f"={expand_tag(display_tag)}  "
def line_prefix(numeric_tag: int) -> str:
    display_tag = "LDR" if numeric_tag == 0 else link_num(numeric_tag)
    return f"={expand_tag(display_tag)}  "


def expand_tag(field_number: str) -> str:
    return str(field_number).zfill(3)


def link_num(internal_link_number: int) -> str:
    return str(internal_link_number).zfill(2)


def check_for_nonfiling(title: str, lang: str = "eng") -> tuple[str, str]:
    """
    Check for manual nonfiling indicator (@@) & returns its position + extracts it from title string
    if no manual indication, check for nonfiling words according to language of title"""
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
        # for article in nonfiling_words[lang]:
        # if lang not in nonfiling_words.keys():
        if lang not in nonfiling_words:
            logger.critical(f"The language {lang} is not recognised for non-filing.")
            return result
        for article in nonfiling_words[lang]:
            # test = re.match(f"({article}\\s+[^\\w\\s]?)\\w", title, re.I)
            test = re.match(f"({article}\\s+)[^\\w\\s]?\\w", title, re.I)
            if test:
                index = test.span()[1] - 1
                title_without_initial_article = title[index:]
                result = (str(index), title_without_initial_article)
                break
    return result


def build_marc_records(records: list[Record], mandatory_marc_fields:dict) -> list[PyRecord]:
    ## NB. This differs from the non-pymarc version
    marc_records: list[PyRecord] = []
    for i, record in enumerate(records):
        logger.info(f"Building marc record no.{i+1}")
        marc = apply_marc_logic(record, mandatory_marc_fields)
        marc_records.append(marc)
    return marc_records


def apply_marc_logic(record: Record, mandatory_marc_fields: dict[str | int, bool]) -> PyRecord:
    fields_to_deploy: tuple[Callable[[Record], Result], ...] = (
        build_000,
        build_040,  # cataloguing source: Oxford (boilerplate)
        build_336,  # content type (boilerplate)
        build_337,  # media type (boilerplate)
        build_338,  # carrier type (boilerplate)
        build_904,  # authority Ox Local Record (boilerplate)
        build_005,  # timestamp (boilerplate)
        build_008,  # pub details
        build_033,  # sale date
        build_245,  # title
        build_264,  # publisher & copyright
        build_300,  # physical description
        build_490,  # series statement
        build_876,  # notes / barcode
        build_020,  # isbn
        build_024,  # sales code
        build_041,  # language if not monolingual
        build_246,  # parallel title
        build_500,  # general notes
        build_100,  # artist
        build_700,  # author(s)
        build_852,  # call number
    )
    pymarc_record = PyRecord()
    for builder in fields_to_deploy:
        field_num = int(builder.__name__[6:])
        tag_key = f"{field_num:03d}"
        is_mandatory = bool(
            mandatory_marc_fields.get(
                tag_key, mandatory_marc_fields.get(field_num, False)
            )
        )
        build_output: Result = builder(record)
        returned_fields = check_if_mandatory(
            build_output, is_mandatory, record_num=record.id + 1
        )
        if returned_fields:
            if builder.__name__ == "build_000":
                pymarc_record.leader = Leader(returned_fields[0].value())
            else:
                for pyfield in returned_fields:
                    pymarc_record.add_ordered_field(pyfield)
    for link in record.links:
        pymarc_record.add_ordered_field(link)
    return pymarc_record


@dataclass(frozen=True)
class MarcExportResult:
    mrk_path: Path
    mrc_path: Path
    chu_path: Path | None
    log_path: Path
    warnings: tuple[str, ...]


class _WarningCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


def save_as_marc_files(
    rows_from_gui: list[dict[str, str]],
    file_name_with_path: Path,
    settings: PatternSettings,
    *,
    create_chu_file: bool = True,
    user: UserContext | None = None,
) -> MarcExportResult:
    """
    Saves the record set as .mrk, .mrc, and .log files;
    depending on settings, also creates an excel CHU file
    for once the marc files have been uploaded to ALMA.
    """
    output_base = Path(file_name_with_path)
    output_base.parent.mkdir(parents=True, exist_ok=True)
    collector = _WarningCollector()
    logger.addHandler(collector)
    try:
        records = parse_rows_into_records(rows_from_gui, settings)
        marc_records = build_marc_records(records, settings.mandatory_marc_fields)
        mrk_path, mrc_path = write_marc21_files(marc_records, output_base)

        chu_path: Path | None = None
        if create_chu_file:
            chu_path = write_chu_file(
                records,
                output_base,
                initials=user.initials if user is not None else "",
                email=user.email if user is not None else "",
            )
    finally:
        logger.removeHandler(collector)

    log_path = output_base.with_suffix(".log")
    log_lines = [
        f"MARC 21 Export Log ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')})",
        f"Records processed: {len(records)}",
        f"Warnings: {len(collector.messages)}",
        "",
        *(collector.messages if collector.messages else ["No warnings."]),
    ]
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    return MarcExportResult(
        mrk_path=mrk_path,
        mrc_path=mrc_path,
        chu_path=chu_path,
        log_path=log_path,
        warnings=tuple(collector.messages),
    )


def write_chu_file(
    marc_records: list[Record],
    file_name_with_path: Path,
    *,
    initials: str = "",
    email: str = "",
) -> Path:
    chu_path = file_name_with_path.with_name(
        f"holdingsupdate-{file_name_with_path.stem}.CHU.xlsx"
    )
    chu_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws: Worksheet = wb.active  # type: ignore[assignment]
    ws.title = "Recorded data"

    dark_blue = "24069B"
    lighter_dark_blue = "366092"
    light_cyan = "D2EEE7"

    ws.merge_cells("A1:E1")
    ws["A1"] = "Alma holdings information update form"

    header_font = openpyxl.styles.Font(
        name="Arial", size=16, bold=True, color=dark_blue
    )
    header_fill = openpyxl.styles.PatternFill(
        start_color=light_cyan, end_color=light_cyan, fill_type="solid"
    )
    header_alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    cell = ws["A1"]
    cell.font = header_font
    cell.fill = header_fill
    cell.alignment = header_alignment
    ws["F1"].fill = header_fill
    ws.row_dimensions[1].height = 45

    today = date.today().strftime("%d %b %Y")
    ws["A2"] = f"Date: {today}"
    ws["C2"] = "Initials:"
    ws["C2"].alignment = openpyxl.styles.Alignment(horizontal="right")
    ws["D2"] = initials
    ws["E2"] = "Contact e-mail:"
    ws["E2"].alignment = openpyxl.styles.Alignment(horizontal="right")
    ws["F2"] = email
    ws["G2"] = "(Always e-mail)"

    named_ranges = {
        "WhenEmail": "G2",
        "ContactEmail": "F2",
    }
    for name, coord in named_ranges.items():
        ref = f"{quote_sheetname(ws.title)}!{absolute_coordinate(coord)}"
        wb.defined_names.add(DefinedName(name=name, attr_text=ref))

    for col in ("A", "B", "C", "D", "E", "F"):
        sub_cell = ws[f"{col}2"]
        sub_cell.fill = header_fill
        sub_cell.font = openpyxl.styles.Font(
            name="Arial", size=8, bold=False, color=lighter_dark_blue
        )
    ws["G2"].fill = openpyxl.styles.PatternFill()
    ws["G2"].font = openpyxl.styles.Font(
        name="Arial", size=7, bold=False, color=lighter_dark_blue
    )
    ws.row_dimensions[2].height = 10

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 20
    ws.column_dimensions["D"].width = 12
    ws.column_dimensions["E"].width = 20
    ws.column_dimensions["F"].width = 30

    default_row_height = 13
    headers = ["Barcode", "Library", "Location", "Item Policy", "Process", "Shelfmark"]
    for col_idx, header in enumerate(headers, start=1):
        hdr_cell = ws.cell(row=3, column=col_idx, value=header)
        hdr_cell.font = openpyxl.styles.Font(name="Arial", bold=True, size=10)
        hdr_cell.alignment = openpyxl.styles.Alignment(horizontal="left")
    ws.row_dimensions[3].height = default_row_height

    for row_idx, record in enumerate(marc_records, start=4):
        chu_row = [record.barcode, "", "", record.item_policy, "Relocating to CSF", ""]
        for col_idx, value in enumerate(chu_row, start=1):
            data_cell = ws.cell(row=row_idx, column=col_idx, value=value)
            data_cell.alignment = openpyxl.styles.Alignment(horizontal="left")
            data_cell.font = openpyxl.styles.Font(name="Arial", bold=False, size=10)
        ws.row_dimensions[row_idx].height = default_row_height

    wb.save(chu_path)
    return chu_path


def write_marc21_files(
    records: list[PyRecord], file_name_and_path: Path
) -> tuple[Path, Path]:
    logger.info(
        f"\nWriting {len(records)} marc21 record(s) to {file_name_and_path.with_suffix('')}.mrk / .mrc"
    )
    mrk_path = file_name_and_path.with_suffix(".mrk")
    mrc_path = file_name_and_path.with_suffix(".mrc")
    write_mrk_files(records, mrk_path)
    write_mrc_binaries(records, mrc_path)
    return mrk_path, mrc_path


def write_mrk_files(data: list[PyRecord], file_name: Path = Path("out.mrk")) -> None:
    file_name.parent.mkdir(parents=True, exist_ok=True)
    with open(file_name, "w", newline="", encoding="utf-8") as fh:
        writer = TextWriter(fh)
        for record in data:
            writer.write(record)
        writer.close()


def write_mrc_binaries(data: list[PyRecord], file_name: Path = Path("out.mrc")) -> None:
    file_name.parent.mkdir(parents=True, exist_ok=True)
    with open(file_name, "wb") as fh:
        writer = MARCWriter(fh)
        for record in data:
            writer.write(record)
        writer.close()


_MRK_DATA_LINE_RE = re.compile(r"^(=[0-9]{3})\s{2}(.{2})(.*)$")
_MRK_CTRL_LINE_RE = re.compile(r"^(=(?:LDR|00[0-9]))\s{2}(.*)$")
_MRK_SUBFIELD_RE = re.compile(r"(\$[a-z0-9])")


def _format_mrk_subfields_html(body: str) -> str:
    parts = _MRK_SUBFIELD_RE.split(body)
    rendered: list[str] = []
    for part in parts:
        if not part:
            continue
        if _MRK_SUBFIELD_RE.fullmatch(part):
            rendered.append(f'<span class="mrk-sf">{html.escape(part)}</span>')
        else:
            rendered.append(html.escape(part))
    return "".join(rendered)


def format_mrk_as_html(mrk_text: str) -> str:
    blocks = [block for block in re.split(r"\r?\n\s*\r?\n", mrk_text.strip()) if block.strip()]
    total = len(blocks)
    record_sections: list[str] = []

    for idx, block in enumerate(blocks):
        lines_html: list[str] = []
        for raw_line in block.splitlines():
            if ctrl_match := _MRK_CTRL_LINE_RE.match(raw_line):
                tag, body = ctrl_match.groups()
                prefix_html = f'<span class="mrk-tag">{html.escape(tag)}</span>'
                value_html = html.escape(body)
            elif data_match := _MRK_DATA_LINE_RE.match(raw_line):
                tag, ind, body = data_match.groups()
                prefix_html = (
                    f'<span class="mrk-tag">{html.escape(tag)}</span>'
                    f'  <span class="mrk-ind">{html.escape(ind)}</span>'
                )
                value_html = _format_mrk_subfields_html(body)
            else:
                prefix_html = ""
                value_html = html.escape(raw_line)
            lines_html.append(
                f'<div class="mrk-line">'
                f'<span class="mrk-prefix">{prefix_html}</span>'
                f'<span class="mrk-value">{value_html}</span>'
                f"</div>"
            )

        record_sections.append(
            f'<section id="mrk-rec-{idx}" class="mrk-record">'
            f'<div class="mrk-record-header">Record {idx + 1} of {total}</div>'
            f'{"".join(lines_html)}'
            f"</section>"
        )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        "  <style>\n"
        "    * { box-sizing: border-box; }\n"
        "    body.mrk-body {\n"
        "      margin: 0;\n"
        "      padding: 0.75rem;\n"
        "      background-color: #f8fafc;\n"
        "      color: #1f2937;\n"
        '      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;\n'
        "      font-size: 0.8rem;\n"
        "      line-height: 1.45;\n"
        "    }\n"
        "    .mrk-record {\n"
        "      background-color: #ffffff;\n"
        "      border: 1px solid #e2e8f0;\n"
        "      border-left: 3px solid #cbd5e1;\n"
        "      border-radius: 6px;\n"
        "      padding: 0.5rem 0.65rem;\n"
        "      margin-bottom: 0.75rem;\n"
        "      transition: border-color 180ms ease, background-color 180ms ease;\n"
        "    }\n"
        "    .mrk-record.mrk-record-active {\n"
        "      border-color: #93c5fd;\n"
        "      border-left: 4px solid #2563eb;\n"
        "      background-color: #f8fbff;\n"
        "    }\n"
        "    .mrk-record-header {\n"
        '      font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;\n'
        "      font-size: 0.72rem;\n"
        "      font-weight: 600;\n"
        "      text-transform: uppercase;\n"
        "      letter-spacing: 0.04em;\n"
        "      color: #64748b;\n"
        "      margin-bottom: 0.35rem;\n"
        "      padding-bottom: 0.25rem;\n"
        "      border-bottom: 1px solid #f1f5f9;\n"
        "    }\n"
        "    .mrk-record.mrk-record-active .mrk-record-header { color: #1d4ed8; }\n"
        "    .mrk-line {\n"
        "      display: grid;\n"
        "      grid-template-columns: 5.5rem minmax(0, 1fr);\n"
        "      column-gap: 0.35rem;\n"
        "      padding: 0.08rem 0;\n"
        "    }\n"
        "    .mrk-prefix { white-space: pre; }\n"
        "    .mrk-tag { color: #1e3a8a; font-weight: 700; }\n"
        "    .mrk-ind { color: #0f766e; font-weight: 600; }\n"
        "    .mrk-value { min-width: 0; overflow-wrap: anywhere; word-break: break-word; }\n"
        "    .mrk-sf { color: #b45309; font-weight: 700; }\n"
        "  </style>\n"
        "</head>\n"
        '<body class="mrk-body">\n'
        f'{"".join(record_sections)}\n'
        "</body>\n"
        "</html>\n"
    )


## TODO: rethink this CLI version; not up-to-date
# def run() -> None:
#     # for file in Path(settings.data_dir).glob("*.xls[xm]"):
#     extensions = ["*.xlsx", "*.xlsm", "*.csv", "*.tsv"]
#     file_list: list[Path] = []
#     for ext in extensions:
#         file_list.extend(Path(settings.data_dir).glob(ext))

#     print(f"There {len(file_list)} files to process.")
#     for file in file_list:
#         # is_excel_file = file.suffix.startswith(".xl")
#         logger.info(f"\n>>>>> processing: {file.name}")
#         print(f">>>>> now processing: {file}>{file.name} ({file.suffix})")
#         headers, raw_rows = parse_file_into_rows(file, True)
#         # if is_excel_file:
#         #     headers, raw_rows = parse_file_into_rows(file)
#         # else:
#         #     headers, raw_rows = extract_from_csv(file)
#         records = parse_rows_into_records(raw_rows)
#         del headers
#         del raw_rows
#         # marc_records = build_pymarc_records(records)
#         marc_records = build_marc_records(records)
#         del records
#         write_marc21_files(marc_records, file)
