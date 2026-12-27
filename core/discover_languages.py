# SPDX-License-Identifier: GPL-3.0-or-later
"""The languages of a game: one fixed English name for every spelling.

The sites write languages in many ways ("Eng", "Deutsch", "Simplified Chinese",
`zh-Hans`). `names_of()` reads text and `from_code()` a VNDB code; both give
names from `LANGUAGES`, the values of the Discover filter and of saved searches.

An alias is exact. Text without a known name gives none, so a game shows as
unknown and never with a wrong language. Raise `INDEX_FORMAT`
(`core/catalog_discover.py`) with a change here, so every index is built again.

This module is pure: only the Discover index and its query use it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

# `DISCOVER_LANGUAGES` in `ui/src/utils/discoverView.ts` is the same list. A
# name is stored in saved searches: add names, never rename one.
LANGUAGES: tuple[str, ...] = (
    "Arabic",
    "Basque",
    "Belarusian",
    "Bosnian",
    "Bulgarian",
    "Catalan",
    "Chinese",
    "Croatian",
    "Czech",
    "Danish",
    "Dutch",
    "English",
    "Esperanto",
    "Estonian",
    "Filipino",
    "Finnish",
    "French",
    "Galician",
    "German",
    "Greek",
    "Hebrew",
    "Hindi",
    "Hungarian",
    "Indonesian",
    "Irish",
    "Italian",
    "Japanese",
    "Kazakh",
    "Korean",
    "Latvian",
    "Lithuanian",
    "Macedonian",
    "Malay",
    "Norwegian",
    "Persian",
    "Polish",
    "Portuguese",
    "Romanian",
    "Russian",
    "Serbian",
    "Slovak",
    "Slovenian",
    "Spanish",
    "Swedish",
    "Tamil",
    "Thai",
    "Turkish",
    "Ukrainian",
    "Urdu",
    "Vietnamese",
)

# Other names, countries in place of a language, misspellings that the catalog
# has, and three-letter codes, as whole words.
# "Latin" is no language here: "Latin America" also stands alone, cut from
# texts about Spanish.
_ALIASES: dict[str, tuple[str, ...]] = {
    "Arabic": ("العربية",),
    "Bulgarian": ("български",),
    "Catalan": ("català", "catala", "valencian"),
    "Chinese": (
        "chn",
        "chi",
        "chinesse",
        "chineese",
        "chines",
        "chinise",
        "chinês",
        "taiwanese",
        "mandarin",
        "cantonese",
        "schinese",
        "tchinese",
        "zh-hans",
        "zh-hant",
        "zh-cn",
        "zh-tw",
    ),
    "Czech": ("čeština", "cestina", "česky", "cesky"),
    "Danish": ("dansk",),
    "Dutch": ("nederlands", "flemish"),
    "English": (
        "eng",
        "engrish",
        "englisch",
        "englsh",
        "engish",
        "engilsh",
        "engllish",
        "englis",
        "ebglish",
        "nglish",
        "englishmtl",
        "en-us",
        "en-gb",
        "inglés",
        "inglês",
        "ingles",
    ),
    "Filipino": ("tagalog", "pilipino"),
    "Finnish": ("suomi",),
    "French": ("français", "francais", "freanch", "fra", "fre"),
    "German": ("deutsch", "deutsche", "deutsh", "garman", "germany", "ger", "deu"),
    "Greek": ("ελληνικά",),
    "Hebrew": ("עברית",),
    "Hungarian": ("magyar", "hun"),
    "Indonesian": ("bahasa indonesia", "indonesia"),
    "Italian": ("italiano", "italien", "ita"),
    "Japanese": (
        "jpn",
        "jap",
        "japan",
        "japanse",
        "japenese",
        "japanase",
        "japaese",
        "japonês",
        "nihongo",
    ),
    "Korean": ("kor", "korea", "koren"),
    "Malay": ("bahasa melayu", "bahasa malaysia"),
    "Norwegian": ("norsk",),
    "Persian": ("farsi",),
    "Polish": ("polski", "pol"),
    "Portuguese": (
        "português",
        "portugues",
        "portugese",
        "portuguesse",
        "portuga",
        "portugal",
        "brazilian",
        "pt-br",
        "pt-pt",
        "ptbr",
    ),
    "Romanian": ("română", "romana"),
    "Russian": ("русский", "rus", "russia", "russain", "ruissian", "rusian", "russion"),
    "Slovak": ("slovakian",),
    "Slovenian": ("slovene",),
    "Spanish": (
        "español",
        "espanol",
        "spainish",
        "spain",
        "castilian",
        "castellano",
    ),
    "Swedish": ("svenska",),
    "Turkish": ("türkçe", "turkce"),
    "Ukrainian": ("українська", "ukranian"),
    "Vietnamese": ("tiếng việt", "vietnamise", "vietnamnese"),
}

# Names in writing without spaces between words: they count anywhere.
_CJK: dict[str, str] = {
    "日本語": "Japanese",
    "英語": "English",
    "英语": "English",
    "中文": "Chinese",
    "中国語": "Chinese",
    "汉语": "Chinese",
    "漢語": "Chinese",
    "韓国語": "Korean",
    "한국어": "Korean",
}

# These are also ordinary words or short forms ("it", "esp."), so they count
# only as the whole name. "No" is not here: it can mean "none".
_SHORT: dict[str, str] = {
    "cn": "Chinese",
    "de": "German",
    "en": "English",
    "es": "Spanish",
    "esp": "Spanish",
    "fr": "French",
    "it": "Italian",
    "ja": "Japanese",
    "jp": "Japanese",
    "ko": "Korean",
    "kr": "Korean",
    "pl": "Polish",
    "por": "Portuguese",
    "pt": "Portuguese",
    "ru": "Russian",
    "spa": "Spanish",
    "tr": "Turkish",
    "zh": "Chinese",
}

# VNDB's codes. Codes of languages outside the list (Latin, Cherokee,
# Inuktitut) give no name.
_CODES: dict[str, str] = {
    "ar": "Arabic",
    "be": "Belarusian",
    "bg": "Bulgarian",
    "bs": "Bosnian",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de": "German",
    "el": "Greek",
    "en": "English",
    "eo": "Esperanto",
    "es": "Spanish",
    "et": "Estonian",
    "eu": "Basque",
    "fa": "Persian",
    "fi": "Finnish",
    "fr": "French",
    "ga": "Irish",
    "gl": "Galician",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "kk": "Kazakh",
    "ko": "Korean",
    "lt": "Lithuanian",
    "lv": "Latvian",
    "mk": "Macedonian",
    "ms": "Malay",
    "nl": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt": "Portuguese",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "sr": "Serbian",
    "sv": "Swedish",
    "ta": "Tamil",
    "th": "Thai",
    "tl": "Filipino",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "ur": "Urdu",
    "vi": "Vietnamese",
    "zh": "Chinese",
}

_NAMES: dict[str, str] = {
    **{name.casefold(): name for name in LANGUAGES},
    **{alias: name for name, aliases in _ALIASES.items() for alias in aliases},
}
_NAME_RE = re.compile(
    # The longest first, and no letter or digit on either side.
    r"(?<![^\W_])(?:"
    + "|".join(re.escape(text) for text in sorted(_NAMES, key=len, reverse=True))
    + r")(?![^\W_])|"
    + "|".join(map(re.escape, _CJK))
)
# Longer text is no list of languages, and reading it would cost time.
_TEXT_MAX = 1000
_BRACKETS_RE = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】")
_PARTS_RE = re.compile(r"[,;/&+|\n、]|\band\b")

# Words for speech. One next to a name makes it a language of the voices.
_VOICE = r"(?:voice[sd]?|voice-?overs?|voicing|audio|dub(?:s|bed|bing)?)"
_VOICE_AFTER_RE = re.compile(rf"[^\w.]*(?:full(?:y)?\W+)?{_VOICE}(?![^\W_])(?!\s*:)")
_VOICE_BEFORE_RE = re.compile(rf"(?<![^\W_]){_VOICE}\W*(?:in\W+)?$")
_TEXT_AFTER_RE = re.compile(r"\W*(?:sub(?:s|titles?|titled)?|texts?)(?![^\W_])")
# "Japanese (voice only)" and "Japanese (audio)", not "English (voiced)", which
# also has English text.
_VOICE_NOTE_RE = re.compile(
    rf"\W*(?:{_VOICE}\W+only|only\W+{_VOICE}|voices?|audio|dub)\W*"
)


def _names_in(part: str) -> list[str]:
    """The names in one part of a text (casefolded), without those of voices."""
    if short := _SHORT.get(part.strip(" \t:-")):
        return [short]
    found: list[str] = []
    # Where the word after the last name starts: "Japanese audio English
    # subtitles" has the voice word of Japanese, not of English.
    taken = 0
    for match in _NAME_RE.finditer(part):
        voice = _VOICE_AFTER_RE.match(part, match.end())
        spoken = voice is not None or (
            _VOICE_BEFORE_RE.search(part[taken : match.start()]) is not None
            and _TEXT_AFTER_RE.match(part, match.end()) is None
        )
        taken = voice.end() if voice else match.end()
        if not spoken:
            text = match.group()
            found.append(_NAMES.get(text) or _CJK[text])
    return found


def _names(text: str) -> list[str]:
    return [name for part in _PARTS_RE.split(text) for name in _names_in(part)]


def _mark_voice_note(match: re.Match[str]) -> str:
    """ "Japanese (voice only)" as "Japanese voice"; other notes stay."""
    note = match.group()
    return " voice," if _VOICE_NOTE_RE.fullmatch(note[1:-1]) else note


@lru_cache(maxsize=4096)
def _read(text: str) -> tuple[str, ...]:
    text = _BRACKETS_RE.sub(_mark_voice_note, text)
    plain = text
    # Brackets inside brackets go first.
    while (shorter := _BRACKETS_RE.sub(",", plain)) != plain:
        plain = shorter
    names = _names(plain) or _names(re.sub(r"[()\[\]【】]", ",", text))
    return tuple(dict.fromkeys(names))


def names_of(text: object) -> list[str]:
    """The languages a text names for the game's text, each once.

    Notes in brackets are read only when the rest names no language
    ("29 Languages (English, Japanese)"). A language of the voices does not
    count; "English subtitles" does.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    # NFKC: one form for accents and for full-width letters and brackets.
    return list(_read(unicodedata.normalize("NFKC", text[:_TEXT_MAX]).casefold()))


def names_of_all(texts: Iterable[object]) -> list[str]:
    """The languages of several texts, each once."""
    return list(dict.fromkeys(name for text in texts for name in names_of(text)))


def names_of_post(names: Iterable[object], text: object) -> list[str]:
    """The languages of a forum post.

    `names` is the list that the builder cut from `text`, the line in the
    post. It has no notes, so the line says which names are only voices. The
    line is read by itself when the list has no known name.
    """
    listed = names_of_all(names)
    if not isinstance(text, str) or not text.strip():
        return listed
    stated = names_of(text)
    return [name for name in listed if name in stated] if listed else stated


def from_code(code: object) -> str:
    """The name of a VNDB language code, or "". `zh-Hans` counts as Chinese."""
    if not isinstance(code, str):
        return ""
    return _CODES.get(code.strip().casefold().partition("-")[0], "")


def from_codes(codes: Iterable[object]) -> list[str]:
    return list(dict.fromkeys(name for code in codes if (name := from_code(code))))
