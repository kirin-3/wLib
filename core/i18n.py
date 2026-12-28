# SPDX-License-Identifier: GPL-3.0-or-later
"""The language of wLib, and the texts that Python shows in it.

`t()` and `t_count()` read `locales/` (core/translation_files.py). The page has
the same two functions in ui/src/i18n/. Python decides the language in use for
both, because the tray and the notifications have text without a page.

A text without a translation shows in English. No call throws in a release: a
name that English does not have gives the name and one log entry.

Log files, diagnostics and bug reports stay in English: never use `t()` there.
"""

from __future__ import annotations

import os
import re
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from core import host_platform, translation_files
from core.translation_files import (
    NAME_KEY,
    SOURCE_CODE,
    VALUE,
    CheckedFile,
    LanguageRule,
    Problem,
    Source,
    base_language,
    language_rule,
    plural_form,
)

# Device-local (not in GENERAL_SETTINGS_KEYS or PATH_SETTINGS_KEYS): never
# exported or synced. "" is "Same as computer", else a code of `languages()`.
LANGUAGE_SETTING = "language"
# Device-local too: the path of the file of "Try a translation file", or "".
TRANSLATION_FILE_SETTING = "translation_file"

# Languages stay hidden until the UI and the text of Python are translated
# (change localization-base, design D5). `localization-languages` changes it.
LANGUAGES_SHOWN = False
SHOW_VARIABLE = "WLIB_LANGUAGES"
# The page lists this many mistakes of a tried file.
MAX_LISTED_PROBLEMS = 50

# Tests set this: an unknown name or value is an error there.
strict = False


def languages_shown() -> bool:
    return LANGUAGES_SHOWN or os.environ.get(SHOW_VARIABLE) == "1"


def locales_dir() -> str:
    """`locales/` lies in the root of the app, beside `extension/`."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if getattr(sys, "frozen", False):
        root = str(getattr(sys, "_MEIPASS", root))
    return os.path.join(root, "locales")


@dataclass(frozen=True)
class Language:
    code: str
    # Its own name for itself.
    name: str


@dataclass(frozen=True)
class TriedFile:
    """The file of "Try a translation file"."""

    path: str
    # What is in use. It stays when a later reading fails.
    checked: CheckedFile | None = None
    # Why the last reading gave nothing to use, with its line (0: none).
    error: str = ""
    error_line: int = 0


@dataclass(frozen=True)
class _InUse:
    """What `t()` reads. Never changed, only replaced, so any thread can use it."""

    code: str = SOURCE_CODE
    rule: LanguageRule = translation_files.RULES[SOURCE_CODE]
    texts: Mapping[str, str] = field(default_factory=dict[str, str])
    # The texts come from a tried file, so the page must ask for them.
    from_file: bool = False
    # Another number: other texts.
    revision: int = 0


_lock = threading.RLock()
_in_use = _InUse()
_setting = ""
_tried: TriedFile | None = None
_source: Source | None = None
_files: dict[str, CheckedFile] = {}
_named: set[str] = set()


def reset_for_tests() -> None:
    global _in_use, _setting, _tried, _source
    with _lock:
        _in_use, _setting, _tried, _source = _InUse(), "", None, None
        _files.clear()
        _named.clear()


# --- the files --------------------------------------------------------------


def _english() -> Source:
    global _source
    source = _source
    if source is not None:
        return source
    path = translation_files.file_path(locales_dir(), SOURCE_CODE)
    try:
        raw = translation_files.parse(translation_files.read_bytes(path))
        problem = raw.problems[0].message if raw.broken else ""
        texts = translation_files.strings(raw)
    except OSError as exc:
        texts, problem = {}, str(exc)
    if problem:
        print(f"[wLib] Could not read the English texts: {problem}")
    source = Source(texts)
    with _lock:
        _source = source
    return source


def _shipped(code: str) -> CheckedFile:
    """wLib's own file of a language. It cannot change while wLib runs."""
    with _lock:
        known = _files.get(code)
        if known is not None:
            return known
        try:
            data = translation_files.read_bytes(
                translation_files.file_path(locales_dir(), code)
            )
            checked = translation_files.check(
                translation_files.parse(data), _english(), code
            )
        except OSError as exc:
            checked = CheckedFile(
                "", "", {}, (Problem(0, "", exc.strerror or str(exc)),), broken=True
            )
        if checked.problems:
            first = checked.problems[0]
            print(
                f"[wLib] Mistakes in {code}.json: {len(checked.problems)}. The "
                + f"first is in line {first.line}: {first.message}"
            )
        _files[code] = checked
        return checked


def languages() -> list[Language]:
    """Every language that wLib has, English first."""
    english = _english().texts.get(NAME_KEY, "English")
    found = [Language(SOURCE_CODE, english)]
    for code in translation_files.language_codes(locales_dir()):
        checked = _shipped(code)
        if not checked.broken:
            found.append(Language(code, checked.language))
    return found


def language_codes() -> list[str]:
    return [SOURCE_CODE, *translation_files.language_codes(locales_dir())]


# --- the language in use ----------------------------------------------------


def _script(code: str) -> str:
    """Chinese has two scripts, and who reads one may not read the other."""
    parts = code.lower().split("-")
    if parts[0] != "zh":
        return ""
    if "hans" in parts:
        return "hans"
    traditional = {"hant", "tw", "hk", "mo"}
    return "hant" if traditional.intersection(parts) else "hans"


def match_language(preferred: Sequence[str], available: Sequence[str]) -> str:
    """The first language of the computer that wLib has, else English."""
    by_code = {code.lower(): code for code in available}
    for wanted in preferred:
        if exact := by_code.get(wanted.lower()):
            return exact
        for code in available:
            if base_language(code) == base_language(wanted) and _script(
                code
            ) == _script(wanted):
                return code
    return SOURCE_CODE


def _own_language(setting: str) -> str:
    """The language without a tried file."""
    codes = language_codes()
    if setting not in codes:
        setting = match_language(host_platform.preferred_languages(), codes)
    broken = setting != SOURCE_CODE and _shipped(setting).broken
    return SOURCE_CODE if broken else setting


def _apply() -> None:
    """Work out the language in use. Runs with the lock."""
    global _in_use
    code, from_file = SOURCE_CODE, False
    texts: Mapping[str, str] = {}
    if languages_shown():
        checked = _tried.checked if _tried is not None else None
        code = checked.code if checked is not None else _own_language(_setting)
        if code != SOURCE_CODE and os.path.isfile(
            translation_files.file_path(locales_dir(), code)
        ):
            texts = _shipped(code).texts
        if checked is not None:
            # What the file has not got comes from wLib's own file. What is
            # wrong in it shows in English, so the translator sees it.
            wrong = {problem.name for problem in checked.problems}
            own = {name: text for name, text in texts.items() if name not in wrong}
            texts, from_file = {**own, **checked.texts}, True
    _in_use = _InUse(
        code,
        language_rule(code) or translation_files.RULES[SOURCE_CODE],
        texts,
        from_file,
        _in_use.revision + 1,
    )


def start(setting: object, tried_path: object) -> None:
    """Read the two settings at the start of wLib. Never raises."""
    global _setting, _tried
    with _lock:
        _setting = setting if isinstance(setting, str) else ""
        path = tried_path if isinstance(tried_path, str) else ""
        _tried = None
        if path and languages_shown():
            _tried = _read_tried(path)
            if _tried.error:
                print(f"[wLib] The tried translation file: {_tried.error}")
        _apply()
        if languages_shown():
            print(f"[wLib] Language: {_in_use.code}")


def set_language(setting: str) -> None:
    global _setting
    with _lock:
        _setting = setting
        _apply()


def language() -> str:
    """The code of the language in use."""
    return _in_use.code


def revision() -> int:
    """Another number after each change of the texts."""
    return _in_use.revision


def page_language() -> dict[str, object]:
    """The language in use, and whether the page must ask for its texts."""
    used = _in_use
    return {"language": used.code, "from_file": used.from_file}


def page_query() -> dict[str, str]:
    """What the address of the page says about the language (design D6 and
    D8); "" for a part that it must not have."""
    used = _in_use
    return {
        "lang": "" if used.code == SOURCE_CODE else used.code,
        "langFile": "1" if used.from_file else "",
    }


# --- trying a file ----------------------------------------------------------


def _read_tried(path: str) -> TriedFile:
    if os.path.isdir(path):
        return TriedFile(path, error="This is a folder, not a file.")
    try:
        data = translation_files.read_bytes(path)
    except FileNotFoundError:
        return TriedFile(path, error="The file is missing.")
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else ""
        return TriedFile(
            path, error=f"The file could not be read: {reason or 'unknown reason'}."
        )
    checked = translation_files.check(translation_files.parse(data), _english())
    if checked.broken:
        problem = checked.problems[-1]
        return TriedFile(path, error=problem.message, error_line=problem.line)
    return TriedFile(path, checked)


def read_file(path: str) -> TriedFile:
    """Read a file without using it. `error` says why it cannot be used."""
    with _lock:
        return _read_tried(path)


def use_file(found: TriedFile) -> None:
    """Use a file that `read_file()` could read."""
    global _tried
    with _lock:
        _tried = found
        _apply()


def load_again() -> TriedFile | None:
    """Read the tried file again. When that fails, what was read before stays
    in use."""
    global _tried
    with _lock:
        if _tried is None:
            return None
        found = _read_tried(_tried.path)
        if found.checked is None:
            _tried = replace(found, checked=_tried.checked)
        else:
            _tried = found
            _apply()
        return _tried


def stop_trying() -> None:
    global _tried
    with _lock:
        _tried = None
        _apply()


def tried_file() -> TriedFile | None:
    return _tried


def page_texts() -> Mapping[str, str]:
    """The texts of the language in use, without the English ones."""
    return _in_use.texts


# --- the texts --------------------------------------------------------------


def _unknown(name: str, message: str) -> None:
    if strict:
        raise KeyError(message)
    if name not in _named:
        _named.add(name)
        print(f"[wLib] {message}")


def _fill(name: str, text: str, values: Mapping[str, object]) -> str:
    """Put the values in, in one pass: braces inside a value stay."""

    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values:
            return str(values[key])
        _unknown(f"{name} {key}", f'The text "{name}" got no value for "{key}".')
        return match.group()

    return VALUE.sub(value, text)


def t(name: str, /, **values: object) -> str:
    """The text `name` in the language in use, with its values."""
    text = _in_use.texts.get(name) or _english().texts.get(name)
    if text is None:
        _unknown(name, f'locales/en.json has no text "{name}".')
        return name
    return _fill(name, text, values)


def t_count(name: str, count: int, /, **values: object) -> str:
    """The form of the text `name` for `count`, which is also its {{count}}."""
    used = _in_use
    english = translation_files.RULES[SOURCE_CODE]
    text = used.texts.get(f"{name}_{plural_form(used.rule, count)}") or (
        _english().texts.get(f"{name}_{plural_form(english, count)}")
    )
    if text is None:
        _unknown(name, f'locales/en.json has no text "{name}" with plural forms.')
        return name
    return _fill(name, text, {"count": format_number(count), **values})


def format_number(value: float, decimals: int = 0) -> str:
    """A number with the marks of the language in use. In English it looks as
    it did before languages: without a mark for thousands."""
    used = _in_use
    text = f"{value:.{decimals}f}"
    if used.code == SOURCE_CODE:
        return text
    sign, digits = ("-", text[1:]) if text.startswith("-") else ("", text)
    whole, _, rest = digits.partition(".")
    if len(whole) >= used.rule.group_from:
        whole = f"{int(whole):,}".replace(",", used.rule.group)
    return sign + whole + (used.rule.decimal + rest if rest else "")
