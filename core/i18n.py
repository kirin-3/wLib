# SPDX-License-Identifier: GPL-3.0-or-later
"""The language of wLib, and the texts that Python shows in it.

`t()` and `t_count()` read `locales/` (core/translation_files.py). The page has
the same two functions in ui/src/i18n/. Python decides the language in use for
both, because the tray and the notifications have text without a page.

Only what shows at once in this process uses `t()`. All other text of Python is
a message (core/messages.py): English until `shown()` writes it in the language
in use, where it leaves Python for the page or for a notification.

A text without a translation shows in English. No call throws in a release: a
name that English does not have gives the name and one log entry.

Log files, diagnostics and bug reports stay in English: never use `t()` there.
"""

from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import cast

from core import host_platform, messages, translation_files
from core.messages import (
    ENGLISH,
    Message,
    Number,
    counted_text,
    english_texts,
    msg,
    plain_text,
)
from core.translation_files import (
    NAME_KEY,
    SOURCE_CODE,
    CheckedFile,
    Problem,
    Source,
    base_language,
    language_rule,
)

# Device-local (not in GENERAL_SETTINGS_KEYS or PATH_SETTINGS_KEYS): never
# exported or synced. "" is "Same as computer", else a code of `languages()`.
LANGUAGE_SETTING = "language"
# Device-local too: the path of the file of "Try a translation file", or "".
TRANSLATION_FILE_SETTING = "translation_file"
# Device-local too: "true" once the page has said that it took the language of
# the computer, or the user chose a language (ui/src/utils/languageNotice.ts).
LANGUAGE_NOTICE_SETTING = "language_notice_seen"
LANGUAGE_ARGUMENT = "--language"
# The page lists this many mistakes of a tried file.
MAX_LISTED_PROBLEMS = 50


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

    language: messages.Language = ENGLISH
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
_names: dict[str, str] = {}
_NAME_WITHIN = 4096
_NAME_LINE = re.compile(rb'"language\.name":\s*("(?:[^"\\]|\\.)*")')


def reset_for_tests() -> None:
    global _in_use, _setting, _tried, _source
    with _lock:
        _in_use, _setting, _tried, _source = _InUse(), "", None, None
        _files.clear()
        _names.clear()


# --- the files --------------------------------------------------------------


def _english() -> Source:
    """The English texts, as the check of another file needs them."""
    global _source
    source = _source
    if source is None:
        source = Source(english_texts())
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
                translation_files.file_path(messages.locales_dir(), code)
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


def _name_of(code: str) -> str:
    """The name of a language, from the first lines of its file. A check of the
    whole file takes 100 ms, and Settings asks for every name at each start."""
    known = _names.get(code)
    if known is None:
        path = translation_files.file_path(messages.locales_dir(), code)
        try:
            with open(path, "rb") as file:
                found = _NAME_LINE.search(file.read(_NAME_WITHIN))
            name = cast(object, json.loads(found[1])) if found else ""
            known = str(name).strip()
        except (OSError, ValueError):
            known = ""
        _names[code] = known
    return known


def languages() -> list[Language]:
    """Every language that wLib has, English first."""
    english = english_texts().get(
        NAME_KEY, "English"
    )  # i18n-ignore: the name of the language
    found = [Language(SOURCE_CODE, english)]
    for code in translation_files.language_codes(messages.locales_dir()):
        if name := _name_of(code):
            found.append(Language(code, name))
    return found


def language_codes() -> list[str]:
    return [SOURCE_CODE, *translation_files.language_codes(messages.locales_dir())]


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


def computer_languages() -> Sequence[str]:
    """Tests replace it, so that they do not depend on their computer."""
    return host_platform.preferred_languages()


def _own_language(setting: str) -> str:
    """The language without a tried file."""
    codes = language_codes()
    if setting not in codes:
        setting = match_language(computer_languages(), codes)
    broken = setting != SOURCE_CODE and _shipped(setting).broken
    return SOURCE_CODE if broken else setting


def _apply() -> None:
    """Work out the language in use. Runs with the lock."""
    global _in_use
    from_file = False
    texts: Mapping[str, str] = {}
    checked = _tried.checked if _tried is not None else None
    code = checked.code if checked is not None else _own_language(_setting)
    if code != SOURCE_CODE and os.path.isfile(
        translation_files.file_path(messages.locales_dir(), code)
    ):
        texts = _shipped(code).texts
    if checked is not None:
        # What the file has not got comes from wLib's own file. What is wrong
        # in it shows in English, so the translator sees it.
        wrong = {problem.name for problem in checked.problems}
        own = {name: text for name, text in texts.items() if name not in wrong}
        texts, from_file = {**own, **checked.texts}, True
    _in_use = _InUse(
        messages.Language(code, language_rule(code) or ENGLISH.rule, texts),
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
        if path:
            _tried = _read_tried(path)
            if _tried.error:
                print(f"[wLib] The tried translation file: {_tried.error}")
        _apply()
        print(f"[wLib] Language: {_in_use.language.code}")


def start_from_computer() -> None:
    """Before wLib can read its settings: the languages of the computer."""
    global _setting, _tried
    with _lock:
        _setting, _tried = "", None
        _apply()


def language_arguments() -> list[str]:
    """For a process of wLib that opens a window of its own and cannot read the
    settings (the game player, the DLsite sign-in)."""
    code = language()
    return [] if code == SOURCE_CODE else [LANGUAGE_ARGUMENT, code]


def start_helper(code: str) -> None:
    """The other side of `language_arguments()`. It has wLib's own files only,
    so a language that has none, of a tried file, shows in English."""
    set_language(code if code in language_codes() else SOURCE_CODE)


def set_language(setting: str) -> None:
    global _setting
    with _lock:
        _setting = setting
        _apply()


def language() -> str:
    """The code of the language in use."""
    return _in_use.language.code


def revision() -> int:
    """Another number after each change of the texts."""
    return _in_use.revision


def page_language() -> dict[str, object]:
    """The language in use, and whether the page must ask for its texts."""
    used = _in_use
    return {"language": used.language.code, "from_file": used.from_file}


def page_query() -> dict[str, str]:
    """What the address of the page says about the language (design D6 and
    D8); "" for a part that it must not have."""
    used = _in_use
    return {
        "lang": "" if used.language.code == SOURCE_CODE else used.language.code,
        "langFile": "1" if used.from_file else "",
    }


# --- trying a file ----------------------------------------------------------


def _read_tried(path: str) -> TriedFile:
    if os.path.isdir(path):
        return TriedFile(path, error=msg("settings.message.folder_not_file"))
    try:
        data = translation_files.read_bytes(path)
    except FileNotFoundError:
        return TriedFile(path, error=msg("settings.message.file_missing"))
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else ""
        return TriedFile(
            path,
            error=msg(
                "settings.message.file_could_not_read",
                reason=reason or msg("settings.message.unknown_reason"),
            ),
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
    return _in_use.language.texts


# --- the texts --------------------------------------------------------------


def t(name: str, /, **values: object) -> str:
    """The text `name` in the language in use, with its values."""
    return plain_text(name, values, _in_use.language)


def t_count(name: str, count: int, /, **values: object) -> str:
    """The form of the text `name` for `count`, which is also its {{count}}."""
    return counted_text(name, count, values, _in_use.language)


def format_number(value: float, decimals: int = 0) -> str:
    """A number with the marks of the language in use. In English it looks as
    it did before languages: without a mark for thousands."""
    return Number(value, decimals).write(_in_use.language)


def file_type(name: str, patterns: str) -> str:
    """An entry of a file picker, "Images (*.png;*.jpg)", in the language in use.
    A bracket, `|` or `;` in the label would break the entry."""
    label = " ".join(
        re.sub(r"[()|;\r\n]+", " ", t(name)).split()
    )  # i18n-ignore: the caller has it
    return f"{label} ({patterns})"


def fold_for_search(text: str) -> str:
    """Without case and accents, as `foldForSearch()` of the page compares."""
    plain = unicodedata.normalize("NFD", text.lower())
    letters = "".join(mark for mark in plain if unicodedata.category(mark)[0] != "M")
    return unicodedata.normalize("NFC", letters.replace("ı", "i"))


def shown[T](value: T) -> T:
    """A payload with each message in the language in use. In English it is the
    payload itself. Lists and dicts are copied, never changed."""
    language = _in_use.language
    if language.is_english:
        return value
    return cast(T, _shown(value, language))


# What an answer is mostly made of, and what can hold no message. A library of
# 3,000 games has 400,000 of them, so they do not get a call each.
_PLAIN = frozenset({str, int, float, bool, type(None)})


def _shown(value: object, language: messages.Language) -> object:
    if isinstance(value, str):
        return value.in_language(language) if isinstance(value, Message) else value
    if isinstance(value, dict):
        return {
            key: item if type(item) in _PLAIN else _shown(item, language)
            for key, item in cast(dict[object, object], value).items()
        }
    if isinstance(value, list):
        return [
            item if type(item) in _PLAIN else _shown(item, language)
            for item in cast(list[object], value)
        ]
    if isinstance(value, tuple):
        return tuple(_shown(item, language) for item in cast(tuple[object, ...], value))
    return value
