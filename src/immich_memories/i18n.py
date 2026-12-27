"""The words a film prints, in the film's language.

Dates, month and weekday names come from CLDR through Babel. Everything else a
title, a trip card or a holiday label says is a template in
`locales/<code>/LC_MESSAGES/messages.po`, read with Babel at run time (no
compiled .mo files). A key a catalogue lacks falls back to English.

The English and French catalogues are written by hand. The others were drafted
by an AI and say so in their headers; a native speaker's correction is welcome.
"""

from __future__ import annotations

import contextlib
import gettext
import io
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import date
from functools import lru_cache
from operator import itemgetter
from pathlib import Path

from babel import Locale
from babel.dates import format_date, format_skeleton, get_month_names
from babel.lists import format_list

# Film-text languages, as the config spells them.
SUPPORTED_LOCALES = [
    "en",
    "fr",
    "nl",
    "de",
    "es",
    "it",
    "pt-BR",
    "pt-PT",
    "pl",
    "cs",
    "sv",
    "ru",
    "ja",
    "zh-Hans",
    "ko",
]
DEFAULT_LOCALE = "en"

# The language each film locale is, as the title prompt names it.
LANGUAGE_NAMES = {
    "en": "English",
    "fr": "French",
    "nl": "Dutch",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt-BR": "Brazilian Portuguese",
    "pt-PT": "European Portuguese",
    "pl": "Polish",
    "cs": "Czech",
    "sv": "Swedish",
    "ru": "Russian",
    "ja": "Japanese",
    "zh-Hans": "Simplified Chinese",
    "ko": "Korean",
}

# Scripts without letter case, whose month names read best as numbers.
_CJK_LOCALES = frozenset({"ja", "zh-Hans", "ko"})
# What a system locale says, mapped to a film language ("pt" alone is Portugal's).
_SYSTEM_ALIASES = {
    "pt_br": "pt-BR",
    "pt": "pt-PT",
    "zh_cn": "zh-Hans",
    "zh_sg": "zh-Hans",
    "zh": "zh-Hans",
    # WHY: no Traditional Chinese catalogue exists yet; a host asking for it
    # reads better in Simplified than falling all the way back to English.
    "zh_tw": "zh-Hans",
    "zh_hk": "zh-Hans",
}

# POSIX precedence order for the locale environment (see `man 7 locale`).
# LANGUAGE is a colon-separated preference list, most preferred first.
_LOCALE_ENV_VARS = ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")
# What every one of these spells as "no preference stated".
_NO_PREFERENCE = {"", "c", "posix", "c.utf-8", "c.utf8"}

LOCALES_DIR = Path(__file__).parent / "locales"


def babel_locale(code: str) -> Locale:
    """The Babel locale for a film language ("pt-BR" -> pt_BR); English when unknown."""
    try:
        return Locale.parse(code.replace("-", "_"))
    except (ValueError, TypeError):
        return Locale.parse(DEFAULT_LOCALE)


def film_babel_locale(code: str) -> Locale:
    """The Babel locale the film's own words follow: English film text is British."""
    # Babel's plain "en" is American: "July 21", and a comma before the last "and".
    return babel_locale("en_GB" if code == "en" else code)


def spoken_list(names: Sequence[str], locale: str) -> str:
    """Names as a sentence says them: "Pat", "Pat and Lou", "Pat, Lou and Remy" ("et", "und")."""
    if len(names) <= 1:
        return "".join(names)
    return format_list(list(names), locale=film_babel_locale(locale))


def _supported(code: str) -> str:
    return code if code in SUPPORTED_LOCALES else DEFAULT_LOCALE


@lru_cache(maxsize=32)
def _catalogue(code: str) -> tuple[dict[str, object], Callable[[int], int]]:
    """msgid -> msgstr (a tuple of plural forms for a plural message), and the plural rule."""
    from babel.messages.pofile import read_po

    path = LOCALES_DIR / code.replace("-", "_") / "LC_MESSAGES" / "messages.po"
    if not path.is_file():
        return {}, lambda n: int(n != 1)
    with path.open("rb") as handle:
        catalogue = read_po(handle, locale=code.replace("-", "_"))
    strings: dict[str, object] = {}
    for message in catalogue:
        key = str(message.id[0] if isinstance(message.id, (tuple, list)) else message.id)
        if key and message.string:
            strings[key] = message.string
    return strings, gettext.c2py(catalogue.plural_expr)


def film_texts(locale_code: str) -> dict[str, tuple[str, ...]]:
    """Every template this language's own catalogue carries, key -> its forms.

    A plural message gives all its forms ("{n} Tag", "{n} Tage"); a key the
    catalogue lacks is absent, not filled from English.
    """
    strings = _catalogue(_supported(locale_code))[0]
    return {
        key: tuple(map(str, value)) if isinstance(value, tuple) else (str(value),)
        for key, value in strings.items()
    }


def film_text(key: str, locale_code: str = DEFAULT_LOCALE, **values: object) -> str:
    """The catalogue's template for `key` in this language, filled with `values`.

    A key the language lacks takes the English template, so a half-translated
    catalogue still prints a whole title.
    """
    template = _catalogue(_supported(locale_code))[0].get(key) or _catalogue(DEFAULT_LOCALE)[0].get(
        key, key
    )
    if isinstance(template, tuple):
        template = template[0]
    return str(template).format(**values)


def film_text_n(key: str, n: int, locale_code: str = DEFAULT_LOCALE, **values: object) -> str:
    """A plural template: the form this language uses for `n`, filled with `n` and `values`."""
    strings, plural = _catalogue(_supported(locale_code))
    forms = strings.get(key)
    if not isinstance(forms, tuple):
        strings, plural = _catalogue(DEFAULT_LOCALE)
        forms = strings.get(key, (key,))
    assert isinstance(forms, tuple)
    form = forms[min(plural(n), len(forms) - 1)]
    return str(form).format(n=n, **values)


@lru_cache(maxsize=32)
def get_translator(
    locale_code: str, domain: str = "messages"
) -> gettext.GNUTranslations | gettext.NullTranslations:
    """Read the shipped PO catalogue, including its plural rules, without a build step."""
    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    code = _supported(locale_code)
    path = LOCALES_DIR / code.replace("-", "_") / "LC_MESSAGES" / f"{domain}.po"
    if not path.is_file():
        return gettext.NullTranslations()
    with path.open("rb") as handle:
        catalogue = read_po(handle, locale=code.replace("-", "_"))
    compiled = io.BytesIO()
    write_mo(compiled, catalogue)
    compiled.seek(0)
    return gettext.GNUTranslations(compiled)


def _capitalised(word: str) -> str:
    return word[:1].upper() + word[1:]


def month_name_forms(month: int, locale_code: str = "en") -> dict[str, str]:
    """Every spelling of a month a template may want.

    `month` is the standalone name capitalised for the start of a title
    ("Juillet"), `month_lc` the same in lower case for the middle of one
    ("juillet"), `month_of` the form a day number takes ("14 lipca" in Polish,
    "14 июля" in Russian), `month_num` the number (CJK titles write "7月").
    """
    if not 1 <= month <= 12:
        raise ValueError(f"Month must be 1-12, got {month}")
    code = _supported(locale_code)
    where = babel_locale(code)
    if code in _CJK_LOCALES:
        standalone = formatted = get_month_names("abbreviated", "format", where)[month]
    else:
        standalone = get_month_names("wide", "stand-alone", where)[month]
        formatted = get_month_names("wide", "format", where)[month]
    return {
        "month": _capitalised(standalone),
        "month_lc": standalone,
        "month_of": formatted,
        "month_num": str(month),
    }


def get_month_name(month: int, locale_code: str = "en") -> str:
    """The month's standalone name, capitalised for a title ("Juillet", "Lipiec", "7月")."""
    return month_name_forms(month, locale_code)["month"]


def written_day(when: date, locale_code: str = "en", *, year: bool = False) -> str:
    """A day as every title, story name and caption of a film writes it.

    "21 July", "21. Juli", "21 de julio", "7月21日"; with `year`, "21 July 2025". The order
    and the small words are CLDR's for the language.
    """
    where = film_babel_locale(locale_code)
    text = (
        format_date(when, "long", locale=where)
        if year
        else format_skeleton("MMMMd", when, locale=where)
    )
    # Russian's no-break spaces have no glyph in some title and caption fonts.
    return text.replace("\u202f", " ").replace("\xa0", " ")


def get_ordinal(n: int, locale_code: str = "en") -> str:
    """An ordinal number as a title prints it: "1st", "1ère", "1.", "1º".

    English picks its suffix from CLDR's ordinal plural rule; every other
    language has a template in its catalogue, with an optional `ordinal.1`
    for a first that is spelled differently.
    """
    code = _supported(locale_code)
    if code == DEFAULT_LOCALE:
        suffix = {"one": "st", "two": "nd", "few": "rd"}.get(
            babel_locale(code).ordinal_form(n), "th"
        )
        return f"{n}{suffix}"
    strings = _catalogue(code)[0]
    if n == 1 and "ordinal.1" in strings:
        return str(strings["ordinal.1"])
    return film_text("ordinal", code, n=n)


def _env_locale_candidates() -> list[str]:
    """Locale candidates from the environment, in POSIX precedence order.

    `locale.getdefaultlocale()` is deprecated (3.11+) and gone in 3.15, and it
    only ever read this same environment anyway. LANGUAGE is a colon-separated
    preference list; the others name one locale each.
    """
    candidates: list[str] = []
    for var in _LOCALE_ENV_VARS:
        for item in os.environ.get(var, "").split(":"):
            if item.strip().casefold() not in _NO_PREFERENCE:
                candidates.append(item.strip())
    return candidates


def _macos_apple_locale() -> str | None:
    """The user's macOS language setting, read only when the environment
    carries no preference at all.

    launchd and cron jobs — the daily automation run — start with no LANG,
    unlike an interactive Terminal session, so without this a Mac host spoke
    French at the command line and English on its own schedule.
    """
    if sys.platform != "darwin":
        return None
    with contextlib.suppress(Exception):
        # WHY: `defaults` is a subprocess call out to macOS preferences, not
        # file or environment state this process already holds.
        result = subprocess.run(
            ["defaults", "read", "-g", "AppleLocale"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    return None


def detect_system_locale() -> str:
    """The film language this host's own locale asks for, or English."""
    candidates = _env_locale_candidates()
    if not candidates and (apple_locale := _macos_apple_locale()):
        candidates.append(apple_locale)
    for candidate in candidates:
        folded = candidate.casefold()
        for key in (folded, folded.split("_")[0].split("-")[0]):
            code = _SYSTEM_ALIASES.get(key) or next(
                (c for c in SUPPORTED_LOCALES if c.casefold() == key), None
            )
            if code:
                return code
    return DEFAULT_LOCALE


def resolve_film_locale(value: str | None) -> str:
    """The film's language: the configured locale, with "auto" following the
    host machine, which, deployed next to Immich, is the server's locale.

    Every piece of text drawn into the film (titles, dividers, location
    cards, the LLM title prompt, holiday labels) resolves through this one
    function so "auto" is never seen past the config boundary."""
    if value in SUPPORTED_LOCALES:
        return value
    if value == "auto":
        return detect_system_locale()
    return DEFAULT_LOCALE


def _supported_language(value: str) -> str | None:
    tag = value.strip().lower().replace("_", "-")
    supported = {code.lower(): code for code in SUPPORTED_LOCALES}
    if tag in supported:
        return supported[tag]
    if tag in {"zh", "zh-cn", "zh-sg"}:
        return "zh-Hans"
    if tag == "pt":
        return "pt-PT"
    return supported.get(tag.split("-")[0])


def resolve_ui_locale(accept_language: str, *, preference: str = "auto") -> str:
    """Use the saved UI choice, or the supported browser language, else English."""
    if chosen := _supported_language(preference):
        return chosen
    candidates: list[tuple[float, str]] = []
    for item in accept_language.split(","):
        tag, *parameters = item.strip().split(";")
        quality = 1.0
        try:
            for parameter in parameters:
                if parameter.strip().startswith("q="):
                    quality = float(parameter.strip()[2:])
        except ValueError:
            continue
        if 0 < quality <= 1 and (code := _supported_language(tag)):
            candidates.append((quality, code))
    candidates.sort(key=itemgetter(0), reverse=True)
    return candidates[0][1] if candidates else DEFAULT_LOCALE


# No "y"/"Y": French treats an initial y as a consonant in most everyday
# words and names ("le yaourt", "Yokohama", "Yuna"), so it never elides.
_FRENCH_ELISION_VOWELS = frozenset("aàâeéèêëiîïoôuùûühAÀÂEÉÈÊËIÎÏOÔUÙÛÜH")

# h aspiré: well-known place names and common nouns that keep their "h" as a
# consonant ("le Havre", never "l'Havre"). Lexical, not a rule -- only the
# exceptions a title is likely to actually name are listed. "Hérault" looks
# the same shape but is h muet in common usage ("l'Hérault"), so it is kept
# off this list rather than added to it.
_FRENCH_ASPIRATED_H_PLACES = frozenset(
    {
        "havre", "haye", "havane", "hulpe", "hainaut", "hollande", "hongrie",
        "huy", "hasselt", "hambourg", "honduras", "hanovre", "helsinki",
        "hawaï", "hawai", "himalaya", "hongkong",
    }
)  # fmt: skip
_FRENCH_ASPIRATED_H_COMMON_NOUNS = frozenset(
    {"haricot", "haricots", "hibou", "hiboux", "héros", "hockey", "honte", "hutte"}
)
# A capitalised H name not on the aspiré list above is still not elided by
# default: "when unsure, don't elide" a proper noun. Only a name confirmed
# h muet in common usage (Hérault) is exempted from that caution.
_FRENCH_ELIDABLE_H_NAMES = frozenset({"hérault", "hélène"})


def _elided(word: str, next_word: str) -> str:
    if not next_word or next_word[0] not in _FRENCH_ELISION_VOWELS:
        return f"{word} {next_word}"
    folded = next_word.casefold()
    if folded in _FRENCH_ASPIRATED_H_PLACES or folded in _FRENCH_ASPIRATED_H_COMMON_NOUNS:
        return f"{word} {next_word}"
    if (
        next_word[0].casefold() == "h"
        and next_word[:1].isupper()
        and folded not in _FRENCH_ELIDABLE_H_NAMES
    ):
        return f"{word} {next_word}"
    prefix = "l" if word.casefold() in ("le", "la") else "d"
    cased = prefix.upper() if word[:1].isupper() else prefix
    return f"{cased}'{next_word}"


def elide_french(text: str) -> str:
    """French "de/le/la" before a vowel written "d'/l'" ("de Anne" -> "d'Anne").

    Filled templates and model titles get the facts right and this grammar wrong, and the
    rule is deterministic, so text is elided rather than refused over it.
    """
    return re.sub(
        r"\b(de|le|la)\s+([^\W\d_]+)",
        lambda m: _elided(m.group(1), m.group(2)),
        text,
        flags=re.IGNORECASE,
    )
