# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows/FAT/exFAT filename rules and drive capability probe.

This module imports only the Python standard library so archive installs
and per-game mod tools can both share one name rule with no import cycle.
"""

from __future__ import annotations

import contextlib
import errno
import os
import posixpath
import re
import secrets
import sys
from collections.abc import Sequence

WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_INVALID_DRIVE_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_PROBE_PREFIX = ".wlib-name-probe-"
_PROBE_SUFFIX = '-<>:"|?*'
_LIMIT_ERRNOS = frozenset(
    code
    for code in (getattr(errno, "EINVAL", None), getattr(errno, "EILSEQ", None))
    if isinstance(code, int)
)


def windows_safe_part(part: str) -> str:
    """Make one path component safe for Windows, exFAT and FAT drives.

    Replaces ``<>:"|?*`` and ASCII control characters with ``_``, strips
    trailing dots and spaces, prefixes reserved DOS device names with ``_``,
    and returns ``_`` when nothing remains. Other characters stay as-is.
    """
    cleaned = _INVALID_DRIVE_CHARS_RE.sub("_", part)
    cleaned = cleaned.rstrip(". ")
    if not cleaned:
        return "_"
    base = cleaned.split(".", 1)[0].rstrip(" ").upper()
    if base in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def has_unsafe_drive_part(parts: Sequence[str]) -> bool:
    """True when any path component changes under ``windows_safe_part``."""
    return any(windows_safe_part(part) != part for part in parts)


def path_needs_drive_mapping(path: str) -> bool:
    """True when any non-trivial component of relative ``path`` would change."""
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    return has_unsafe_drive_part(parts)


def windows_safe_link_target(target: str) -> str:
    """Apply ``windows_safe_part`` to each name part of a symlink target.

    Preserves ``""``, ``"."`` and ``".."`` segments so relative links keep
    their traversal structure.
    """
    parts = target.replace("\\", "/").split("/")
    mapped = [
        part if part in ("", ".", "..") else windows_safe_part(part) for part in parts
    ]
    return "/".join(mapped)


def drive_limits_names(folder: str) -> bool:
    """True when ``folder`` sits on a drive that rejects Windows-unsafe names.

    Always True on Windows. On Linux, creates and removes one exclusive probe
    file whose name contains ``<>:"|?*``; ``EINVAL`` or ``EILSEQ`` means the
    drive limits names, and any other result (success or another error such
    as ``EACCES``/``EROFS``/``ENOSPC``) returns False.
    """
    if sys.platform.startswith("win"):
        return True
    probe = os.path.join(
        folder, f"{_PROBE_PREFIX}{secrets.token_hex(8)}{_PROBE_SUFFIX}"
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    created = False
    try:
        fd = os.open(probe, flags, 0o600)
        created = True
        os.close(fd)
        return False
    except OSError as exc:
        return exc.errno in _LIMIT_ERRNOS
    finally:
        if created:
            with contextlib.suppress(OSError):
                os.unlink(probe)


class NameMapper:
    """Map archive-relative paths to Windows/FAT-safe paths in archive order.

    Folders whose mapped names match (case-insensitively) merge into one
    folder. Files whose mapped path collides with an earlier file or folder
    get `` (2)``, `` (3)``, ... before the last extension.
    """

    def __init__(self) -> None:
        self._used: set[str] = set()
        self._dirs: dict[str, str] = {}
        self._mapped_by_raw: dict[str, str] = {}
        self._changes: list[tuple[str, str]] = []

    @property
    def changes(self) -> list[tuple[str, str]]:
        """List of ``(original, mapped)`` pairs for entries whose path changed."""
        return list(self._changes)

    def lookup(self, path: str) -> str | None:
        """Return the mapped path of an earlier entry, or None."""
        key = posixpath.normpath(path.replace("\\", "/"))
        return self._mapped_by_raw.get(key)

    def _register_dirs(self, dir_parts: Sequence[str]) -> str:
        parent = ""
        for raw_part in dir_parts:
            safe = windows_safe_part(raw_part)
            candidate = f"{parent}/{safe}" if parent else safe
            folded = candidate.casefold()
            existing = self._dirs.get(folded)
            if existing is not None:
                parent = existing
                continue
            if folded in self._used:
                # An earlier file already has this name: number the folder.
                number = 2
                while True:
                    numbered = f"{safe} ({number})"
                    numbered_path = f"{parent}/{numbered}" if parent else numbered
                    if numbered_path.casefold() not in self._used:
                        break
                    number += 1
                # Later members of the same original folder reuse this name.
                self._dirs[folded] = numbered_path
                candidate = numbered_path
                folded = candidate.casefold()
            self._dirs[folded] = candidate
            self._used.add(folded)
            parent = candidate
        return parent

    def map(self, path: str, is_dir: bool = False) -> str:
        """Map one relative path and record it so later collisions get numbered."""
        normalized = path.replace("\\", "/")
        parts = [p for p in normalized.split("/") if p not in ("", ".")]
        if not parts:
            return ""
        raw_norm = "/".join(parts)
        if is_dir:
            mapped = self._register_dirs(parts)
        else:
            parent = self._register_dirs(parts[:-1])
            safe_file = windows_safe_part(parts[-1])
            candidate = f"{parent}/{safe_file}" if parent else safe_file
            folded = candidate.casefold()
            if folded in self._used:
                stem, ext = posixpath.splitext(safe_file)
                number = 2
                while True:
                    numbered = f"{stem} ({number}){ext}"
                    candidate = f"{parent}/{numbered}" if parent else numbered
                    folded = candidate.casefold()
                    if folded not in self._used:
                        break
                    number += 1
            self._used.add(folded)
            mapped = candidate
        self._mapped_by_raw[raw_norm] = mapped
        if mapped != raw_norm:
            self._changes.append((raw_norm, mapped))
        return mapped
