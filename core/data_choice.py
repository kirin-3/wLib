# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads `data-location.json`, the choice of the data folder.

Apart from core/data_folder.py because `get_data_dir()` in
core/host_platform.py needs it. Imports nothing of wLib.
"""

from __future__ import annotations

import json
import ntpath
import os
import threading
from dataclasses import dataclass
from typing import cast

from core.messages import msg

CHOICE_FILE = "data-location.json"


def read_object(path: str) -> dict[str, object] | None:
    """The JSON object in `path`; None when there is no file.

    Raises OSError or ValueError for a file that cannot be read.
    """
    try:
        with open(path, encoding="utf-8") as handle:
            raw = cast(object, json.load(handle))
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not isinstance(raw, dict):
        raise ValueError(msg("internal.data_choice.not_json_object"))
    return cast(dict[str, object], raw)


@dataclass(frozen=True)
class Choice:
    path: str = ""
    # The move that wrote this choice, and nothing else, may delete the old copy.
    token: str = ""
    # wLib made the folder, so it removes the folder after a move out of it.
    created: bool = False
    # The file is there but cannot be read: the user has a chosen folder, and
    # wLib must not open the default one instead.
    broken: bool = False


_choices: dict[str, Choice] = {}
_choices_lock = threading.Lock()


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def same_path(a: str, b: str) -> bool:
    return _key(a) == _key(b)


def read_choice(base: str) -> Choice:
    """The stored choice, read from the file."""
    try:
        data = read_object(os.path.join(base, CHOICE_FILE))
    except (OSError, ValueError):
        return Choice(broken=True)
    if data is None:
        return Choice()
    path = data.get("path")
    # A Windows path is checked as one on every system (tests of both).
    if not isinstance(path, str) or not (os.path.isabs(path) or ntpath.isabs(path)):
        return Choice(broken=True)
    return Choice(
        path="" if same_path(path, base) else path,
        token=str(data.get("move") or ""),
        created=data.get("created") is True,
    )


def current_choice(base: str) -> Choice:
    """The choice that this process uses. It stays the same until the process
    ends or writes a new one: paths must not change under a running wLib."""
    key = _key(base)
    with _choices_lock:
        found = _choices.get(key)
        if found is None:
            found = _choices[key] = read_choice(base)
        return found


def chosen_folder(base: str) -> str:
    """The chosen data folder, or "" for the base folder."""
    return current_choice(base).path


def forget_choices() -> None:
    """Read the file again on the next question (after a write, and in tests)."""
    with _choices_lock:
        _choices.clear()
