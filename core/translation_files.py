# SPDX-License-Identifier: GPL-3.0-or-later
"""The language files in `locales/`: their format, checks and plural forms.

One file holds one language as a flat JSON object, one text per line. The app
(core/i18n.py), the tool (scripts/locales.py) and "Try a translation file"
read them with this module, so all three have the same rules. Only the
standard library: the check runs in CI without an install.

docs/localization.md describes the format, locales/README.md is the guide for
translators.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import cast, final

SOURCE_CODE = "en"
CODE_KEY = "language.code"
NAME_KEY = "language.name"
# About ten times the size of a full file.
MAX_FILE_BYTES = 4 * 1024 * 1024

FORMS = ("zero", "one", "two", "few", "many", "other")
_FORM_ENDING = re.compile(r"_(zero|one|two|few|many|other)$")
_CODE = re.compile(r"[a-z]{2,3}(-[A-Z][a-z]{3})?(-[A-Z]{2})?")
_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9][a-z0-9_]*)+")
# What the readers fill in, and everything that looks like a try at it.
VALUE = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}")
_ANY_VALUE = re.compile(r"\{\{([^{}]*)\}\}")
TAG = re.compile(r"<(/?)([a-z][a-z0-9_]*)>")


# --- the languages ----------------------------------------------------------


# A plural form and the whole numbers that it is for.
type Form = tuple[str, Callable[[int], bool]]


@dataclass(frozen=True)
class LanguageRule:
    """What wLib must know about a language besides its texts."""

    # The plural forms for whole numbers, in the order of the files. The last
    # one is the form of each number that `select` finds no other form for.
    forms: tuple[str, ...]
    select: tuple[Form, ...]
    decimal: str
    group: str
    # Some languages write 1234, but 12.345.
    group_from: int = 4


NBSP = "\N{NO-BREAK SPACE}"
NARROW = "\N{NARROW NO-BREAK SPACE}"


def _is(value: int) -> Callable[[int], bool]:
    return lambda n: n == value


def _ends(last: Iterable[int], but: Iterable[int] = ()) -> Callable[[int], bool]:
    """The last digit is one of `last`, and the last two are none of `but`."""
    digits, exceptions = frozenset(last), frozenset(but)
    return lambda n: n % 10 in digits and n % 100 not in exceptions


def _millions(n: int) -> bool:
    return n != 0 and n % 1_000_000 == 0


def _rule(marks: str, *select: Form, rest: str = "other") -> LanguageRule:
    """`marks`: the decimal mark, the thousands mark, and "5" for a language
    that starts to group at five digits."""
    forms = {name for name, _ in select} | {rest}
    return LanguageRule(
        tuple(form for form in FORMS if form in forms),
        select,
        marks[0],
        marks[1],
        5 if marks[2:] == "5" else 4,
    )


_ONE: Form = ("one", _is(1))
_ZERO_ONE: Form = ("one", lambda n: n in (0, 1))
_MANY_MILLIONS: Form = ("many", _millions)
_CZECH_FEW: Form = ("few", lambda n: 2 <= n <= 4)
_SLAVIC_ONE: Form = ("one", _ends([1], [11]))
_SLAVIC_FEW: Form = ("few", _ends([2, 3, 4], [12, 13, 14]))
_TEENS = tuple(range(11, 20))

# The CLDR rules for whole numbers (`Intl.PluralRules` in the page has the same
# ones, see tests/fixtures/plural_cases.json) and the number marks. A new entry
# needs new cases there: `node tests/fixtures/plural_cases.mjs`.
RULES: Mapping[str, LanguageRule] = {
    "be": _rule("," + NBSP + "5", _SLAVIC_ONE, _SLAVIC_FEW, rest="many"),
    "bg": _rule("," + NBSP + "5", _ONE),
    "ca": _rule(",.", _ONE, _MANY_MILLIONS),
    "cs": _rule("," + NBSP, _ONE, _CZECH_FEW),
    "da": _rule(",.", _ONE),
    "de": _rule(",.", _ONE),
    "el": _rule(",.", _ONE),
    "en": _rule(".,", _ONE),
    "es": _rule(",.5", _ONE, _MANY_MILLIONS),
    "et": _rule("," + NBSP + "5", _ONE),
    "fi": _rule("," + NBSP, _ONE),
    "fr": _rule("," + NARROW, _ZERO_ONE, _MANY_MILLIONS),
    "hr": _rule(",.", _SLAVIC_ONE, _SLAVIC_FEW),
    "hu": _rule("," + NBSP + "5", _ONE),
    "id": _rule(",."),
    "it": _rule(",.5", _ONE, _MANY_MILLIONS),
    "ja": _rule(".,"),
    "ko": _rule(".,"),
    "lt": _rule(
        "," + NBSP,
        ("one", _ends([1], _TEENS)),
        ("few", _ends(range(2, 10), _TEENS)),
    ),
    "lv": _rule(
        "," + NBSP + "5",
        ("one", _ends([1], [11])),
        ("zero", lambda n: n % 10 == 0 or 11 <= n % 100 <= 19),
    ),
    "ms": _rule(".,"),
    "nb": _rule("," + NBSP, _ONE),
    "nl": _rule(",.", _ONE),
    "pl": _rule("," + NBSP + "5", _ONE, _SLAVIC_FEW, rest="many"),
    "pt": _rule(",.", _ZERO_ONE, _MANY_MILLIONS),
    "pt-PT": _rule("," + NBSP + "5", _ONE, _MANY_MILLIONS),
    "ro": _rule(
        ",.", _ONE, ("few", lambda n: n == 0 or (n != 1 and 1 <= n % 100 <= 19))
    ),
    "ru": _rule("," + NBSP, _SLAVIC_ONE, _SLAVIC_FEW, rest="many"),
    "sk": _rule("," + NBSP, _ONE, _CZECH_FEW),
    "sl": _rule(
        ",.5",
        ("one", lambda n: n % 100 == 1),
        ("two", lambda n: n % 100 == 2),
        ("few", lambda n: n % 100 in (3, 4)),
    ),
    "sr": _rule(",.", _SLAVIC_ONE, _SLAVIC_FEW),
    "sv": _rule("," + NBSP, _ONE),
    "th": _rule(".,"),
    "tr": _rule(",.", _ONE),
    "uk": _rule("," + NBSP, _SLAVIC_ONE, _SLAVIC_FEW, rest="many"),
    "vi": _rule(",."),
    "zh": _rule(".,"),
}
RIGHT_TO_LEFT = frozenset({"ar", "ckb", "dv", "fa", "he", "ps", "sd", "ug", "ur", "yi"})


def base_language(code: str) -> str:
    return code.split("-", 1)[0].lower()


def valid_code(code: str) -> bool:
    return _CODE.fullmatch(code) is not None


def language_rule(code: str) -> LanguageRule | None:
    """`en-XA` and other regional forms have the rule of the language."""
    return RULES.get(code) or RULES.get(base_language(code))


def missing_rule(code: str) -> str:
    """Why wLib cannot have this language yet, in plain words."""
    if base_language(code) in RIGHT_TO_LEFT:
        return (
            f'"{code}" is written from right to left. wLib cannot show such a '
            + "language yet."
        )
    return (
        f'wLib does not know the plural forms of "{code}" yet. Add the language '
        + "to RULES in core/translation_files.py and to "
        + "tests/fixtures/plural_cases.mjs."
    )


def plural_form(rule: LanguageRule, count: int) -> str:
    number = abs(count)
    for form, fits in rule.select:
        if fits(number):
            return form
    chosen = {form for form, _ in rule.select}
    return next(form for form in rule.forms if form not in chosen)


def split_form(name: str) -> tuple[str, str]:
    """("stats.sessions", "one") for "stats.sessions_one"; "" for no form."""
    found = _FORM_ENDING.search(name)
    return (name[: found.start()], found.group(1)) if found else (name, "")


# --- reading ----------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    # 1 for the first line; 0 when it is about the whole file.
    line: int
    # The name of the text, or "".
    name: str
    message: str


@dataclass(frozen=True)
class RawFile:
    """A file as it is written, before the rules for its texts."""

    # Each text once, in the order of the file.
    texts: Mapping[str, object]
    lines: Mapping[str, int]
    problems: tuple[Problem, ...] = ()
    # The file is no language file at all: nothing of it can be used.
    broken: bool = False


@dataclass(frozen=True)
class CheckedFile:
    code: str
    language: str
    # Only what passed the check and is not empty.
    texts: Mapping[str, str]
    problems: tuple[Problem, ...]
    broken: bool = False
    # How many texts the language needs, and how many it has. A text with a
    # number counts once for each form.
    needed: int = 0
    translated: int = 0


def _broken(line: int, message: str) -> RawFile:
    return RawFile({}, {}, (Problem(line, "", message),), broken=True)


def _json_problem(text: str, error: json.JSONDecodeError) -> tuple[int, str]:
    """The line where a person has to look, and what to do there."""
    before = text[: error.pos].rstrip()
    line = text.count("\n", 0, error.pos) + 1
    line_before = before.count("\n") + 1
    following = text[error.pos : error.pos + 1]
    message = error.msg
    if message.startswith("Expecting ',' delimiter"):
        if not following:
            return line_before, "The file ends too early: the last } is missing."
        if line_before < line:
            return line_before, "There is no comma at the end of this line."
        return line, (
            "A comma is missing here, or a quotation mark inside the text has no "
            + "backslash before it."
        )
    if message.startswith(("Expecting property name", "Illegal trailing comma")):
        if following == "}" or message.startswith("Illegal"):
            return line_before, "The last text must not have a comma after it."
        if not following:
            return line_before, "The file ends too early: the last } is missing."
        return line, "A line must start with the name of a text in quotation marks."
    if message.startswith(("Invalid control character", "Unterminated string")):
        return line, "The quotation mark at the end of the text is missing."
    if message.startswith("Invalid \\"):
        return line, "A backslash inside a text must be written as \\\\."
    if message.startswith("Expecting ':' delimiter"):
        return line, "The colon between the name and the text is missing."
    if message.startswith("Expecting value"):
        if not text.strip():
            return 1, "The file is empty."
        return line, "Here must be a text in quotation marks."
    if message.startswith("Extra data"):
        return line, "There is something after the last }."
    return line, f"This is not valid JSON: {message}."


_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}\[\]:\n]', re.DOTALL)


def _name_lines(text: str) -> list[int]:
    """The line of each name of the object. `text` is valid JSON."""
    lines: list[int] = []
    line = 1
    depth = 0
    string_line = 0
    for match in _TOKEN.finditer(text):
        token = match.group()
        if token == "\n":
            line += 1
            continue
        if token[0] == '"':
            string_line = line
        elif token in "{[":
            depth += 1
        elif token in "}]":
            depth -= 1
        elif depth == 1:
            lines.append(string_line)
    return lines


@dataclass(frozen=True)
class _Object:
    """An object of the file, with the names that are there twice."""

    pairs: list[tuple[str, object]]


def parse(data: bytes) -> RawFile:
    """Read a file. Line ends of Windows and a byte order mark are fine."""
    if len(data) > MAX_FILE_BYTES:
        return _broken(0, "The file is larger than 4 MB. This is no language file.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        line = data.count(b"\n", 0, error.start) + 1
        return _broken(line, "The file is not saved as UTF-8.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        found = cast(object, json.loads(text, object_pairs_hook=_Object))
    except json.JSONDecodeError as error:
        return _broken(*_json_problem(text, error))
    except (ValueError, RecursionError):
        # A number with thousands of digits, or thousands of brackets.
        return _broken(0, "This is no language file.")
    if not isinstance(found, _Object):
        return _broken(1, "The file must start with { and end with }.")
    lines: dict[str, int] = {}
    texts: dict[str, object] = {}
    problems: list[Problem] = []
    line_before = 0
    for (name, value), line in zip(found.pairs, _name_lines(text), strict=True):
        if name in texts:
            problems.append(
                Problem(
                    line,
                    name,
                    f"This text is there twice, also in line {lines[name]}.",
                )
            )
            continue
        if line == line_before:
            problems.append(Problem(line, name, "Each text needs its own line."))
        line_before = line
        texts[name] = value
        lines[name] = line
    return RawFile(texts, lines, tuple(problems))


def read_bytes(path: str) -> bytes:
    """At most one byte more than a file may have. Raises OSError."""
    with open(path, "rb") as file:
        return file.read(MAX_FILE_BYTES + 1)


def write_text(texts: Mapping[str, str]) -> str:
    """A file with these texts, in this order."""
    return json.dumps(texts, ensure_ascii=False, indent=2) + "\n"


# --- the rules for the texts ------------------------------------------------


@dataclass
class SourceText:
    """One English text, or all forms of one with a number."""

    # The form, "" for a text without a number, and its text.
    forms: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def counted(self) -> bool:
        return "" not in self.forms

    def _of_all(self, read: Callable[[str], Iterable[str]]) -> tuple[set[str], ...]:
        return tuple(set(read(text)) for text in self.forms.values())

    def values(self) -> tuple[set[str], set[str]]:
        """The values that a translation must have, and those that it may."""
        found = self._of_all(VALUE.findall)
        must, may = set[str].intersection(*found), set[str].union(*found)
        return (must - {"count"}, may | {"count"}) if self.counted else (must, may)

    def tags(self) -> tuple[set[str], set[str]]:
        found = self._of_all(lambda text: [tag for _, tag in _tags(text)])
        return set[str].intersection(*found), set[str].union(*found)


@final
class Source:
    """The English texts, which every other file is compared with."""

    def __init__(self, texts: Mapping[str, str]) -> None:
        self.texts: Mapping[str, str] = texts
        self.groups: dict[str, SourceText] = {}
        for name, text in texts.items():
            base, form = split_form(name)
            self.groups.setdefault(base, SourceText()).forms[form] = text

    def names(self, rule: LanguageRule) -> list[str]:
        """The names that a file of a language with this rule has, in order."""
        names: list[str] = []
        for base, text in self.groups.items():
            if text.counted:
                names.extend(f"{base}_{form}" for form in rule.forms)
            else:
                names.append(base)
        return names


def _tags(text: str) -> list[tuple[bool, str]]:
    """The emphasis marks: whether it is a closing one, and the name."""
    return [(match.group(1) == "/", match.group(2)) for match in TAG.finditer(text)]


def _braces(names: Iterable[str]) -> str:
    return ", ".join(f"{{{{{name}}}}}" for name in sorted(names))


def _tag_names(names: Iterable[str]) -> str:
    return ", ".join(f"<{name}>" for name in sorted(names))


def _set_problem(
    what: str,
    found: set[str],
    must: set[str],
    may: set[str],
    show: Callable[[Iterable[str]], str],
) -> str:
    unknown, missing = found - may, must - found
    if unknown and missing:
        return f"This text has {show(unknown)}, but English has {show(missing)}."
    if unknown:
        return f"English has no {what} {show(unknown)} in this text."
    if missing:
        return f"The {what} {show(missing)} is missing."
    return ""


def _tag_order_problem(text: str) -> str:
    """Each emphasis is there once, is closed, and holds no other one."""
    opened = ""
    seen: set[str] = set()
    for closing, tag in _tags(text):
        if closing:
            if opened != tag:
                return f"</{tag}> has no <{tag}> before it."
            opened = ""
        elif opened:
            return f"<{tag}> is inside <{opened}>. Close <{opened}> first."
        elif tag in seen:
            return f"<{tag}> is there twice."
        else:
            opened = tag
            seen.add(tag)
    return f"</{opened}> is missing." if opened else ""


def text_problem(text: str, source: SourceText) -> str:
    """What is wrong with a translation, or ""."""
    try:
        _ = text.encode("utf-8")
    except UnicodeEncodeError:
        return "This text has half of a character (\\ud800 to \\udfff)."
    must, may = source.values()
    if wrong := _set_problem(
        "value", set(_ANY_VALUE.findall(text)), must, may, _braces
    ):
        return wrong
    # Also for {{count}}, which a translation may leave out.
    rest = _ANY_VALUE.sub("", text)
    if "{{" in rest or "}}" in rest:
        return "A value is written with two braces on each side, like {{name}}."
    if wrong := _tag_order_problem(text):
        return wrong
    must, may = source.tags()
    found = {tag for _, tag in _tags(text)}
    return _set_problem("emphasis", found, must, may, _tag_names)


def _form_list(forms: Sequence[str]) -> str:
    names = [f"_{form}" for form in forms]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _name_problem(name: str, source: Source, code: str, rule: LanguageRule) -> str:
    """Why English has no text with this name for this language, or ""."""
    base, form = split_form(name)
    group = source.groups.get(base)
    if group is not None:
        if group.counted and form in rule.forms:
            return ""
        if group.counted:
            wrong = f"has no form _{form}" if form else "needs an ending"
            return (
                f'This name {wrong} in "{code}". Its forms are '
                + f"{_form_list(rule.forms)}."
            )
        if not form:
            return ""
        return "This text has no plural forms."
    close = get_close_matches(name, source.names(rule), n=1)
    hint = f' Did you mean "{close[0]}"?' if close else ""
    return f"English has no text with this name.{hint}"


def check(raw: RawFile, source: Source, file_code: str | None = None) -> CheckedFile:
    """Compare a file with English. `file_code` is the code in the file name,
    None for a file with any name."""

    def refused(line: int, message: str) -> CheckedFile:
        problem = Problem(line, CODE_KEY if line else "", message)
        return CheckedFile("", "", {}, (*raw.problems, problem), broken=True)

    if raw.broken:
        return CheckedFile("", "", {}, raw.problems, broken=True)
    code = raw.texts.get(CODE_KEY)
    if not isinstance(code, str) or not code:
        return refused(
            raw.lines.get(CODE_KEY, 0),
            f'The file does not say its language: "{CODE_KEY}" is missing.',
        )
    line = raw.lines[CODE_KEY]
    if not valid_code(code):
        return refused(
            line, f'"{code}" is no language code. Write it like "tr" or "zh-CN".'
        )
    rule = language_rule(code)
    if rule is None:
        return refused(line, missing_rule(code))
    problems = list(raw.problems)
    if file_code is not None and code != file_code:
        problems.append(
            Problem(
                line,
                CODE_KEY,
                f'The file is named {file_code}.json, but its language is "{code}".',
            )
        )
    texts: dict[str, str] = {}
    for name, text in raw.texts.items():
        if name == CODE_KEY:
            continue
        message = _name_problem(name, source, code, rule)
        if not message and not isinstance(text, str):
            message = "This is not a text in quotation marks."
        if not message and text and name != NAME_KEY:
            message = text_problem(cast(str, text), source.groups[split_form(name)[0]])
        if message:
            problems.append(Problem(raw.lines[name], name, message))
        elif text:
            texts[name] = cast(str, text)
    if not texts.get(NAME_KEY, "").strip():
        problems.append(
            Problem(
                raw.lines.get(NAME_KEY, 0),
                NAME_KEY,
                "The name of the language in its own words is missing.",
            )
        )
    problems.sort(key=lambda problem: problem.line)
    needed = [name for name in source.names(rule) if not _about_language(name)]
    return CheckedFile(
        code,
        texts.get(NAME_KEY, "").strip() or code,
        texts,
        tuple(problems),
        needed=len(needed),
        translated=sum(name in texts for name in needed),
    )


def _about_language(name: str) -> bool:
    return name in (CODE_KEY, NAME_KEY)


def check_source(raw: RawFile) -> list[Problem]:
    """The rules of the English file, which developers write."""
    problems = list(raw.problems)
    if raw.broken:
        return problems
    if raw.texts.get(CODE_KEY) != SOURCE_CODE:
        problems.append(
            Problem(
                raw.lines.get(CODE_KEY, 0),
                CODE_KEY,
                f'"{CODE_KEY}" must be "{SOURCE_CODE}".',
            )
        )
    source = Source(
        {name: text for name, text in raw.texts.items() if isinstance(text, str)}
    )
    english = set(RULES[SOURCE_CODE].forms)
    for name, text in raw.texts.items():
        base, form = split_form(name)
        message = ""
        if not isinstance(text, str):
            message = "This is not a text in quotation marks."
        elif not text:
            message = "An English text must not be empty."
        elif not _NAME.fullmatch(name):
            message = "A name is written like stats.off.confirm_button."
        else:
            forms = set(source.groups[base].forms)
            if "" in forms and len(forms) > 1:
                message = f"There is a {base} with and without plural forms."
            elif form and forms != english:
                message = (
                    "The endings _zero, _one, _two, _few, _many and _other are "
                    + "only for plural forms. English needs _one and _other."
                )
            else:
                message = text_problem(text, source.groups[base])
        if message:
            problems.append(Problem(raw.lines[name], name, message))
    return sorted(problems, key=lambda problem: problem.line)


# --- the folder -------------------------------------------------------------


def strings(raw: RawFile) -> dict[str, str]:
    return {name: text for name, text in raw.texts.items() if isinstance(text, str)}


def language_codes(folder: str) -> list[str]:
    """The languages that have a file, without English."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    codes = (name[: -len(".json")] for name in names if name.endswith(".json"))
    return sorted(code for code in codes if code != SOURCE_CODE and valid_code(code))


def file_path(folder: str, code: str) -> str:
    return os.path.join(folder, f"{code}.json")


def filled(raw: RawFile, source: Source, code: str) -> dict[str, str]:
    """The file as `scripts/locales.py fill` writes it. What cannot be used
    stays, so the check can still name it."""
    rule = language_rule(code)
    assert rule is not None
    own = strings(raw)
    return {name: own.get(name, "") for name in source.names(rule)}
