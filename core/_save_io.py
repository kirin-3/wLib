# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared save-editor error types, fingerprinting, and atomic temp-file replacement."""

from __future__ import annotations

import hashlib
import os
import shutil
from typing import ClassVar

from core.game_tools import create_temp_file
from core.messages import msg

TEMP_SUFFIX = ".wlib-tmp"
CHANGED_MESSAGE = msg("tools.message.save_changed_since_opened")

Fingerprint = tuple[int, int, int, int, str]


class RpgmSaveError(Exception):
    """A save editor action failed; the message is safe to show the user."""

    default_code: ClassVar[str] = "error"

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code: str = code if code is not None else self.default_code


class UnsupportedSaveFormat(RpgmSaveError):
    default_code: ClassVar[str] = "unsupported_format"


class InvalidPatch(RpgmSaveError):
    default_code: ClassVar[str] = "invalid_patch"


class SaveChanged(RpgmSaveError):
    default_code: ClassVar[str] = "changed"


class BackupFailed(RpgmSaveError):
    default_code: ClassVar[str] = "backup_failed"


def reject_symlink(path: str) -> None:
    if os.path.islink(path):
        # The backup skips links and the replace would turn the link into a
        # plain file, so the edit would have no backup of the real slot.
        raise RpgmSaveError(
            msg("tools.message.save_file_link_to_another_file"),
            "write_failed",
        )


def revision_of(data: bytes) -> str:
    """The editor's revision token for slot bytes: their SHA-256 hex digest.

    `load_save()` returns it for the bytes it decoded, and `write_save()`
    compares it with the digest in `read_fingerprint()`.
    """
    return hashlib.sha256(data).hexdigest()


def read_fingerprint(
    path: str, *, max_bytes: int | None = None
) -> tuple[bytes, Fingerprint]:
    """Read `path` and return its bytes and a fingerprint of those bytes.

    The fingerprint holds the size, mtime_ns, device and inode from the open
    handle, and a SHA-256 of the bytes read.
    """
    try:
        with open(path, "rb") as handle:
            stat = os.fstat(handle.fileno())
            if max_bytes is not None and stat.st_size > max_bytes:
                raise UnsupportedSaveFormat(
                    msg("tools.message.save_file_too_large_to_open")
                )
            data = handle.read() if max_bytes is None else handle.read(max_bytes + 1)
    except UnsupportedSaveFormat:
        raise
    except FileNotFoundError as exc:
        raise SaveChanged(msg("tools.message.save_file_gone")) from exc
    except OSError as exc:
        raise RpgmSaveError(
            msg("tools.message.save_file_could_not_read"), "read_failed"
        ) from exc
    if max_bytes is not None and len(data) > max_bytes:
        raise UnsupportedSaveFormat(msg("tools.message.save_file_too_large_to_open"))
    digest = revision_of(data)
    return data, (len(data), stat.st_mtime_ns, stat.st_dev, stat.st_ino, digest)


def atomic_replace_checked(path: str, encoded: bytes, fingerprint: Fingerprint) -> None:
    """Write `encoded` to a temp file, recheck `fingerprint`, and replace `path`."""
    temp = ""
    try:
        fd, temp = create_temp_file(path, TEMP_SUFFIX)
        with os.fdopen(fd, "wb") as handle:
            _ = handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            shutil.copymode(path, temp)
        except OSError:
            pass
        _, current = read_fingerprint(path)
        if current != fingerprint:
            raise SaveChanged(CHANGED_MESSAGE)
        os.replace(temp, path)
    except OSError as exc:
        raise RpgmSaveError(
            msg("tools.message.save_could_not_written", reason=exc.strerror or exc),
            "write_failed",
        ) from exc
    finally:
        if temp and os.path.lexists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


def unknown_name(category: str, number: int) -> str:
    """The name of a thing in a save that the game's data does not have."""
    match category:
        case "weapon":
            return msg("tools.save_editor.unknown_weapon", number=number)
        case "armor":
            return msg("tools.save_editor.unknown_armor", number=number)
        case _:
            return msg("tools.save_editor.unknown_item", number=number)
