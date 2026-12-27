# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import re

import pytest

from core import discover_languages
from core.discover_languages import (
    LANGUAGES,
    from_code,
    from_codes,
    names_of,
    names_of_post,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", LANGUAGES)
def test_every_name_reads_as_itself(name: str) -> None:
    assert names_of(name) == [name]
    assert names_of(name.upper()) == [name]


def test_the_list_is_sorted_and_every_table_uses_it() -> None:
    assert list(LANGUAGES) == sorted(set(LANGUAGES))
    for table in ("_NAMES", "_CJK", "_SHORT", "_CODES"):
        assert set(getattr(discover_languages, table).values()) <= set(LANGUAGES)
    # Aliases are compared with casefolded text.
    aliases = getattr(discover_languages, "_NAMES")
    assert [alias for alias in aliases if alias != alias.casefold()] == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Other spellings.
        ("Eng", ["English"]),
        ("Engrish", ["English"]),
        ("Deutsch", ["German"]),
        ("Portugese", ["Portuguese"]),
        ("Castilian", ["Spanish"]),
        ("Mandarin", ["Chinese"]),
        ("Русский", ["Russian"]),
        ("ESPAÑOL", ["Spanish"]),
        ("Espan\u0303ol", ["Spanish"]),
        # Written like this in real threads.
        ("Koren", ["Korean"]),
        ("English, Korea, Japan", ["English", "Korean", "Japanese"]),
        ("Germany", ["German"]),
        ("Spanish - Spain", ["Spanish"]),
        ("Taiwanese", ["Chinese"]),
        ("EnglishMTL (Poetry)", ["English"]),
        ("EN-US", ["English"]),
        ("Japaese (Official)", ["Japanese"]),
        ("Inglês - Japonês - Chinês simplificado", ["English", "Japanese", "Chinese"]),
        ("日本語版", ["Japanese"]),
        ("Ｅｎｇｌｉｓｈ", ["English"]),
        # Regional variants.
        ("Simplified Chinese", ["Chinese"]),
        ("Chinese (Traditional)", ["Chinese"]),
        ("zh-Hans", ["Chinese"]),
        ("Brazilian Portuguese", ["Portuguese"]),
        ("PT-BR", ["Portuguese"]),
        ("Portuguese - Brazil", ["Portuguese"]),
        ("Spanish - Latin America", ["Spanish"]),
        # Several names.
        ("English - Japanese", ["English", "Japanese"]),
        ("English, Japanese (Official)", ["English", "Japanese"]),
        ("English/Русский & Deutsch and Eng", ["English", "Russian", "German"]),
        ("Japanese; English (MTL)", ["Japanese", "English"]),
        # Notes.
        ("English (MTL)", ["English"]),
        ("English [AI, from Japanese]", ["English"]),
        ("English (by a (Russian) fan)", ["English"]),
        ("English MTL", ["English"]),
        ("English (MTL", ["English"]),
        ("29 Languages (English, Japanese)", ["English", "Japanese"]),
        ("Multi [English | German]", ["English", "German"]),
        # No known language.
        ("", []),
        ("   ", []),
        ("No", []),
        ("None", []),
        ("Other", []),
        ("Textless", []),
        ("Latin America", []),
        ("Latin", []),
        ("Polished", []),
        ("Engine", []),
        ("English2", []),
    ],
)
def test_names_of(text: str, expected: list[str]) -> None:
    assert names_of(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Japanese voice", []),
        ("Japanese (voice only)", []),
        ("Japanese audio only", []),
        ("Textless (Japanese voices)", []),
        ("Fully voiced in Japanese", []),
        ("English, Japanese (Voice)", ["English"]),
        ("English, Japanese (audio only)", ["English"]),
        ("English (Japanese voice)", ["English"]),
        ("English text, Japanese Voiced", ["English"]),
        ("English - Audio: Japanese", ["English"]),
        ("English. Voice: Japanese", ["English"]),
        ("Japanese dub, English sub", ["English"]),
        ("Japanese audio English subtitles", ["English"]),
        ("English Subtitles", ["English"]),
        ("English (voiced)", ["English"]),
        ("English (partial voice)", ["English"]),
    ],
)
def test_a_language_of_the_voices_does_not_count(
    text: str, expected: list[str]
) -> None:
    assert names_of(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("En", ["English"]),
        ("JP", ["Japanese"]),
        ("ru", ["Russian"]),
        ("EN/JP", ["English", "Japanese"]),
        ("ENG, ESP", ["English", "Spanish"]),
        ("play it in en", []),
        ("English, esp. the menus", ["English"]),
        ("it", ["Italian"]),
        ("get it", []),
        ("no", []),
    ],
)
def test_short_aliases_count_only_alone(text: str, expected: list[str]) -> None:
    assert names_of(text) == expected


@pytest.mark.parametrize("value", [None, 3, True, ["English"], {"a": "English"}, b"En"])
def test_wrong_types_name_nothing(value: object) -> None:
    assert names_of(value) == []
    assert from_code(value) == ""


def test_long_text_is_cut() -> None:
    assert names_of("x " * 100_000 + "English") == []
    assert names_of("(" * 100_000) == []


def test_codes() -> None:
    assert from_codes(["ja", "zh", "zh-Hans", "zh-Hant", "pt-br", "pt-pt"]) == [
        "Japanese",
        "Chinese",
        "Portuguese",
    ]
    assert from_code(" EN ") == "English"
    assert from_code("no") == "Norwegian"
    assert from_code("la") == "" and from_code("xx") == "" and from_code("") == ""


def test_names_of_a_post() -> None:
    # The list comes first, and the line gives what its notes say.
    assert names_of_post(["English", "Deutsch"], "English, Deutsch") == [
        "English",
        "German",
    ]
    assert names_of_post(["English", "Japanese"], "English, Japanese (Voice)") == [
        "English"
    ]
    assert names_of_post(["Japanese"], "Japanese (voice only)") == []
    # A list without a known name: the line.
    assert names_of_post([], "29 Languages (English, German)") == ["English", "German"]
    assert names_of_post(["Textless"], "Textless") == []
    # A row without the line.
    assert names_of_post(["English"], None) == ["English"]
    assert names_of_post([], None) == []


def test_the_page_has_the_same_list() -> None:
    source = (ROOT / "ui/src/utils/discoverView.ts").read_text(encoding="utf-8")
    found = re.search(r"DISCOVER_LANGUAGES[^=]*= \[(.*?)\];", source, re.S)
    assert found
    assert tuple(re.findall(r'"([^"]+)"', found.group(1))) == LANGUAGES
