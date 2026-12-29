# SPDX-License-Identifier: GPL-3.0-or-later
"""RPG Maker MV/MZ plugin list: read, check, switch and restore `js/plugins.js`.

The list is read with a strict grammar (one `$plugins` assignment of a JSON
array, with only comments and white space around it). A switch replaces the
one `status` token of one entry and keeps every other byte. Everything takes
the data root (the folder holding `data/System.json`) so it can be tested
against a temp dir. Nothing is stored: each load reads the files again.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from core import rpgm_plugin_shelf as plugin_shelf
from core.drive_names import WINDOWS_RESERVED_NAMES
from core.game_tools import (
    GameToolError,
    create_temp_file,
    is_inside,
    safe_relative_parts,
)
from core.messages import msg

_log = logging.getLogger("wlib.rpgm_plugins")

LIST_LIMIT = 4 * 1024 * 1024
SCRIPT_LIMIT = 8 * 1024 * 1024
BACKUP_SUFFIX = ".wlib-backup"

ENGINE_MV = "mv"
ENGINE_MZ = "mz"
ENGINE_UNKNOWN = "unknown"

BACKUP_NONE = "none"
BACKUP_INVALID = "invalid"
BACKUP_SAME = "same"
BACKUP_TOGGLES = "toggles"
BACKUP_CHANGED = "changed"

_MZ_FOLDER_RULE = b"extractFileName(plugin.name)"
_READ_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)
# JavaScript white space that can sit around the assignment, BOM included.
_JS_SPACE = frozenset(" \t\n\r\v\f ﻿  ")
_JS_LINE_END = re.compile("[\n\r  ]")
_JSON_SPACE = frozenset(" \t\n\r")
_IDENTIFIER_CHAR = re.compile(r"[\w$]")
_TAG = re.compile(r"^[ \t]*\*?[ \t]*@(base|orderAfter|orderBefore)[ \t]+(.*)$", re.M)
_HEADER_LANG = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)(?=[ \t\r\n]|$)")
_HEADER_TAG = re.compile(r"^[ \t]*\*?[ \t]*@([A-Za-z_][A-Za-z0-9_]*)(?:[ \t]+(.*))?$")
_FIXED_NAME_SCAN = re.compile(
    r"//[^\r\n]*"
    + r"|/\*[\s\S]*?\*/"
    + r'|"(?:\\.|[^"\\\r\n])*"'
    + r"|'(?:\\.|[^'\\\r\n])*'"
    + r"|PluginManager\s*\.\s*(?:parameters|registerCommand)\s*\(\s*"
    + r"""(?:"([^"\\\r\n]+)"|'([^'\\\r\n]+)'|`([^`\\$\r\n]+)`)"""
)
_SURROGATE = re.compile("[\ud800-\udfff]")
_FORBIDDEN_NAME_CHARS = frozenset('/\\:*?"<>|#%')
NAME_MAX_LENGTH = 100


class PluginListError(GameToolError):
    """The plugin list or its backup cannot be used; the message is the reason."""


class StalePluginList(GameToolError):
    """The file changed after the list that a request refers to was loaded."""


class PluginFileChangedError(PluginListError):
    """The picked plugin file changed between preview and add."""


_WRITE_EXCL_FLAGS = (
    os.O_WRONLY
    | os.O_CREAT
    | os.O_EXCL
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_BINARY", 0)
)
_PICKED_READ_FLAGS = (
    os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
)


@dataclass(frozen=True)
class PluginEntry:
    index: int
    name: str
    description: str
    enabled: bool
    status_start: int
    status_end: int
    start: int = 0
    end: int = 0


@dataclass(frozen=True)
class PluginList:
    text: str
    entries: tuple[PluginEntry, ...]
    array_start: int = 0
    array_end: int = 0


@dataclass(frozen=True)
class PluginInfo:
    has_header: bool
    utf8_valid: bool
    targets: tuple[str, ...]
    description: str
    bases: tuple[str, ...]
    parameters: dict[str, str]
    fixed_names: tuple[str, ...]


# ── Strict reader ──


def _reject_constant(value: str) -> object:
    raise PluginListError(
        msg("internal.rpgm_plugins.plugins_array_uses_which_not_json", value=value)
    )


_DECODER = json.JSONDecoder(parse_constant=_reject_constant)


def _skip_js_space(text: str, pos: int) -> int:
    length = len(text)
    while pos < length:
        char = text[pos]
        if char in _JS_SPACE:
            pos += 1
        elif text.startswith("//", pos):
            match = _JS_LINE_END.search(text, pos + 2)
            pos = match.start() if match else length
        elif text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            if end < 0:
                raise PluginListError(
                    msg("internal.rpgm_plugins.comment_in_plugin_list_not_closed")
                )
            pos = end + 2
        else:
            break
    return pos


def _skip_json_space(text: str, pos: int) -> int:
    while pos < len(text) and text[pos] in _JSON_SPACE:
        pos += 1
    return pos


def _decode(text: str, pos: int) -> tuple[object, int]:
    try:
        value, end = cast(tuple[object, int], _DECODER.raw_decode(text, pos))
    except json.JSONDecodeError as exc:
        raise PluginListError(
            msg("internal.rpgm_plugins.plugins_array_not_valid_json", reason=exc)
        ) from exc
    return value, end


def _invalid(text: str, pos: int, expected: str) -> PluginListError:
    line = text.count("\n", 0, pos) + 1
    return PluginListError(
        msg(
            "internal.rpgm_plugins.plugins_array_expected",
            expected=expected,
            line=line,
        )
    )


def _parse_entry(text: str, pos: int, index: int) -> tuple[PluginEntry, int]:
    label = msg("internal.rpgm_plugins.entry", index=index + 1)
    obj_start = pos
    pos = _skip_json_space(text, pos + 1)
    names: list[object] = []
    statuses: list[tuple[object, int, int]] = []
    description: object = ""
    if pos < len(text) and text[pos] == "}":
        pos += 1
    else:
        while True:
            if pos >= len(text) or text[pos] != '"':
                raise _invalid(text, pos, msg("internal.rpgm_plugins.a_key"))
            key, pos = _decode(text, pos)
            pos = _skip_json_space(text, pos)
            if pos >= len(text) or text[pos] != ":":
                raise _invalid(text, pos, "':'")
            start = _skip_json_space(text, pos + 1)
            value, pos = _decode(text, start)
            if key == "status":
                statuses.append((value, start, pos))
            elif key == "name":
                names.append(value)
            elif key == "description":
                description = value
            pos = _skip_json_space(text, pos)
            if pos < len(text) and text[pos] == ",":
                pos = _skip_json_space(text, pos + 1)
                continue
            if pos < len(text) and text[pos] == "}":
                pos += 1
                break
            raise _invalid(text, pos, "',' or '}'")
    if len(names) != 1 or not isinstance(names[0], str):
        raise PluginListError(
            msg("internal.rpgm_plugins.has_no_single_text_name", name=label)
        )
    if not statuses:
        raise PluginListError(
            msg("internal.rpgm_plugins.has_no_true_false_status", name=label)
        )
    if len(statuses) > 1:
        raise PluginListError(
            msg("internal.rpgm_plugins.has_more_than_one_status", name=label)
        )
    status, start, end = statuses[0]
    if type(status) is not bool:
        raise PluginListError(
            msg("internal.rpgm_plugins.has_status_not_true_or_false", name=label)
        )
    return (
        PluginEntry(
            index,
            names[0],
            description if isinstance(description, str) else "",
            status,
            start,
            end,
            obj_start,
            pos,
        ),
        pos,
    )


def _parse_array(text: str, pos: int) -> tuple[list[PluginEntry], int, int]:
    entries: list[PluginEntry] = []
    pos = _skip_json_space(text, pos + 1)
    if pos < len(text) and text[pos] == "]":
        return entries, pos + 1, pos
    while True:
        if pos >= len(text) or text[pos] != "{":
            _value, _end = _decode(text, pos)
            raise PluginListError(
                msg("internal.rpgm_plugins.entry_not_object", number=len(entries) + 1)
            )
        entry, pos = _parse_entry(text, pos, len(entries))
        entries.append(entry)
        pos = _skip_json_space(text, pos)
        if pos < len(text) and text[pos] == ",":
            pos = _skip_json_space(text, pos + 1)
            continue
        if pos < len(text) and text[pos] == "]":
            return entries, pos + 1, pos
        raise _invalid(text, pos, "',' or ']'")


def parse_text(text: str) -> PluginList:
    """Parse the decoded text of `plugins.js`; raises PluginListError."""
    pos = _skip_js_space(text, 0)
    for keyword in ("var", "let", "const"):
        if text.startswith(keyword, pos):
            after = _skip_js_space(text, pos + len(keyword))
            if after > pos + len(keyword):
                pos = after
            break
    if not text.startswith("$plugins", pos) or (
        pos + 8 < len(text) and _IDENTIFIER_CHAR.match(text, pos + 8)
    ):
        raise PluginListError(msg("internal.rpgm_plugins.plugin_list_does_not_start"))
    pos = _skip_js_space(text, pos + 8)
    if not text.startswith("=", pos) or text.startswith("==", pos):
        raise PluginListError(msg("internal.rpgm_plugins.plugin_list_does_not_start"))
    pos = _skip_js_space(text, pos + 1)
    if not text.startswith("[", pos):
        raise PluginListError(msg("internal.rpgm_plugins.plugins_not_set_to_array"))
    array_start = pos
    try:
        entries, pos, array_end = _parse_array(text, pos)
    except RecursionError as exc:
        raise PluginListError(
            msg("internal.rpgm_plugins.plugins_array_nested_too_deeply")
        ) from exc
    pos = _skip_js_space(text, pos)
    if text.startswith(";", pos):
        pos = _skip_js_space(text, pos + 1)
    if pos != len(text):
        raise PluginListError(
            msg("internal.rpgm_plugins.plugin_list_has_code_after_plugins")
        )
    return PluginList(text, tuple(entries), array_start, array_end)


def parse_bytes(data: bytes) -> PluginList:
    if len(data) > LIST_LIMIT:
        raise PluginListError(
            msg("internal.rpgm_plugins.plugin_list_larger_than_4_mib")
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PluginListError(
            msg("internal.rpgm_plugins.plugin_list_not_utf_8_text")
        ) from exc
    return parse_text(text)


def _masked(plugins: PluginList) -> str:
    parts: list[str] = []
    last = 0
    for entry in plugins.entries:
        parts.append(plugins.text[last : entry.status_start])
        parts.append("\0")
        last = entry.status_end
    parts.append(plugins.text[last:])
    return "".join(parts)


def switched_text(plugins: PluginList, index: int, enabled: bool) -> str:
    entry = plugins.entries[index]
    token = "true" if enabled else "false"
    return plugins.text[: entry.status_start] + token + plugins.text[entry.status_end :]


def entry_object(plugins: PluginList, entry: PluginEntry) -> dict[str, object]:
    """The decoded JSON object of one entry, normalized to the four standard keys."""
    raw, _ = _decode(plugins.text, entry.start)
    params: dict[str, object] = {}
    if isinstance(raw, dict):
        raw_map = cast(dict[object, object], raw)
        raw_params = raw_map.get("parameters")
        if isinstance(raw_params, dict):
            params_map = cast(dict[object, object], raw_params)
            params = {str(k): v for k, v in params_map.items()}
    return {
        "name": entry.name,
        "status": entry.enabled,
        "description": entry.description,
        "parameters": params,
    }


def _line_ending(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def format_entry(
    name: str,
    status: bool,
    description: str,
    parameters: Mapping[str, object],
) -> str:
    """Format one entry as compact JSON in RPG Maker's key order."""
    payload = {
        "name": name,
        "status": bool(status),
        "description": description,
        "parameters": dict(parameters),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    raw = raw.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    # An unpaired surrogate cannot be written as UTF-8; keep it as an escape.
    return _SURROGATE.sub(lambda match: f"\\u{ord(match.group()):04x}", raw)


def inserted_text(plugins: PluginList, entry_json: str) -> str:
    """Append `entry_json` as the last entry and verify every other entry is unchanged."""
    nl = _line_ending(plugins.text)
    if plugins.entries:
        last = plugins.entries[-1]
        new_text = (
            plugins.text[: last.end] + "," + nl + entry_json + plugins.text[last.end :]
        )
    else:
        new_text = (
            plugins.text[: plugins.array_start + 1]
            + nl
            + entry_json
            + nl
            + plugins.text[plugins.array_end :]
        )
    check = parse_text(new_text)
    if len(check.entries) != len(plugins.entries) + 1:
        raise PluginListError(
            msg("internal.rpgm_plugins.adding_plugin_changed_entry_count_unexpectedly")
        )
    for old, new in zip(plugins.entries, check.entries[:-1], strict=True):
        if plugins.text[old.start : old.end] != new_text[new.start : new.end]:
            raise PluginListError(
                msg("internal.rpgm_plugins.adding_plugin_would_change_another_entry")
            )
    added = check.entries[-1]
    if new_text[added.start : added.end] != entry_json:
        raise PluginListError(
            msg("internal.rpgm_plugins.added_plugin_entry_did_not_parse")
        )
    return new_text


def removed_text(plugins: PluginList, index: int) -> str:
    """Remove entry `index` and verify every other entry is unchanged."""
    count = len(plugins.entries)
    if not 0 <= index < count:
        raise PluginListError(msg("internal.rpgm_plugins.plugin_entry_does_not_exist"))
    entry = plugins.entries[index]
    if count == 1:
        end = entry.end
        if plugins.text[: entry.start].endswith("\n"):
            if plugins.text.startswith("\r\n", end):
                end += 2
            elif plugins.text.startswith("\n", end):
                end += 1
        new_text = plugins.text[: entry.start] + plugins.text[end:]
    elif index == 0:
        nxt = plugins.entries[1]
        new_text = plugins.text[: entry.start] + plugins.text[nxt.start :]
    else:
        prev = plugins.entries[index - 1]
        new_text = plugins.text[: prev.end] + plugins.text[entry.end :]
    check = parse_text(new_text)
    if len(check.entries) != count - 1:
        raise PluginListError(
            msg(
                "internal.rpgm_plugins.removing_plugin_changed_entry_count_unexpectedly"
            )
        )
    expected = [item for item in plugins.entries if item.index != index]
    for old, new in zip(expected, check.entries, strict=True):
        if plugins.text[old.start : old.end] != new_text[new.start : new.end]:
            raise PluginListError(
                msg("internal.rpgm_plugins.removing_plugin_would_change_another_entry")
            )
    return new_text


# ── Header reader and plugin names ──


def _scan_fixed_names(text: str) -> tuple[str, ...]:
    """Names in `PluginManager` calls outside comments and strings.

    Text after the last `*/` is scanned apart: an unclosed `/*` there would make
    the pattern search to the end of the file once per `/*`.
    """
    split = text.rfind("*/") + 2 if "*/" in text else 0
    names: list[str] = []
    for part in (text[:split], text[split:].replace("/*", "  ")):
        for match in _FIXED_NAME_SCAN.finditer(part):
            found = match.group(1) or match.group(2) or match.group(3)
            if found and found not in names:
                names.append(found)
    return tuple(names)


def read_plugin_info(data: bytes) -> PluginInfo:
    """Read header metadata, default settings and fixed names from plugin bytes."""
    try:
        text = data.decode("utf-8")
        utf8_valid = True
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        utf8_valid = False

    blocks: list[tuple[str, str]] = []
    pos = 0
    while True:
        start = text.find("/*", pos)
        if start < 0:
            break
        end = text.find("*/", start + 2)
        if end < 0:
            end = len(text)
        if text.startswith("/*:", start):
            raw_body = text[start + 3 : end]
            if not raw_body or raw_body[0] in " \t\r\n":
                blocks.append(("", raw_body))
            else:
                lang_match = _HEADER_LANG.match(raw_body)
                if lang_match is not None:
                    blocks.append((lang_match.group(1), raw_body[lang_match.end() :]))
        pos = end + 2

    chosen: str | None = None
    if blocks:
        for lang, body in blocks:
            if lang == "":
                chosen = body
                break
        if chosen is None:
            for lang, body in blocks:
                if lang.lower() == "en":
                    chosen = body
                    break
        if chosen is None:
            chosen = blocks[0][1]

    targets: list[str] = []
    description = ""
    bases: list[str] = []
    parameters: dict[str, str] = {}
    if chosen is not None:
        current_param: str | None = None
        for line in chosen.splitlines():
            match = _HEADER_TAG.match(line)
            if match is None:
                continue
            tag = match.group(1)
            value = (match.group(2) or "").strip()
            if tag == "target":
                for token in re.split(r"[\s,]+", value):
                    if token.startswith("@"):
                        break
                    up = token.strip().upper()
                    if up in ("MV", "MZ") and up not in targets:
                        targets.append(up)
            elif tag == "plugindesc":
                if value and not description:
                    description = value
            elif tag == "base":
                if value and value not in bases:
                    bases.append(value)
            elif tag in ("command", "arg", "help"):
                current_param = None
            elif tag == "param":
                if value:
                    current_param = value
                    if value not in parameters:
                        parameters[value] = ""
                else:
                    current_param = None
            elif tag == "default" and current_param is not None:
                parameters[current_param] = value

    return PluginInfo(
        has_header=chosen is not None,
        utf8_valid=utf8_valid,
        targets=tuple(targets),
        description=description,
        bases=tuple(bases),
        parameters=parameters,
        fixed_names=_scan_fixed_names(text),
    )


def validate_plugin_name(name: str) -> str | None:
    """Return an error message when `name` is not a safe plugin name, else None."""
    if not name:
        return msg("tools.message.enter_plugin_name")
    if len(name) > NAME_MAX_LENGTH:
        return msg(
            "tools.message.plugin_name_longer_than_characters", limit=NAME_MAX_LENGTH
        )
    if name[0] in (" ", ".") or name[-1] in (" ", "."):
        return msg("tools.message.plugin_name_cannot_start_or_end")
    if _SURROGATE.search(name):
        return msg("tools.message.plugin_name_contains_invalid_character")
    for ch in name:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            return msg("tools.message.plugin_name_cannot_contain_control_characters")
        if ch in _FORBIDDEN_NAME_CHARS:
            return msg("tools.message.plugin_name_cannot_contain", character=ch)
    base = name.split(".", 1)[0].rstrip(" ").upper()
    if base in WINDOWS_RESERVED_NAMES:
        return msg("tools.message.reserved_windows_name", name=name)
    return None


def suggest_plugin_name(filename: str, fixed_names: Sequence[str]) -> tuple[str, bool]:
    """Return `(suggested_name, from_fixed_name)` from the file name and fixed names."""
    base = os.path.basename(filename)
    stem = base[:-3] if base.lower().endswith(".js") else base
    if len(fixed_names) == 1:
        fixed = fixed_names[0]
        if fixed != stem and validate_plugin_name(fixed) is None:
            return fixed, True
    return stem, False


# ── Safe file access ──


def _read_regular(path: str, limit: int, label: str) -> bytes | None:
    """The bytes of a regular, non-symlink file, or None when it is missing."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PluginListError(
            msg("tools.message.cannot_read", name=label, reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise PluginListError(msg("tools.message.symbolic_link", name=label))
    if not stat.S_ISREG(info.st_mode):
        raise PluginListError(msg("tools.message.not_regular_file", name=label))
    if info.st_size > limit:
        raise PluginListError(
            msg(
                "tools.message.larger_than_mib",
                name=label,
                limit=limit // (1024 * 1024),
            )
        )
    try:
        fd = os.open(path, _READ_FLAGS)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise PluginListError(msg("tools.message.not_regular_file", name=label))
            data = file.read(limit + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PluginListError(
            msg("tools.message.cannot_read", name=label, reason=exc.strerror)
        ) from exc
    if len(data) > limit:
        raise PluginListError(
            msg(
                "tools.message.larger_than_mib",
                name=label,
                limit=limit // (1024 * 1024),
            )
        )
    return data


def _read_quiet(path: str, limit: int) -> bytes | None:
    try:
        return _read_regular(path, limit, msg("tools.message.file"))
    except PluginListError:
        return None


def js_folder(root: str) -> str:
    """`<root>/js`, refused when it resolves outside the data root."""
    js = os.path.join(root, "js")
    if not is_inside(os.path.realpath(root), os.path.realpath(js)):
        raise PluginListError(msg("tools.message.js_folder_outside_games_data_folder"))
    if not os.path.isdir(js):
        raise PluginListError(msg("tools.message.js_folder_not_found"))
    return js


def plugins_folder(root: str, js: str) -> str:
    """`<root>/js/plugins`, refused when it resolves outside the data root."""
    root_real = os.path.realpath(root)
    folder = os.path.join(js, "plugins")
    if not is_inside(root_real, os.path.realpath(folder)):
        raise PluginListError(msg("tools.message.js_plugins_folder_outside_games_data"))
    if os.path.lexists(folder) and not os.path.isdir(folder):
        raise PluginListError(msg("tools.message.js_plugins_not_folder"))
    return folder


def _read_picked_file(path: str) -> bytes:
    """Read a user-picked `.js` file (non-empty, regular, <= 8 MiB)."""
    if not path:
        raise PluginListError(msg("tools.message.choose_plugin_file"))
    try:
        info = os.stat(path)
    except FileNotFoundError as exc:
        raise PluginListError(
            msg("tools.message.chosen_plugin_file_not_found")
        ) from exc
    except OSError as exc:
        raise PluginListError(
            msg("tools.message.plugin_file_cannot_read", reason=exc.strerror or exc)
        ) from exc
    if not stat.S_ISREG(info.st_mode):
        raise PluginListError(msg("tools.message.chosen_plugin_file_not_regular_file"))
    if info.st_size == 0:
        raise PluginListError(msg("tools.message.plugin_file_empty"))
    if info.st_size > SCRIPT_LIMIT:
        raise PluginListError(msg("tools.message.plugin_file_larger_than_8_mib"))
    try:
        fd = os.open(path, _PICKED_READ_FLAGS)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise PluginListError(
                    msg("tools.message.chosen_plugin_file_not_regular_file")
                )
            data = handle.read(SCRIPT_LIMIT + 1)
    except FileNotFoundError as exc:
        raise PluginListError(
            msg("tools.message.chosen_plugin_file_not_found")
        ) from exc
    except OSError as exc:
        raise PluginListError(
            msg("tools.message.plugin_file_cannot_read", reason=exc.strerror or exc)
        ) from exc
    if len(data) == 0:
        raise PluginListError(msg("tools.message.plugin_file_empty"))
    if len(data) > SCRIPT_LIMIT:
        raise PluginListError(msg("tools.message.plugin_file_larger_than_8_mib"))
    return data


def _find_plugin_file_ci(plugins_dir: str, name: str) -> tuple[str | None, str | None]:
    """Find an existing file matching `<name>.js` in `plugins_dir` (case-insensitive)."""
    if not os.path.isdir(plugins_dir):
        return None, None
    target = (name + ".js").casefold()
    try:
        names = sorted(os.listdir(plugins_dir))
    except OSError as exc:
        raise PluginListError(
            msg(
                "tools.message.js_plugins_folder_cannot_read",
                reason=exc.strerror or exc,
            )
        ) from exc
    exact = name + ".js"
    if exact in names:
        return exact, os.path.join(plugins_dir, exact)
    for listed in names:
        if listed.casefold() == target:
            return listed, os.path.join(plugins_dir, listed)
    return None, None


def _write_new_plugin_file(root: str, plugins_dir: str, name: str, data: bytes) -> str:
    """Exclusively create `js/plugins/<name>.js` and fsync; never overwrites."""
    os.makedirs(plugins_dir, exist_ok=True)
    root_real = os.path.realpath(root)
    if not is_inside(root_real, os.path.realpath(plugins_dir)):
        raise PluginListError(msg("tools.message.js_plugins_folder_outside_games_data"))
    destination = os.path.join(plugins_dir, name + ".js")
    if not is_inside(root_real, os.path.realpath(os.path.dirname(destination))):
        raise PluginListError(
            msg("tools.message.plugin_path_outside_games_data_folder")
        )
    try:
        fd = os.open(destination, _WRITE_EXCL_FLAGS, 0o666)
    except FileExistsError as exc:
        raise PluginListError(
            msg("tools.message.js_plugins_js_already_exists", name=name)
        ) from exc
    except OSError as exc:
        raise PluginListError(
            msg(
                "tools.message.could_not_write_js_plugins_js",
                name=name,
                reason=exc.strerror or exc,
            )
        ) from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            _ = handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            os.remove(destination)
        except OSError:
            pass
        raise
    return destination


def list_path(js: str) -> str:
    return os.path.join(js, "plugins.js")


def backup_path(js: str) -> str:
    return os.path.join(js, "plugins.js" + BACKUP_SUFFIX)


def revision_of(data: bytes | None) -> str:
    return "" if data is None else hashlib.sha256(data).hexdigest()


def _read_list(js: str) -> bytes | None:
    return _read_regular(list_path(js), LIST_LIMIT, msg("tools.message.plugin_list"))


# ── Engine rules and checks ──


def detect_plugin_engine(js: str) -> tuple[str, bool]:
    """(engine, whether the MZ loader removes folders from plugin names)."""
    managers = _read_quiet(os.path.join(js, "rmmz_managers.js"), SCRIPT_LIMIT)
    if managers is not None:
        return ENGINE_MZ, _MZ_FOLDER_RULE in managers
    if _read_quiet(os.path.join(js, "rpg_managers.js"), SCRIPT_LIMIT) is not None:
        return ENGINE_MV, False
    return ENGINE_UNKNOWN, False


def load_key(name: str, strip_folders: bool) -> str:
    return name.rsplit("/", 1)[-1] if strip_folders else name


FILE_OK = "ok"
FILE_CASE = "case"
FILE_MISSING = "missing"
FILE_UNSAFE = "unsafe"


class _FileLookup:
    """Finds `js/plugins/<name>.js` per path part, with one listing per folder."""

    def __init__(self, root: str, js: str) -> None:
        self._root_real: str = os.path.realpath(root)
        self._js: str = js
        self._listings: dict[str, list[str] | None] = {}

    def _listing(self, folder: str) -> list[str] | None:
        if folder not in self._listings:
            names: list[str] | None = None
            if is_inside(self._root_real, os.path.realpath(folder)):
                try:
                    names = sorted(os.listdir(folder))
                except OSError:
                    names = None
            self._listings[folder] = names
        return self._listings[folder]

    def find(self, name: str) -> tuple[str, str | None]:
        if not name or "\\" in name or "\0" in name:
            return FILE_UNSAFE, None
        parts = safe_relative_parts(name)
        if parts is None:
            return FILE_UNSAFE, None
        current = os.path.join(self._js, "plugins")
        if not is_inside(self._root_real, os.path.realpath(current)):
            return FILE_UNSAFE, None
        current = self._js
        case = False
        for part in ["plugins", *parts[:-1], parts[-1] + ".js"]:
            names = self._listing(current)
            if names is None:
                return FILE_MISSING, None
            if part not in names:
                folded = part.casefold()
                matches = [listed for listed in names if listed.casefold() == folded]
                if not matches:
                    return FILE_MISSING, None
                part = matches[0]
                case = True
            current = os.path.join(current, part)
        if not is_inside(self._root_real, os.path.realpath(current)):
            return FILE_UNSAFE, None
        if not os.path.isfile(current):
            return FILE_MISSING, None
        return (FILE_CASE if case else FILE_OK), current


def parse_header_tags(text: str) -> dict[str, list[str]]:
    """`@base`, `@orderAfter` and `@orderBefore` values from all `/*:` blocks."""
    tags: dict[str, list[str]] = {"base": [], "orderAfter": [], "orderBefore": []}
    pos = 0
    while True:
        start = text.find("/*", pos)
        if start < 0:
            break
        end = text.find("*/", start + 2)
        if end < 0:
            end = len(text)
        if text.startswith("/*:", start):
            for match in _TAG.finditer(text, start + 3, end):
                value = match.group(2).strip()
                if value.endswith("*/"):
                    value = value[:-2].rstrip()
                if value:
                    tags[match.group(1)].append(value)
        pos = end + 2
    return tags


def _read_header(path: str) -> dict[str, list[str]]:
    data = _read_quiet(path, SCRIPT_LIMIT)
    if data is None:
        return {"base": [], "orderAfter": [], "orderBefore": []}
    return parse_header_tags(data.decode("utf-8", errors="replace"))


def safe_text(value: str) -> str:
    """Replace unpaired surrogates so the text can cross the bridge as JSON."""
    return _SURROGATE.sub("�", value)


def _unique_by_key(values: list[str], strip: bool, own: str) -> list[tuple[str, str]]:
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for value in values:
        key = load_key(value, strip)
        if key == own or key in seen:
            continue
        seen.add(key)
        result.append((value, key))
    return result


def analyze(
    root: str,
    js: str,
    entries: tuple[PluginEntry, ...],
    engine: str,
    strip: bool,
    headers: bool = True,
) -> list[dict[str, object]]:
    """The entry payloads with load state, file checks and MZ header checks."""
    count = len(entries)
    keys = [load_key(entry.name, strip) for entry in entries]
    loaded = [False] * count
    duplicate = [False] * count
    first: dict[str, int] = {}
    for entry in entries:
        if not entry.enabled:
            continue
        if keys[entry.index] in first:
            duplicate[entry.index] = True
        else:
            first[keys[entry.index]] = entry.index
            loaded[entry.index] = True
    taken_over = {keys[i] for i in range(count) if duplicate[i]}

    lookup = _FileLookup(root, js)
    files: list[tuple[str, str | None]] = [
        (FILE_OK, None) if duplicate[i] else lookup.find(entry.name)
        for i, entry in enumerate(entries)
    ]

    tags: dict[int, dict[str, list[str]]] = {}
    if headers and engine == ENGINE_MZ:
        for i in range(count):
            path = files[i][1]
            if loaded[i] and path is not None:
                tags[i] = _read_header(path)

    needed_by: list[list[str]] = [[] for _ in range(count)]
    for i, declared in tags.items():
        for _value, key in _unique_by_key(declared["base"], strip, keys[i]):
            target = first.get(key)
            if target is not None and key not in taken_over:
                needed_by[target].append(safe_text(entries[i].name))

    payloads: list[dict[str, object]] = []
    for i, entry in enumerate(entries):
        issues: list[dict[str, object]] = []
        status = files[i][0]
        if duplicate[i]:
            issues.append({"code": "duplicate", "level": "note", "names": []})
        else:
            if status == FILE_UNSAFE:
                issues.append({"code": "unsafe_name", "level": "warning", "names": []})
            elif status == FILE_MISSING:
                issues.append(
                    {
                        "code": "missing_file",
                        "level": "warning" if loaded[i] else "note",
                        "names": [],
                    }
                )
            elif status == FILE_CASE:
                issues.append({"code": "case_mismatch", "level": "note", "names": []})
            declared = tags.get(i)
            if declared is not None:
                missing = [
                    safe_text(value)
                    for value, key in _unique_by_key(declared["base"], strip, keys[i])
                    if key not in first
                ]
                if missing:
                    issues.append(
                        {
                            "code": "missing_dependency",
                            "level": "warning",
                            "names": missing,
                        }
                    )
                for tag, direction in (
                    ("orderAfter", "after"),
                    ("orderBefore", "before"),
                ):
                    broken = [
                        safe_text(value)
                        for value, key in _unique_by_key(declared[tag], strip, keys[i])
                        if key in first
                        and (first[key] > i if direction == "after" else first[key] < i)
                    ]
                    if broken:
                        issues.append(
                            {
                                "code": "wrong_order",
                                "level": "warning",
                                "direction": direction,
                                "names": broken,
                            }
                        )
        payloads.append(
            {
                "index": entry.index,
                "name": safe_text(entry.name),
                "description": safe_text(entry.description),
                "enabled": entry.enabled,
                "loaded": loaded[i],
                "can_enable": status not in (FILE_UNSAFE, FILE_MISSING),
                "needed_by": needed_by[i],
                "issues": issues,
            }
        )
    return payloads


# ── Backup state ──


def backup_state(js: str, current: bytes | None) -> dict[str, str]:
    """`{state, reason}` from a compare of the backup with the current bytes."""
    try:
        backup = _read_regular(
            backup_path(js), LIST_LIMIT, msg("tools.message.the_backup")
        )
    except PluginListError as exc:
        return {"state": BACKUP_INVALID, "reason": str(exc)}
    if backup is None:
        return {"state": BACKUP_NONE, "reason": ""}
    try:
        saved = parse_bytes(backup)
    except PluginListError as exc:
        return {
            "state": BACKUP_INVALID,
            "reason": msg("tools.message.backup_not_readable_plugin_list", reason=exc),
        }
    if current is not None and current == backup:
        return {"state": BACKUP_SAME, "reason": ""}
    if current is not None:
        try:
            if _masked(parse_bytes(current)) == _masked(saved):
                return {"state": BACKUP_TOGGLES, "reason": ""}
        except PluginListError:
            pass
    return {"state": BACKUP_CHANGED, "reason": ""}


# ── Load ──


def _added_map(
    root: str,
    js: str,
    entries: tuple[PluginEntry, ...],
    records: Sequence[plugin_shelf.GamePluginRecord],
) -> set[int]:
    """Entry indices that match a recorded wLib add and still have the recorded hash."""
    if not records or not entries:
        return set()
    by_name = {rec.name.casefold(): rec for rec in records}
    lookup = _FileLookup(root, js)
    added: set[int] = set()
    for entry in entries:
        rec = by_name.get(entry.name.casefold())
        if rec is None:
            continue
        _status, path = lookup.find(entry.name)
        if path is None:
            continue
        raw = _read_quiet(path, SCRIPT_LIMIT)
        if raw is not None and hashlib.sha256(raw).hexdigest() == rec.sha256:
            added.add(entry.index)
    return added


def _add_again_list(
    entries: tuple[PluginEntry, ...],
    strip: bool,
    records: Sequence[plugin_shelf.GamePluginRecord],
    shelf_plugins: Sequence[plugin_shelf.ShelfPlugin],
    shelf_dir: str | None,
) -> list[dict[str, object]]:
    if not records:
        return []
    present = {load_key(entry.name, strip).casefold() for entry in entries}
    by_name = {plugin.name.casefold(): plugin for plugin in shelf_plugins}
    offers: list[dict[str, object]] = []
    for rec in records:
        if load_key(rec.name, strip).casefold() in present:
            continue
        shelf_plugin = by_name.get(rec.name.casefold())
        if shelf_plugin is None:
            continue
        if plugin_shelf.read_shelf_file_by_hash(shelf_plugin.sha256, shelf_dir) is None:
            continue
        offers.append(
            {
                "name": safe_text(rec.name),
                "description": safe_text(
                    str(rec.entry.get("description") or shelf_plugin.description)
                ),
                "enabled": bool(rec.entry.get("status", True)),
                "targets": list(shelf_plugin.targets),
            }
        )
    return offers


def _restore_removes_list(
    js: str,
    entries: Sequence[dict[str, object]],
    strip: bool,
    backup_kind: str,
) -> list[str]:
    """Names of wLib-added entries in the current list that Restore will take out."""
    if backup_kind != BACKUP_CHANGED or not entries:
        return []
    added_entries = [item for item in entries if item.get("added")]
    if not added_entries:
        return []
    backup_bytes = _read_quiet(backup_path(js), LIST_LIMIT)
    if backup_bytes is None:
        return []
    try:
        saved = parse_bytes(backup_bytes)
    except PluginListError:
        return []
    saved_keys = {load_key(e.name, strip).casefold() for e in saved.entries}
    return [
        str(item["name"])
        for item in added_entries
        if load_key(str(item["name"]), strip).casefold() not in saved_keys
    ]


def load_plugins(
    root: str, *, sync_uid: str = "", shelf_dir: str | None = None
) -> dict[str, object]:
    """The card state: engine, readable, reason, revision, entries, backup, add_again and shelf."""
    try:
        shelf_data = plugin_shelf.load_shelf(shelf_dir)
        shelf_payload: dict[str, object] = {
            "available": True,
            "reason": "",
            "plugins": [plugin.to_dict() for plugin in shelf_data.plugins],
        }
        records = list(shelf_data.games.get(sync_uid, ())) if sync_uid else []
        shelf_plugins = shelf_data.plugins
    except plugin_shelf.ShelfUnavailableError as exc:
        shelf_payload = {"available": False, "reason": str(exc), "plugins": []}
        records = []
        shelf_plugins = []

    try:
        js = js_folder(root)
    except PluginListError as exc:
        return {
            "engine": ENGINE_UNKNOWN,
            "readable": False,
            "reason": str(exc),
            "revision": "",
            "entries": [],
            "backup": {"state": BACKUP_NONE, "reason": ""},
            "restore_removes": [],
            "add_again": [],
            "shelf": shelf_payload,
        }
    engine, strip = detect_plugin_engine(js)
    state: dict[str, object] = {
        "engine": engine,
        "readable": False,
        "reason": "",
        "revision": "",
        "entries": [],
        "restore_removes": [],
        "add_again": [],
        "shelf": shelf_payload,
    }
    try:
        data = _read_list(js)
    except PluginListError as exc:
        state["reason"] = str(exc)
        # A symlink or special file at the list path: no restore over it.
        state["backup"] = {"state": BACKUP_NONE, "reason": ""}
        return state
    state["revision"] = revision_of(data)
    bstate = backup_state(js, data)
    state["backup"] = bstate
    if data is None:
        state["reason"] = msg("tools.message.js_plugins_js_not_found")
        return state
    try:
        plugins = parse_bytes(data)
    except PluginListError as exc:
        state["reason"] = str(exc)
        return state
    state["readable"] = True
    entries = analyze(root, js, plugins.entries, engine, strip)
    added_indices = _added_map(root, js, plugins.entries, records)
    for item in entries:
        item["added"] = item["index"] in added_indices
    state["entries"] = entries
    state["restore_removes"] = _restore_removes_list(
        js, entries, strip, bstate["state"]
    )
    state["add_again"] = _add_again_list(
        plugins.entries, strip, records, shelf_plugins, shelf_dir
    )
    return state


# ── Writes ──


def _write_atomic(
    path: str, data: bytes, mode_source: str, before_replace: Callable[[], None]
) -> None:
    """Write `data` to `path` through a temporary file and `os.replace`."""
    fd, temporary = create_temp_file(path)
    try:
        with os.fdopen(fd, "wb") as file:
            _ = file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if mode_source:
            shutil.copymode(mode_source, temporary)
        before_replace()
        os.replace(temporary, path)
        temporary = ""
    finally:
        if temporary:
            try:
                os.remove(temporary)
            except FileNotFoundError:
                pass


def _check_revision(js: str, revision: str) -> bytes | None:
    data = _read_list(js)
    if revision_of(data) != revision:
        raise StalePluginList(msg("tools.message.plugin_list_changed_after_loaded"))
    return data


def set_plugin_enabled(
    root: str,
    index: int,
    enabled: bool,
    revision: str,
    *,
    sync_uid: str = "",
    shelf_dir: str | None = None,
) -> dict[str, object]:
    """Switch one entry and return the new state; raises GameToolError."""
    js = js_folder(root)
    path = list_path(js)
    data = _check_revision(js, revision)
    if data is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(data)
    if not 0 <= index < len(plugins.entries):
        raise PluginListError(msg("tools.message.plugin_entry_does_not_exist"))
    entry = plugins.entries[index]
    if entry.enabled == enabled:
        return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)
    if enabled:
        engine, strip = detect_plugin_engine(js)
        payload = analyze(root, js, plugins.entries, engine, strip, headers=False)
        if not payload[index]["can_enable"]:
            raise PluginListError(msg("tools.message.plugin_cannot_switched"))
    backup = backup_path(js)
    try:
        backup_info = os.lstat(backup)
    except FileNotFoundError:
        backup_info = None
    if backup_info is not None and (
        stat.S_ISLNK(backup_info.st_mode) or not stat.S_ISREG(backup_info.st_mode)
    ):
        raise PluginListError(msg("tools.message.plugins_js_wlib_backup_not_regular"))

    text = switched_text(plugins, index, enabled)
    new_data = text.encode("utf-8")
    check = parse_bytes(new_data)
    if (
        len(check.entries) != len(plugins.entries)
        or _masked(check) != _masked(plugins)
        or any(
            new.enabled != (enabled if new.index == index else old.enabled)
            for new, old in zip(check.entries, plugins.entries, strict=True)
        )
    ):
        raise PluginListError(
            msg("tools.message.switch_would_change_more_than_one_text")
        )

    def still_current() -> None:
        _ = _check_revision(js, revision)

    if backup_info is None:
        _write_atomic(backup, data, path, still_current)
    _write_atomic(path, new_data, path, still_current)
    return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)


def restore_plugins(
    root: str,
    revision: str,
    replace_changed: bool,
    *,
    sync_uid: str = "",
    shelf_dir: str | None = None,
) -> dict[str, object]:
    """Put the backup back and return the new state; raises GameToolError."""
    js = js_folder(root)
    path = list_path(js)
    current = _check_revision(js, revision)
    state = backup_state(js, current)
    kind = state["state"]
    if kind == BACKUP_NONE:
        raise PluginListError(msg("tools.message.there_no_plugin_list_backup"))
    if kind == BACKUP_INVALID:
        raise PluginListError(state["reason"])
    if kind == BACKUP_SAME:
        raise PluginListError(msg("tools.message.plugin_list_already_equals_backup"))
    if kind == BACKUP_CHANGED and not replace_changed:
        raise PluginListError(msg("tools.message.plugin_list_has_other_changes"))
    backup = backup_path(js)
    data = _read_regular(backup, LIST_LIMIT, msg("tools.message.the_backup"))
    if data is None:
        raise PluginListError(msg("tools.message.there_no_plugin_list_backup"))

    def still_current() -> None:
        _ = _check_revision(js, revision)

    _write_atomic(path, data, path if current is not None else backup, still_current)
    return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)


# ── Inspect, add, remove and add again ──


def _resolve_source(
    source: Mapping[str, object], shelf_dir: str | None
) -> tuple[bytes, str, bool]:
    """Return `(bytes, filename_for_suggestion, from_shelf)` for a path or shelf source."""
    raw_path = source.get("path")
    raw_shelf = source.get("shelf")
    has_path = isinstance(raw_path, str) and bool(raw_path.strip())
    has_shelf = isinstance(raw_shelf, str) and bool(raw_shelf.strip())
    if has_path == has_shelf:
        raise PluginListError(msg("tools.message.choose_either_plugin_file_or_shelf"))
    if has_path:
        assert isinstance(raw_path, str)
        content = _read_picked_file(raw_path)
        return content, os.path.basename(raw_path), False
    assert isinstance(raw_shelf, str)
    shelf_plugin, content = plugin_shelf.read_shelf_file(raw_shelf, shelf_dir=shelf_dir)
    if len(content) == 0:
        raise PluginListError(msg("tools.message.plugin_file_empty"))
    if len(content) > SCRIPT_LIMIT:
        raise PluginListError(msg("tools.message.plugin_file_larger_than_8_mib"))
    return content, shelf_plugin.name + ".js", True


def inspect_plugin(
    root: str,
    source: Mapping[str, object],
    name: str | None = None,
    *,
    shelf_dir: str | None = None,
) -> dict[str, object]:
    """Read-only preview with suggested name, info, warnings, blockers and shelf conflict."""
    js = js_folder(root)
    plugins_dir = plugins_folder(root, js)
    list_bytes = _read_list(js)
    if list_bytes is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(list_bytes)
    engine, strip = detect_plugin_engine(js)

    content, source_filename, from_shelf = _resolve_source(source, shelf_dir)
    sha256 = hashlib.sha256(content).hexdigest()
    info = read_plugin_info(content)

    file_stem = (
        source_filename[:-3]
        if source_filename.lower().endswith(".js")
        else source_filename
    )
    if from_shelf:
        suggested, from_fixed = file_stem, False
    else:
        suggested, from_fixed = suggest_plugin_name(source_filename, info.fixed_names)
    chosen_name = suggested if name is None else name

    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, object]] = []
    existing_identical = False
    shelf_conflict: dict[str, object] | None = None

    name_err = validate_plugin_name(chosen_name)
    if name_err is not None:
        blockers.append({"code": "invalid_name", "message": name_err})
    else:
        chosen_key = load_key(chosen_name, strip).casefold()
        existing_entry = next(
            (
                e
                for e in plugins.entries
                if load_key(e.name, strip).casefold() == chosen_key
            ),
            None,
        )
        if existing_entry is not None:
            blockers.append(
                {
                    "code": "already_in_list",
                    "message": msg(
                        "tools.message.plugin_list_already",
                        name=safe_text(existing_entry.name),
                    ),
                }
            )
        listed_name, existing_path = _find_plugin_file_ci(plugins_dir, chosen_name)
        if listed_name is not None and existing_path is not None:
            try:
                if not is_inside(
                    os.path.realpath(root), os.path.realpath(existing_path)
                ):
                    raise PluginListError(
                        msg(
                            "tools.message.js_plugins_points_outside_games_data",
                            name=listed_name,
                        )
                    )
                existing_bytes = _read_regular(
                    existing_path, SCRIPT_LIMIT, f"js/plugins/{listed_name}"
                )
            except PluginListError as exc:
                blockers.append({"code": "file_conflict", "message": str(exc)})
            else:
                if (
                    existing_bytes is not None
                    and hashlib.sha256(existing_bytes).hexdigest() == sha256
                ):
                    existing_identical = True
                else:
                    blockers.append(
                        {
                            "code": "file_conflict",
                            "message": msg(
                                "tools.message.js_plugins_already_exists_with_different",
                                name=listed_name,
                            ),
                        }
                    )

    try:
        shelf_data = plugin_shelf.load_shelf(shelf_dir)
    except plugin_shelf.ShelfUnavailableError as exc:
        blockers.append({"code": "shelf_unavailable", "message": str(exc)})
    else:
        if name_err is None:
            folded = chosen_name.casefold()
            existing_shelf = next(
                (p for p in shelf_data.plugins if p.name.casefold() == folded), None
            )
            if existing_shelf is not None and existing_shelf.sha256 != sha256:
                shelf_conflict = {
                    "name": existing_shelf.name,
                    "sha256": existing_shelf.sha256,
                    "size": existing_shelf.size,
                }

    # Warnings (never block)
    if info.targets:
        if engine == ENGINE_MV and "MV" not in info.targets:
            warnings.append({"code": "wrong_engine", "target": info.targets[0]})
        elif engine == ENGINE_MZ and "MZ" not in info.targets:
            warnings.append({"code": "wrong_engine", "target": info.targets[0]})
    elif engine == ENGINE_MZ and info.has_header:
        warnings.append({"code": "no_target_mz"})

    if engine == ENGINE_MZ and info.bases:
        loaded_keys = {
            load_key(entry.name, strip) for entry in plugins.entries if entry.enabled
        }
        own_key = load_key(chosen_name, strip) if name_err is None else ""
        missing_bases = [
            safe_text(value)
            for value, key in _unique_by_key(list(info.bases), strip, own_key)
            if key not in loaded_keys
        ]
        if missing_bases:
            warnings.append({"code": "missing_dependency", "names": missing_bases})

    if not info.has_header:
        warnings.append({"code": "no_header"})
    if not info.utf8_valid:
        warnings.append({"code": "not_utf8"})
    if info.fixed_names and chosen_name not in info.fixed_names:
        warnings.append(
            {
                "code": "fixed_name_mismatch",
                "names": [safe_text(n) for n in info.fixed_names],
            }
        )

    bstate = backup_state(js, list_bytes)
    return {
        "name": safe_text(chosen_name),
        "suggested_name": safe_text(suggested),
        "suggested_from_fixed": from_fixed,
        "file_stem": safe_text(file_stem),
        "sha256": sha256,
        "size": len(content),
        "description": safe_text(info.description),
        "targets": list(info.targets),
        "param_count": len(info.parameters),
        "fixed_names": [safe_text(n) for n in info.fixed_names],
        "engine": engine,
        "revision": revision_of(list_bytes),
        "has_backup": bstate["state"] != BACKUP_NONE,
        "existing_identical": existing_identical,
        "shelf_conflict": shelf_conflict,
        "warnings": warnings,
        "blockers": blockers,
        "can_add": len(blockers) == 0,
    }


def _check_backup_target(backup: str) -> os.stat_result | None:
    try:
        info = os.lstat(backup)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise PluginListError(msg("tools.message.plugins_js_wlib_backup_not_regular"))
    return info


def _perform_add_writes(
    root: str,
    js: str,
    plugins_dir: str,
    list_bytes: bytes,
    new_list_bytes: bytes,
    revision: str,
    *,
    name: str,
    content: bytes,
    file_sha256: str,
    need_write_file: bool,
    wrote_file_flag: bool,
    entry_dict: dict[str, object],
    sync_uid: str,
    shelf_dir: str | None,
    live_sync_uids: Collection[str] | None,
) -> None:
    """Execute design 6 write steps 2..5 with undo of game file and game record."""
    path = list_path(js)
    backup = backup_path(js)
    backup_info = _check_backup_target(backup)

    previous_record: plugin_shelf.GamePluginRecord | None = None
    if sync_uid:
        for rec in plugin_shelf.get_game_records(sync_uid, shelf_dir=shelf_dir):
            if rec.name.casefold() == name.casefold():
                previous_record = rec
                break

    def still_current() -> None:
        _ = _check_revision(js, revision)

    created_game_file: str | None = None
    saved_record = False
    try:
        if need_write_file:
            created_game_file = _write_new_plugin_file(root, plugins_dir, name, content)
        if backup_info is None:
            _write_atomic(backup, list_bytes, path, still_current)
        if sync_uid:
            record = plugin_shelf.GamePluginRecord(
                name=name,
                sha256=file_sha256,
                wrote_file=wrote_file_flag,
                entry=entry_dict,
            )
            plugin_shelf.save_game_record(
                sync_uid,
                record,
                shelf_dir=shelf_dir,
                live_sync_uids=live_sync_uids,
            )
            saved_record = True
        _write_atomic(path, new_list_bytes, path, still_current)
    except Exception:
        if created_game_file is not None:
            try:
                os.remove(created_game_file)
            except OSError:
                pass
        if saved_record and sync_uid:
            try:
                if previous_record is not None:
                    plugin_shelf.save_game_record(
                        sync_uid,
                        previous_record,
                        shelf_dir=shelf_dir,
                        live_sync_uids=live_sync_uids,
                    )
                else:
                    _ = plugin_shelf.remove_game_record(
                        sync_uid,
                        name,
                        shelf_dir=shelf_dir,
                        live_sync_uids=live_sync_uids,
                    )
            except (OSError, plugin_shelf.ShelfError):
                pass
        raise


def add_plugin(
    root: str,
    source: Mapping[str, object],
    *,
    name: str,
    sha256: str,
    revision: str,
    replace_shelf: bool = False,
    sync_uid: str = "",
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> dict[str, object]:
    """Add one plugin file and list entry following design 6 write order and undo."""
    js = js_folder(root)
    plugins_dir = plugins_folder(root, js)
    list_bytes = _check_revision(js, revision)
    if list_bytes is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(list_bytes)

    name_err = validate_plugin_name(name)
    if name_err is not None:
        raise PluginListError(name_err)

    content, _filename, _from_shelf = _resolve_source(source, shelf_dir)
    actual_sha = hashlib.sha256(content).hexdigest()
    if actual_sha != sha256:
        raise PluginFileChangedError(
            msg("tools.message.plugin_file_changed_after_preview")
        )

    _engine, strip = detect_plugin_engine(js)
    chosen_key = load_key(name, strip).casefold()
    existing_entry = next(
        (
            e
            for e in plugins.entries
            if load_key(e.name, strip).casefold() == chosen_key
        ),
        None,
    )
    if existing_entry is not None:
        raise PluginListError(
            msg(
                "tools.message.plugin_list_already", name=safe_text(existing_entry.name)
            )
        )

    listed_name, existing_path = _find_plugin_file_ci(plugins_dir, name)
    if listed_name is not None and existing_path is not None:
        if not is_inside(os.path.realpath(root), os.path.realpath(existing_path)):
            raise PluginListError(
                msg(
                    "tools.message.js_plugins_points_outside_games_data",
                    name=listed_name,
                )
            )
        existing_bytes = _read_regular(
            existing_path, SCRIPT_LIMIT, f"js/plugins/{listed_name}"
        )
        if (
            existing_bytes is None
            or hashlib.sha256(existing_bytes).hexdigest() != actual_sha
        ):
            raise PluginListError(
                msg(
                    "tools.message.js_plugins_already_exists_with_different",
                    name=listed_name,
                )
            )
        need_write_file = False
        # After a list restore, the file that wLib wrote is still there.
        wrote_file_flag = any(
            rec.wrote_file
            and rec.sha256 == actual_sha
            and rec.name.casefold() == name.casefold()
            for rec in plugin_shelf.get_game_records(sync_uid, shelf_dir=shelf_dir)
        )
    else:
        need_write_file = True
        wrote_file_flag = True

    _ = _check_backup_target(backup_path(js))

    info = read_plugin_info(content)
    entry_dict: dict[str, object] = {
        "name": name,
        "status": True,
        "description": info.description,
        "parameters": dict(info.parameters),
    }
    entry_json = format_entry(name, True, info.description, info.parameters)
    new_list_bytes = inserted_text(plugins, entry_json).encode("utf-8")

    # Step 1: shelf copy (raises ShelfConflictError / ShelfUnavailableError before touching game)
    _ = plugin_shelf.put_shelf_plugin(
        name,
        content,
        description=info.description,
        targets=info.targets,
        replace=replace_shelf,
        shelf_dir=shelf_dir,
        live_sync_uids=live_sync_uids,
    )

    # Steps 2..5: game file -> backup -> game record -> plugins.js (with undo)
    _perform_add_writes(
        root,
        js,
        plugins_dir,
        list_bytes,
        new_list_bytes,
        revision,
        name=name,
        content=content,
        file_sha256=actual_sha,
        need_write_file=need_write_file,
        wrote_file_flag=wrote_file_flag,
        entry_dict=entry_dict,
        sync_uid=sync_uid,
        shelf_dir=shelf_dir,
        live_sync_uids=live_sync_uids,
    )
    return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)


def remove_plugin(
    root: str,
    index: int,
    revision: str,
    *,
    sync_uid: str = "",
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> dict[str, object]:
    """Remove one wLib-added plugin entry, its file if wLib wrote it, and its game record.

    The record goes first and comes back when the list cannot be written. The
    file and the record stay while another entry of the list has the same name.
    """
    js = js_folder(root)
    _ = plugins_folder(root, js)
    path = list_path(js)
    list_bytes = _check_revision(js, revision)
    if list_bytes is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(list_bytes)
    if not 0 <= index < len(plugins.entries):
        raise PluginListError(msg("tools.message.plugin_entry_does_not_exist"))
    entry = plugins.entries[index]

    records = plugin_shelf.get_game_records(sync_uid, shelf_dir=shelf_dir)
    rec = next((r for r in records if r.name.casefold() == entry.name.casefold()), None)
    if rec is None:
        raise PluginListError(msg("tools.message.plugin_not_added_by_wlib"))

    lookup = _FileLookup(root, js)
    _status, file_path = lookup.find(entry.name)
    if file_path is None:
        raise PluginListError(msg("tools.message.plugins_file_not_found"))
    file_bytes = _read_regular(file_path, SCRIPT_LIMIT, f"js/plugins/{entry.name}.js")
    if file_bytes is None or hashlib.sha256(file_bytes).hexdigest() != rec.sha256:
        raise PluginListError(msg("tools.message.plugins_file_does_not_match_what"))

    new_list_bytes = removed_text(plugins, index).encode("utf-8")
    backup = backup_path(js)
    backup_info = _check_backup_target(backup)
    still_listed = any(
        other.index != index and other.name.casefold() == entry.name.casefold()
        for other in plugins.entries
    )

    def still_current() -> None:
        _ = _check_revision(js, revision)

    if backup_info is None:
        _write_atomic(backup, list_bytes, path, still_current)
    if not still_listed:
        _ = plugin_shelf.remove_game_record(
            sync_uid,
            rec.name,
            shelf_dir=shelf_dir,
            live_sync_uids=live_sync_uids,
        )
    try:
        _write_atomic(path, new_list_bytes, path, still_current)
    except Exception:
        if not still_listed:
            try:
                plugin_shelf.save_game_record(
                    sync_uid,
                    rec,
                    shelf_dir=shelf_dir,
                    live_sync_uids=live_sync_uids,
                )
            except (OSError, plugin_shelf.ShelfError) as exc:
                _log.warning("Could not restore an added plugin record: %s", exc)
        raise

    if rec.wrote_file and not still_listed:
        try:
            current_bytes = _read_regular(
                file_path, SCRIPT_LIMIT, f"js/plugins/{entry.name}.js"
            )
            if (
                current_bytes is not None
                and hashlib.sha256(current_bytes).hexdigest() == rec.sha256
                and is_inside(os.path.realpath(root), os.path.realpath(file_path))
            ):
                os.remove(file_path)
        except (OSError, PluginListError) as exc:
            _log.warning("Could not delete a removed plugin's file: %s", exc)
    return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)


def add_plugins_again(
    root: str,
    revision: str,
    *,
    sync_uid: str = "",
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> dict[str, object]:
    """Re-add recorded plugins missing from the list, one by one, reporting each result."""
    js = js_folder(root)
    plugins_dir = plugins_folder(root, js)
    list_bytes = _check_revision(js, revision)
    if list_bytes is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(list_bytes)
    _engine, strip = detect_plugin_engine(js)

    shelf_data = plugin_shelf.load_shelf(shelf_dir)
    records = list(shelf_data.games.get(sync_uid, ())) if sync_uid else []
    shelf_by_name = {p.name.casefold(): p for p in shelf_data.plugins}
    present_keys = {load_key(e.name, strip).casefold() for e in plugins.entries}

    candidates = [
        rec
        for rec in records
        if load_key(rec.name, strip).casefold() not in present_keys
        and rec.name.casefold() in shelf_by_name
        and plugin_shelf.read_shelf_file_by_hash(
            shelf_by_name[rec.name.casefold()].sha256, shelf_dir
        )
        is not None
    ]
    if not candidates:
        return {
            "results": [],
            **load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir),
        }

    results: list[dict[str, object]] = []
    current_revision = revision
    for rec in candidates:
        name = rec.name
        name_err = validate_plugin_name(name)
        if name_err is not None:
            results.append({"name": safe_text(name), "added": False, "error": name_err})
            continue

        cur_bytes = _check_revision(js, current_revision)
        if cur_bytes is None:
            raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
        cur_plugins = parse_bytes(cur_bytes)
        cur_keys = {load_key(e.name, strip).casefold() for e in cur_plugins.entries}
        if load_key(name, strip).casefold() in cur_keys:
            results.append(
                {
                    "name": safe_text(name),
                    "added": False,
                    "error": msg(
                        "tools.message.plugin_list_already", name=safe_text(name)
                    ),
                }
            )
            continue

        shelf_plugin = shelf_by_name[name.casefold()]
        shelf_bytes = plugin_shelf.read_shelf_file_by_hash(
            shelf_plugin.sha256, shelf_dir
        )
        if shelf_bytes is None:
            results.append(
                {
                    "name": safe_text(name),
                    "added": False,
                    "error": msg("tools.message.shelf_copy_missing_or_damaged"),
                }
            )
            continue

        try:
            listed_name, existing_path = _find_plugin_file_ci(plugins_dir, name)
            if listed_name is not None and existing_path is not None:
                if not is_inside(
                    os.path.realpath(root), os.path.realpath(existing_path)
                ):
                    raise PluginListError(
                        msg(
                            "tools.message.js_plugins_points_outside_games_data",
                            name=listed_name,
                        )
                    )
                existing_bytes = _read_regular(
                    existing_path, SCRIPT_LIMIT, f"js/plugins/{listed_name}"
                )
                if existing_bytes is None:
                    raise PluginListError(
                        msg("tools.message.js_plugins_cannot_read", name=listed_name)
                    )
                existing_sha = hashlib.sha256(existing_bytes).hexdigest()
                if existing_sha == rec.sha256:
                    # Keep the recorded file in the game even if shelf has a newer copy.
                    chosen_bytes = existing_bytes
                    chosen_sha = existing_sha
                    need_write_file = False
                    wrote_file_flag = rec.wrote_file
                elif existing_sha == shelf_plugin.sha256:
                    chosen_bytes = existing_bytes
                    chosen_sha = existing_sha
                    need_write_file = False
                    wrote_file_flag = False
                else:
                    raise PluginListError(
                        msg(
                            "tools.message.js_plugins_already_exists_with_different",
                            name=listed_name,
                        )
                    )
            else:
                chosen_bytes = shelf_bytes
                chosen_sha = shelf_plugin.sha256
                need_write_file = True
                wrote_file_flag = True

            file_info = read_plugin_info(chosen_bytes)
            merged_params: dict[str, object] = dict(file_info.parameters)
            saved_params = rec.entry.get("parameters")
            if isinstance(saved_params, dict):
                saved_map = cast(dict[object, object], saved_params)
                for k, v in saved_map.items():
                    merged_params[str(k)] = v
            saved_status = bool(rec.entry.get("status", True))
            saved_desc = str(rec.entry.get("description") or file_info.description)
            entry_dict: dict[str, object] = {
                "name": name,
                "status": saved_status,
                "description": saved_desc,
                "parameters": merged_params,
            }
            entry_json = format_entry(name, saved_status, saved_desc, merged_params)
            new_list_bytes = inserted_text(cur_plugins, entry_json).encode("utf-8")

            _perform_add_writes(
                root,
                js,
                plugins_dir,
                cur_bytes,
                new_list_bytes,
                current_revision,
                name=name,
                content=chosen_bytes,
                file_sha256=chosen_sha,
                need_write_file=need_write_file,
                wrote_file_flag=wrote_file_flag,
                entry_dict=entry_dict,
                sync_uid=sync_uid,
                shelf_dir=shelf_dir,
                live_sync_uids=live_sync_uids,
            )
        except StalePluginList:
            raise
        except (GameToolError, OSError) as exc:
            results.append({"name": safe_text(name), "added": False, "error": str(exc)})
            continue

        current_revision = revision_of(new_list_bytes)
        results.append({"name": safe_text(name), "added": True, "error": ""})

    return {
        "results": results,
        **load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir),
    }


def dismiss_plugins(
    root: str,
    *,
    sync_uid: str = "",
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> dict[str, object]:
    """Dismiss the current Add again offer for this game without touching the shelf."""
    js = js_folder(root)
    list_bytes = _read_list(js)
    if list_bytes is None:
        raise PluginListError(msg("tools.message.js_plugins_js_not_found"))
    plugins = parse_bytes(list_bytes)
    _engine, strip = detect_plugin_engine(js)
    present_keys = {load_key(e.name, strip).casefold() for e in plugins.entries}
    records = plugin_shelf.get_game_records(sync_uid, shelf_dir=shelf_dir)
    to_dismiss = [
        rec.name
        for rec in records
        if load_key(rec.name, strip).casefold() not in present_keys
    ]
    if to_dismiss:
        _ = plugin_shelf.dismiss_game_records(
            sync_uid,
            names=to_dismiss,
            shelf_dir=shelf_dir,
            live_sync_uids=live_sync_uids,
        )
    return load_plugins(root, sync_uid=sync_uid, shelf_dir=shelf_dir)


def save_added_entries(
    game: Mapping[str, object] | str,
    folder: str,
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> int:
    """Save current `plugins.js` entries for recorded wLib-added plugins (never raises)."""
    from core.game_tools import rpgm_data_root

    sync_uid = game if isinstance(game, str) else str(game.get("sync_uid") or "")
    if not sync_uid or not folder:
        return 0
    try:
        records = plugin_shelf.get_game_records(sync_uid, shelf_dir=shelf_dir)
        if not records:
            return 0
        root = rpgm_data_root(folder)
        if root is None:
            return 0
        js = js_folder(root)
        data = _read_list(js)
        if data is None:
            return 0
        plugins = parse_bytes(data)
        entries_by_folded: dict[str, dict[str, object]] = {}
        for entry in plugins.entries:
            folded = entry.name.casefold()
            if folded not in entries_by_folded:
                entries_by_folded[folded] = entry_object(plugins, entry)
        return plugin_shelf.update_game_entries(
            sync_uid,
            entries_by_folded,
            shelf_dir=shelf_dir,
            live_sync_uids=live_sync_uids,
        )
    except Exception as exc:
        _log.warning("Could not save RPG Maker plugin entries before update: %s", exc)
        return 0
