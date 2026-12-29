# SPDX-License-Identifier: GPL-3.0-or-later
"""Messages: English text that knows its name in `locales/en.json`.

`msg("saves.message.game_runs")` is a normal `str` with the finished English
text, so the log, the database, the browser extension and code that compares
messages see English in every language. It also keeps its name and its values,
and `core.i18n.shown()` writes it in the language in use where wLib shows it
(docs/localization.md, "Messages of Python").

A message keeps its name in an exception, in `str(exc)` and in a copy. It loses
it in `strip()`, a slice, `+` and an f-string: use `msg_join()` and values.

Only `core.translation_files` is imported here, so every module and every
helper process can make messages.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import cast, final, override

from core import translation_files
from core.translation_files import SOURCE_CODE, VALUE, LanguageRule, plural_form

# Tests set this: an unknown name or value is an error there.
strict = False

# --- the English texts ------------------------------------------------------


def locales_dir() -> str:
    """`locales/` lies in the root of the app, beside `extension/`."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if getattr(sys, "frozen", False):
        root = str(getattr(sys, "_MEIPASS", root))
    return os.path.join(root, "locales")


_lock = threading.Lock()
_english: Mapping[str, str] | None = None
_named: set[str] = set()


def reset_for_tests() -> None:
    global _english
    with _lock:
        _english = None
        _named.clear()


def _read_english() -> dict[str, str]:
    path = translation_files.file_path(locales_dir(), SOURCE_CODE)
    try:
        data = translation_files.read_bytes(path)
    except OSError as exc:
        print(f"[wLib] Could not read the English texts: {exc}")
        return {}
    try:
        # The plain reader takes a fifth of the time. Tests check the file.
        found = cast(object, json.loads(data.decode("utf-8-sig")))
        if isinstance(found, dict):
            texts = cast(dict[object, object], found)
            if all(isinstance(text, str) for text in texts.values()):
                return cast(dict[str, str], found)
    except (ValueError, RecursionError):
        pass
    # This one names the mistake, and uses what is good.
    raw = translation_files.parse(data)
    if raw.broken:
        print(f"[wLib] Could not read the English texts: {raw.problems[0].message}")
    return translation_files.strings(raw)


def english_texts() -> Mapping[str, str]:
    global _english
    texts = _english
    if texts is None:
        texts = _read_english()
        with _lock:
            _english = texts
    return texts


# --- a language -------------------------------------------------------------


@dataclass(frozen=True)
class Language:
    """What is needed to write a text in a language."""

    code: str = SOURCE_CODE
    rule: LanguageRule = translation_files.RULES[SOURCE_CODE]
    # Without the English ones.
    texts: Mapping[str, str] = field(default_factory=dict[str, str])

    @property
    def is_english(self) -> bool:
        """wLib's own English, not a tried file."""
        return self.code == SOURCE_CODE and not self.texts


ENGLISH = Language()


def _unknown(name: str, message: str) -> None:
    if strict:
        raise KeyError(message)
    if name not in _named:
        _named.add(name)
        print(f"[wLib] {message}")


def _fill(
    name: str, text: str, values: Mapping[str, object], language: Language
) -> str:
    """Put the values in, in one pass: braces inside a value stay."""

    def value(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values:
            return written(values[key], language)
        _unknown(
            f"{name} {key}", f'The text "{name}" got no value for "{key}".'
        )  # i18n-ignore: for the log
        return match.group()

    return VALUE.sub(value, text)


def plain_text(name: str, values: Mapping[str, object], language: Language) -> str:
    """The text `name` in a language, with its values."""
    text = language.texts.get(name) or english_texts().get(name)
    if text is None:
        _unknown(
            name, f'locales/en.json has no text "{name}".'
        )  # i18n-ignore: for the log
        return name
    return _fill(name, text, values, language)


def counted_text(
    name: str, count: int, values: Mapping[str, object], language: Language
) -> str:
    """The form of the text `name` for `count`, which is also its {{count}}."""
    text = language.texts.get(f"{name}_{plural_form(language.rule, count)}") or (
        english_texts().get(f"{name}_{plural_form(ENGLISH.rule, count)}")
    )
    if text is None:
        _unknown(
            name, f'locales/en.json has no text "{name}" with plural forms.'
        )  # i18n-ignore: for the log
        return name
    return _fill(name, text, {"count": Number(count), **values}, language)


# --- values -----------------------------------------------------------------


@final
@dataclass(frozen=True)
class Number:
    """A number that is written with the marks of the language when it shows."""

    value: int | float
    decimals: int = 0
    # English has a mark between thousands too.
    grouped: bool = False

    def write(self, language: Language) -> str:
        if language.code == SOURCE_CODE:
            mark = "," if self.grouped else ""
            return f"{self.value:{mark}.{self.decimals}f}"
        text = f"{self.value:.{self.decimals}f}"
        sign, digits = ("-", text[1:]) if text.startswith("-") else ("", text)
        whole, _, rest = digits.partition(".")
        if len(whole) >= language.rule.group_from:
            whole = f"{int(whole):,}".replace(",", language.rule.group)
        return sign + whole + (language.rule.decimal + rest if rest else "")

    @override
    def __str__(self) -> str:
        return self.write(ENGLISH)


def number(value: int | float, decimals: int = 0, *, grouped: bool = False) -> Number:
    """A value for a message. English gets a mark between thousands only with
    `grouped`. A plain `int` never gets marks: ports, versions, error numbers."""
    return Number(value, decimals, grouped)


def written(value: object, language: Language) -> str:
    """A value, a message or any other text as it shows in a language."""
    if isinstance(value, Message):
        return value.in_language(language)
    if isinstance(value, Number):
        return value.write(language)
    return str(value)


def _kept(value: object) -> object:
    """What a message keeps of a value: never a live object."""
    if isinstance(value, (str, Number)) or type(value) in (int, float):
        return value
    return str(value)


# --- messages ---------------------------------------------------------------


class Message(str):
    """English text with its name. `str` for all code that does not know it."""

    name: str = ""
    values: Mapping[str, object] = {}
    # The number that picks the plural form.
    number: int | None = None

    @classmethod
    def make(
        cls,
        text: str,
        name: str,
        values: Mapping[str, object],
        number: int | None = None,
    ) -> Message:
        message = cls(text)
        message.name, message.values, message.number = name, values, number
        return message

    @override
    def __str__(self) -> str:
        # So `str(exc)` gives the message itself.
        return self

    def __copy__(self) -> Message:
        return self

    def __deepcopy__(self, memo: object) -> Message:
        return self

    def in_language(self, language: Language) -> str:
        if language.is_english or not self.name:
            return str.__str__(self)
        if self.number is not None:
            return counted_text(self.name, self.number, self.values, language)
        return plain_text(self.name, self.values, language)


@final
class _Joined(Message):
    """Several messages in a row."""

    parts: tuple[object, ...] = ()
    separator: str = " "

    @classmethod
    def of(cls, parts: tuple[object, ...], separator: str) -> _Joined:
        message = cls(separator.join(written(part, ENGLISH) for part in parts))
        message.parts, message.separator = parts, separator
        return message

    @override
    def in_language(self, language: Language) -> str:
        return written(self.separator, language).join(
            written(part, language) for part in self.parts
        )


def msg(name: str, /, **values: object) -> str:
    """The message `name`. A value may be a message or a `number()`; a caught
    exception goes in as it is: `reason=exc`."""
    kept = {key: _kept(value) for key, value in values.items()}
    return Message.make(plain_text(name, kept, ENGLISH), name, kept)


def msg_count(name: str, count: int, /, **values: object) -> str:
    """The message `name` in the form for `count`, which is also {{count}}."""
    kept = {key: _kept(value) for key, value in values.items()}
    return Message.make(counted_text(name, count, kept, ENGLISH), name, kept, count)


def msg_join(parts: Iterable[object], separator: str = " ") -> str:
    """Several messages in a row, as one message."""
    kept = tuple(_kept(part) for part in parts)
    if len(kept) == 1 and isinstance(kept[0], str):
        return kept[0]
    return _Joined.of(kept, separator)


def msg_list(items: Iterable[object], last: str = "") -> str:
    """ "A, B, C"; with `last="and"` "A, B and C", with "or" "A, B or C"."""
    kept = [_kept(item) for item in items]
    comma = msg("common.list_separator")
    if not last or len(kept) < 2:
        return msg_join(kept, comma)
    first = msg_join(kept[:-1], comma)
    if last == "or":
        return msg("common.list.or", items=first, last=kept[-1])
    return msg("common.list.and", items=first, last=kept[-1])


def size_text(amount: float, unit: str, decimals: int = 1) -> str:
    """ "1.5 MB". `unit` is one of b, kb, mb, gb, tb, or of kib, mib, gib, tib.
    The caller has divided `amount`: each place keeps its own steps. Bytes
    never have decimals."""
    value = Number(amount, 0 if unit == "b" else decimals)
    if unit.endswith("ib"):
        return msg(f"common.size.{unit}", number=value)
    return msg(f"common.units.{unit}", number=value)


# --- messages that are saved ------------------------------------------------


def _record(value: object) -> object:
    if isinstance(value, _Joined):
        return {
            "parts": [_record(part) for part in value.parts],
            "separator": _record(value.separator),
            "text": str.__str__(value),
        }
    if isinstance(value, Message):
        record: dict[str, object] = {
            "name": value.name,
            "values": {key: _record(item) for key, item in value.values.items()},
            "text": str.__str__(value),
        }
        if value.number is not None:
            record["count"] = value.number
        return record
    if isinstance(value, Number):
        return {
            "number": value.value,
            "decimals": value.decimals,
            "grouped": value.grouped,
        }
    return value


def to_record(message: str) -> dict[str, object]:
    """A message as JSON can keep it, `{}` for any other text. `text` is its
    English, which `read_message()` compares with what was saved beside it."""
    record = _record(message) if isinstance(message, Message) else None
    return cast(dict[str, object], record) if isinstance(record, dict) else {}


def record_text(message: str) -> str:
    """`to_record()` as text, "" for a text that is no message."""
    record = to_record(message)
    return json.dumps(record, ensure_ascii=False) if record else ""


class _Unusable(Exception):
    pass


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _from_record(value: object, depth: int = 0) -> object:
    if depth > 20:
        raise _Unusable
    if isinstance(value, str) or type(value) in (int, float):
        return value
    if not isinstance(value, dict):
        raise _Unusable
    record = cast(dict[str, object], value)
    if "number" in record:
        found, decimals = record["number"], record.get("decimals", 0)
        if type(found) not in (int, float) or not _whole(decimals):
            raise _Unusable
        return Number(
            cast(float, found),
            min(max(cast(int, decimals), 0), 20),
            record.get("grouped") is True,
        )
    text = record.get("text")
    if not isinstance(text, str):
        raise _Unusable
    if "parts" in record:
        parts = record["parts"]
        separator = _from_record(record.get("separator"), depth + 1)
        if not isinstance(parts, list) or not isinstance(separator, str):
            raise _Unusable
        return _Joined.of(
            tuple(_from_record(part, depth + 1) for part in cast(list[object], parts)),
            separator,
        )
    name, values = record.get("name"), record.get("values")
    count = record.get("count")
    if not isinstance(name, str) or not isinstance(values, dict):
        raise _Unusable
    if count is not None and not _whole(count):
        raise _Unusable
    kept = {
        str(key): _from_record(item, depth + 1)
        for key, item in cast(dict[object, object], values).items()
    }
    known = set(kept) if count is None else {*kept, "count"}
    form = "" if count is None else f"_{plural_form(ENGLISH.rule, cast(int, count))}"
    source = english_texts().get(name + form)
    if source is None or not known.issuperset(VALUE.findall(source)):
        # Its name is gone, or the text has got another value since.
        return text
    return Message.make(text, name, kept, cast(int | None, count))


def read_message(english: str, record: object) -> str:
    """The saved text `english` with its name again. `record` is what
    `to_record()` or `record_text()` gave. The text alone is used when an older
    wLib wrote it, which does not know the record, or when the record is
    broken."""
    if isinstance(record, str):
        if not record:
            return english
        try:
            record = cast(object, json.loads(record))
        except (ValueError, RecursionError):
            return english
    if not isinstance(record, dict) or not english:
        return english
    if cast(dict[str, object], record).get("text") != english:
        return english
    try:
        found = _from_record(cast(object, record))
    except _Unusable:
        return english
    return found if isinstance(found, Message) and found == english else english


def error_fields(message: str) -> dict[str, object]:
    """An error for another process of wLib: English, and the record beside it,
    so each side shows it in its own language."""
    record = to_record(message)
    return {"error": message, **({"errorMessage": record} if record else {})}


def read_error(data: Mapping[str, object]) -> str:
    """The error of `error_fields()`. An older wLib sends no record."""
    return read_message(str(data.get("error") or ""), data.get("errorMessage"))
