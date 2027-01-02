# SPDX-License-Identifier: GPL-3.0-or-later
"""Which of the user's own covers belongs to a game, on every synced computer.

A reference names a picture by its checksum and says when the user chose it. The
sync file carries one for each game (`own_cover`), beside `uid`. The newest one
wins. This module holds the rules only: no files, no network, no database.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.image_validation import COVER_TYPES, MAX_COVER_SIZE

# The key of a reference in a game of the sync file.
FILE_KEY = "own_cover"
ENCRYPTED_EXTENSION = "wlibcover"

_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_FILE_NAME_RE = re.compile(
    rf"[0-9a-f]{{64}}\.(?:{'|'.join(COVER_TYPES)}|{ENCRYPTED_EXTENSION})\Z"
)
_EARLIEST = datetime(2000, 1, 1, tzinfo=UTC)
# A later time in a file is damage. It also leaves room for `time_after()`.
_LATEST = datetime(9000, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class CoverPicture:
    """What a cover file holds."""

    sha256: str
    ext: str
    size: int


@dataclass(frozen=True)
class OwnCover:
    """A cover the user chose, or removed (`sha256` is then empty)."""

    sha256: str
    ext: str
    size: int
    changed_at: str

    @property
    def order(self) -> tuple[str, str]:
        """The larger one wins. The times all have the same form, and with equal
        times the checksum decides, so every computer picks the same one."""
        return self.changed_at, self.sha256

    def payload(self) -> dict[str, object]:
        if not self.sha256:
            return {"sha256": "", "changed_at": self.changed_at}
        return {
            "sha256": self.sha256,
            "ext": self.ext,
            "size": self.size,
            "changed_at": self.changed_at,
        }

    def text(self) -> str:
        """The stored form; equal covers have equal texts."""
        return json.dumps(self.payload())


def utc_text(moment: datetime) -> str:
    """A time in the one form that references use: UTC with milliseconds."""
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _checked_time(value: object) -> str:
    if not isinstance(value, str) or len(value) > 40:
        return ""
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None or not _EARLIEST <= moment < _LATEST:
            return ""
        return utc_text(moment)
    except (ValueError, OverflowError):
        return ""


def _valid_picture(sha256: object, ext: object, size: object) -> bool:
    return (
        isinstance(sha256, str)
        and _SHA256_RE.match(sha256) is not None
        and isinstance(ext, str)
        and ext in COVER_TYPES
        and type(size) is int
        and 0 < size <= MAX_COVER_SIZE
    )


def read_reference(value: object) -> OwnCover | None:
    """A reference from a sync file or the database, or None when it is not valid.

    None means "unknown": it never changes or removes a cover."""
    if isinstance(value, str):
        try:
            value = cast(object, json.loads(value)) if value else None
        except ValueError:
            return None
    if not isinstance(value, Mapping):
        return None
    fields = cast(Mapping[str, object], value)
    changed_at = _checked_time(fields.get("changed_at"))
    if not changed_at:
        return None
    sha256, ext, size = fields.get("sha256"), fields.get("ext"), fields.get("size")
    if sha256 == "":
        return OwnCover("", "", 0, changed_at)
    if not _valid_picture(sha256, ext, size):
        return None
    return OwnCover(str(sha256), str(ext), cast(int, size), changed_at)


def is_newer(candidate: OwnCover | None, current: OwnCover | None) -> bool:
    """True when `candidate` replaces `current`; an unknown one never does."""
    if candidate is None:
        return False
    return current is None or candidate.order > current.order


def time_after(previous: OwnCover | None, now: datetime | None = None) -> str:
    """The time of a choice made now.

    Always later than the one it replaces, so a clock that is behind cannot make
    the user's own change lose."""
    moment = now or datetime.now(UTC)
    if previous is not None:
        before = datetime.fromisoformat(previous.changed_at)
        moment = max(moment, before + timedelta(milliseconds=1))
    return utc_text(moment)


def time_of_file(mtime: float) -> str:
    """The modification time of a cover file as the time of its choice.

    A file without a usable time counts as the oldest choice."""
    try:
        moment = datetime.fromtimestamp(mtime, UTC)
    except (ValueError, OverflowError, OSError):
        moment = _EARLIEST
    return utc_text(min(max(moment, _EARLIEST), datetime.now(UTC)))


def cover_file_name(cover: OwnCover, key: bytes | None) -> str:
    """The name of the picture in the sync location.

    With encryption the name hides the checksum: a known picture could be
    recognized by it."""
    if not key:
        return f"{cover.sha256}.{cover.ext}"
    name = hmac.new(key, cover.sha256.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{name}.{ENCRYPTED_EXTENSION}"


def is_cover_file_name(name: str) -> bool:
    return _FILE_NAME_RE.match(name) is not None


_NONCE_SIZE = 12
# What encryption adds to a picture: the nonce and the tag of AES-GCM.
ENCRYPTION_OVERHEAD = _NONCE_SIZE + 16


def stored_size(cover: OwnCover, key: bytes | None) -> int:
    """The size of the picture as a file in the sync location."""
    return cover.size + (ENCRYPTION_OVERHEAD if key else 0)


def seal_picture(data: bytes, cover: OwnCover, key: bytes | None) -> bytes:
    """The content of the file in the sync location.

    The file name is authenticated too, so nobody can swap two files."""
    if not key:
        return data
    nonce = secrets.token_bytes(_NONCE_SIZE)
    name = cover_file_name(cover, key).encode("ascii")
    return nonce + AESGCM(key).encrypt(nonce, data, name)


def open_picture(data: bytes, cover: OwnCover, key: bytes | None) -> bytes | None:
    """The picture of `cover`, or None when the file does not hold exactly that."""
    if len(data) != stored_size(cover, key):
        return None
    if key:
        name = cover_file_name(cover, key).encode("ascii")
        try:
            data = AESGCM(key).decrypt(data[:_NONCE_SIZE], data[_NONCE_SIZE:], name)
        except InvalidTag:
            return None
    return data if hashlib.sha256(data).hexdigest() == cover.sha256 else None
