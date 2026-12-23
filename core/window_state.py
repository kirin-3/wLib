# SPDX-License-Identifier: GPL-3.0-or-later
"""The main window's last geometry (size, position, maximized state).

The bytes come from Qt's QWidget.saveGeometry() and go back to
restoreGeometry(); this module only stores them. With the Qt Wayland plugin,
a maximize started by the compositor makes Qt store the maximized size as the
normal size, so a window closed maximized also keeps its own normal size.
The file is device-local: it is never exported, imported or synced."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from core.data_folder import make_data_folder
from core.host_platform import get_data_dir

WINDOW_STATE_FILE = "window-state.json"
VERSION = 1
# Larger than any real screen; a bigger value is a corrupt file.
MAX_SIDE = 100_000

_log = logging.getLogger("wlib.window")


@dataclass(frozen=True)
class SavedWindowState:
    geometry: bytes
    normal_size: tuple[int, int] | None = None


def state_path(data_dir: str | None = None) -> Path:
    return Path(data_dir or get_data_dir()) / WINDOW_STATE_FILE


def _size(value: object) -> tuple[int, int] | None:
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    if len(items) != 2:
        return None
    width, height = items
    if (
        type(width) is int
        and type(height) is int
        and 0 < width <= MAX_SIDE
        and 0 < height <= MAX_SIDE
    ):
        return width, height
    return None


def load(data_dir: str | None = None) -> SavedWindowState | None:
    """The saved state, or None when there is none or it is bad."""
    path = state_path(data_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        _log.warning("[wLib] Could not read %s: %s", path, error)
        return None
    try:
        payload = cast(object, json.loads(raw))
    except ValueError as error:
        _log.warning("[wLib] Ignoring invalid %s: %s", path, error)
        return None
    if not isinstance(payload, dict):
        _log.warning("[wLib] Ignoring invalid %s: not an object", path)
        return None
    data = cast(dict[str, object], payload)
    encoded = data.get("qt_geometry")
    if data.get("version") != VERSION or not isinstance(encoded, str):
        _log.warning("[wLib] Ignoring %s: unknown version or no geometry", path)
        return None
    try:
        geometry = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        _log.warning("[wLib] Ignoring invalid %s: %s", path, error)
        return None
    if not geometry:
        return None
    normal_size = None
    if "normal_size" in data:
        normal_size = _size(data["normal_size"])
        if normal_size is None:
            _log.warning("[wLib] Ignoring invalid normal_size in %s", path)
    return SavedWindowState(geometry, normal_size)


def save(
    geometry: bytes,
    normal_size: tuple[int, int] | None = None,
    data_dir: str | None = None,
) -> None:
    """Replace the saved state atomically."""
    path = state_path(data_dir)
    make_data_folder(str(path.parent))
    payload: dict[str, object] = {
        "version": VERSION,
        "qt_geometry": base64.b64encode(geometry).decode("ascii"),
    }
    if normal_size is not None:
        payload["normal_size"] = list(normal_size)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            _ = stream.write(json.dumps(payload))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
