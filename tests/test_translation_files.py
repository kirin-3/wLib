# SPDX-License-Identifier: GPL-3.0-or-later
"""The language files: reading, the check and the plural forms
(core/translation_files.py)."""

import json
from pathlib import Path

import pytest

from core import translation_files as files

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads(
    (ROOT / "tests/fixtures/plural_cases.json").read_text(encoding="utf-8")
)
# Chinese has its cases under the code of its file.
CASE_CODES = {"zh": "zh-CN"}
ENGLISH = {
    "language.code": "en",
    "language.name": "English",
    "a.open": "Open",
    "a.range": "{{start}} to {{end}}",
    "a.lead": "<time>{{time}}</time> of play",
    "a.both": "<time>{{time}}</time> and <before>more</before>",
    "a.games_one": "{{count}} game in {{period}}",
    "a.games_other": "{{count}} games in {{period}}",
}
SOURCE = files.Source(ENGLISH)


def check(text, code=None):
    data = text if isinstance(text, bytes) else text.encode()
    return files.check(files.parse(data), SOURCE, code)


def found(result):
    return [
        (problem.line, problem.name, problem.message) for problem in result.problems
    ]


def language(**texts):
    """A Turkish file with these texts; `a_open` stands for a.open."""
    head = {"language.code": "tr", "language.name": "Türkçe"}
    body = {name.replace("a_", "a.", 1): text for name, text in texts.items()}
    return files.write_text({**head, **body})


# --- a file that is no JSON ---------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line", "words"),
    [
        ('{\n  "a": "x"\n  "b": "y"\n}', 2, "no comma at the end of this line"),
        ('{\n  "a": "x",\n  "b": "y",\n}\n', 3, "must not have a comma"),
        ('{\n  "a": "x",\n  "b": "y"\n', 3, "last } is missing"),
        ('{\n  "a": "x",\n', 2, "last } is missing"),
        ('{\n  "a": "say "hi" to",\n  "b": "y"\n}', 2, "has no backslash"),
        ('{\n  "a": "x,\n  "b": "y"\n}', 2, "at the end of the text is missing"),
        ('{\n  "a": "x \\q"\n}', 2, "backslash"),
        ('{\n  "a" "x"\n}', 2, "colon"),
        ('{\n  "a": x\n}', 2, "a text in quotation marks"),
        ('{\n  a: "x"\n}', 2, "must start with the name"),
        ('{\n  "a": "x"\n}\n}', 4, "after the last }"),
        ("", 1, "empty"),
        ("[1, 2]", 1, "must start with {"),
        ("[" * 100_000, 0, "no language file"),
        ('{"a": ' + "9" * 5000 + "}", 0, "no language file"),
    ],
)
def test_a_file_that_is_no_json_names_the_line(text, line, words):
    result = check(text)
    assert result.broken and result.texts == {}
    [(at, name, message)] = found(result)
    assert (at, name) == (line, "") and words in message


def test_a_file_that_is_too_large_or_no_utf_8():
    assert "larger than 4 MB" in found(check(b" " * (files.MAX_FILE_BYTES + 1)))[0][2]
    [(line, _name, message)] = found(check('{\n  "a": "ü"\n}'.encode("latin-1")))
    assert line == 2 and "UTF-8" in message


def test_windows_line_ends_and_a_byte_order_mark_are_fine():
    text = language(a_open="Aç", a_range="{{x}}").replace("\n", "\r\n")
    result = check(b"\xef\xbb\xbf" + text.encode())
    assert result.texts["a.open"] == "Aç"
    assert [line for line, _name, _message in found(result)] == [5]
    assert files.parse(text.replace("\r\n", "\r").encode()).lines["a.range"] == 5


# --- the texts ----------------------------------------------------------------


def test_values_and_emphasis_can_change_their_place():
    result = check(
        language(
            a_range="{{end}} - {{start}}",
            a_lead="Oyun: <time>{{time}}</time>",
            a_both="<before>x</before> <time>{{time}}</time>",
            a_games_one="{{period}}: bir oyun",
            a_games_other="{{period}}: {{count}} oyun",
        )
    )
    assert not result.problems
    # a.open is not there: that is no mistake.
    assert (result.needed, result.translated) == (6, 5)


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        (
            "a_range",
            "{{start}} {{ende}}",
            "This text has {{ende}}, but English has {{end}}.",
        ),
        ("a_range", "{{start}}", "The value {{end}} is missing."),
        (
            "a_range",
            "{{start}} {{end}} {{x}}",
            "English has no value {{x}} in this text.",
        ),
        ("a_open", "{{ time }}", "English has no value"),
        ("a_games_one", "{{count} {{period}}", "with two braces on each side"),
        ("a_open", "Aç }}", "with two braces on each side"),
        ("a_games_other", "{{count}} oyun", "The value {{period}} is missing."),
        ("a_lead", "{{time}}", "The emphasis <time> is missing."),
        (
            "a_lead",
            "<b>{{time}}</b>",
            "This text has <b>, but English has <time>.",
        ),
        ("a_lead", "<time>{{time}}", "</time> is missing."),
        ("a_lead", "{{time}}</time>", "</time> has no <time> before it."),
        (
            "a_lead",
            "<time>{{time}}</time><time>x</time>",
            "<time> is there twice.",
        ),
        (
            "a_both",
            "<time>{{time}} <before>x</before></time>",
            "<before> is inside <time>. Close <time> first.",
        ),
        ("a_opne", "Aç", 'Did you mean "a.open"?'),
        ("a_games", "x", "needs an ending"),
        ("a_games_few", "x", "Its forms are _one and _other."),
        ("a_open_one", "x", "This text has no plural forms."),
        ("a_open", 5, "This is not a text in quotation marks."),
        ("a_open", {"x": "y"}, "This is not a text in quotation marks."),
        ("a_open", "\ud800", "half of a character"),
    ],
)
def test_a_mistake_names_its_line_and_costs_only_its_text(name, text, message):
    head = {"language.code": "tr", "language.name": "Türkçe", "a.open": "Aç"}
    own = name.replace("a_", "a.", 1)
    result = check(json.dumps({**head, own: text}, indent=2))
    [(line, at, words)] = found(result)
    assert (line, at) == (4 if own == "a.open" else 5, own)
    assert message in words
    assert not result.broken and own not in result.texts
    assert result.language == "Türkçe"


def test_a_text_twice_and_two_texts_in_a_line():
    text = '{"language.code": "tr",\n"language.name": "Türkçe",\n"a.open": "Aç",\n"a.open": "Kapat"}'
    result = check(text)
    assert found(result) == [(4, "a.open", "This text is there twice, also in line 3.")]
    assert result.texts["a.open"] == "Aç"
    result = check(text.replace(',\n"a.open": "Aç"', ', "a.open": "Aç"'))
    assert [line for line, _name, _message in found(result)] == [2, 3]


def test_an_empty_text_is_no_mistake():
    result = check(language(a_open="", a_games_one=""))
    assert not result.problems and "a.open" not in result.texts
    assert result.translated == 0


def test_the_language_of_a_file():
    assert not check(language(), "tr").problems
    [(line, _name, message)] = found(check(language(), "de"))
    assert line == 2 and 'named de.json, but its language is "tr"' in message
    for text, words in (
        ('{"a.open": "x"}', "does not say its language"),
        ('{"language.code": "TR"}', "is no language code"),
        ('{"language.code": "../x"}', "is no language code"),
        ('{"language.code": "xx"}', "does not know the plural forms"),
        ('{"language.code": "ar"}', "from right to left"),
    ):
        result = check(text)
        assert result.broken and words in result.problems[-1].message, text
    [(line, name, message)] = found(check('{"language.code": "tr"}'))
    assert (line, name) == (0, "language.name") and "own words" in message


def test_the_forms_that_a_language_needs():
    names = SOURCE.names
    assert names(files.RULES["zh"])[-1:] == ["a.games_other"]
    assert names(files.RULES["tr"])[-2:] == ["a.games_one", "a.games_other"]
    polish = check(
        files.write_text(
            {
                "language.code": "pl",
                "language.name": "Polski",
                "a.games_many": "{{count}} gier, {{period}}",
                "a.games_other": "x",
            }
        )
    )
    [(line, _name, message)] = found(polish)
    assert line == 5 and "_one, _few and _many" in message
    assert (polish.needed, polish.translated) == (7, 1)


# --- the plural forms, against Intl.PluralRules ---------------------------------


def test_every_rule_has_cases():
    assert {CASE_CODES.get(code, code) for code in files.RULES} <= set(CASES)


@pytest.mark.parametrize("code", sorted(files.RULES))
def test_the_plural_forms_are_those_of_the_page(code):
    rule = files.RULES[code]
    wanted = CASES[CASE_CODES.get(code, code)]["forms"]
    assert set(rule.forms) == set(wanted)
    for form, counts in wanted.items():
        for count in counts:
            assert files.plural_form(rule, count) == form, count
            assert files.plural_form(rule, -count) == form, -count


def test_a_regional_form_has_the_rule_of_its_language():
    assert files.language_rule("de-AT") is files.RULES["de"]
    assert files.language_rule("pt-PT") is files.RULES["pt-PT"]
    assert files.language_rule("xx") is None


# --- the English file -----------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"a.open": ""}, "must not be empty"),
        ({"a.open": 1}, "not a text"),
        ({"A.Open": "x"}, "A name is written like"),
        ({"a.new_one": "x"}, "English needs _one and _other"),
        ({"a.games": "x"}, "with and without plural forms"),
        ({"a.new": "<b>x"}, "</b> is missing"),
        ({"language.code": "de"}, 'must be "en"'),
    ],
)
def test_mistakes_in_the_english_file(change, words):
    raw = files.parse(files.write_text({**ENGLISH, **change}).encode())
    assert words in files.check_source(raw)[0].message
    assert not files.check_source(files.parse(files.write_text(ENGLISH).encode()))


# --- the real files ---------------------------------------------------------------


def test_the_fixture_languages_have_no_mistake():
    raw = files.parse(files.read_bytes(files.file_path(str(ROOT / "locales"), "en")))
    source = files.Source(files.strings(raw))
    for code in ("de", "pl"):
        path = files.file_path(str(ROOT / "tests/fixtures/locales"), code)
        result = files.check(files.parse(files.read_bytes(path)), source, code)
        assert found(result) == []
