# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of own covers in the sync location, beside the library file.

A name says what a file holds (`own_covers.cover_file_name()`), so a file never
changes and needs no revision. A store handles only names of that form."""

from __future__ import annotations

import json
import os
import secrets
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol, cast
from urllib.parse import quote, urlencode

from core.sync_errors import (
    FOLDER_UNAVAILABLE,
    STALE_TEMPORARY_SECONDS,
    SyncError,
    folder_errors,
)
from core.messages import msg
from core.own_covers import is_cover_file_name

COVERS_FOLDER = "wlib-covers"
_TEMPORARY = ".tmp."
DROPBOX_COVERS = "/" + COVERS_FOLDER
# The app data folder of Google Drive is flat, so the names say what they are.
DRIVE_PREFIX = "wlib-cover-"
DRIVE_FILES = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
# Google takes larger files only as a resumable upload.
DRIVE_MULTIPART_MAX = 5_000_000
# A cover can have 20 MiB, and Python counts the time for a whole upload.
SLOW_BYTES_PER_SECOND = 32 * 1024


@dataclass(frozen=True)
class StoredCover:
    size: int
    # When the file was written (seconds since 1970).
    modified: float


class DropboxRequests(Protocol):
    """`library_sync.DropboxLocation`: signs the requests and explains errors."""

    def request(
        self,
        endpoint: str,
        *,
        arguments: Mapping[str, object] | None = None,
        data: bytes | None = None,
        limit: int | None = None,
        timeout: float = 60,
    ) -> tuple[bytes, str]: ...


class DriveRequests(Protocol):
    """`library_sync.GoogleDriveLocation`, in the same way."""

    def request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
        file_request: bool = False,
        limit: int | None = None,
        timeout: float = 60,
    ) -> tuple[bytes, str]: ...


class CoverStore(Protocol):
    """Every method can raise `SyncError`."""

    def list(self) -> dict[str, StoredCover]: ...

    def get(self, name: str, limit: int) -> bytes | None:
        """The content, at most `limit` + 1 bytes; None when it is not there."""
        ...

    def put(self, name: str, data: bytes) -> None: ...

    def delete(self, name: str) -> None:
        """No error when it is already gone."""
        ...


def checked_name(name: str) -> str:
    if not is_cover_file_name(name):
        raise ValueError("Not the name of a cover file")  # i18n-ignore: never shown
    return name


class FolderCoverStore:
    def __init__(self, folder: str) -> None:
        self._sync_folder: Path = Path(os.path.expanduser(folder))
        self._folder: Path = self._sync_folder / COVERS_FOLDER

    def _check_sync_folder(self) -> None:
        if not self._sync_folder.is_dir():
            raise SyncError(FOLDER_UNAVAILABLE, "location_unavailable")

    def list(self) -> dict[str, StoredCover]:
        with folder_errors():
            self._check_sync_folder()
            found: dict[str, StoredCover] = {}
            try:
                entries = list(os.scandir(self._folder))
            except FileNotFoundError:
                return found
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                if is_cover_file_name(entry.name):
                    found[entry.name] = StoredCover(info.st_size, info.st_mtime)
                elif (
                    is_cover_file_name(entry.name.partition(_TEMPORARY)[0])
                    and info.st_mtime < time.time() - STALE_TEMPORARY_SECONDS
                ):
                    # Left by a wLib that was stopped while it wrote. A younger
                    # one can belong to another computer that writes right now.
                    _remove_quietly(entry.path)
            return found

    def get(self, name: str, limit: int) -> bytes | None:
        path = self._folder / checked_name(name)
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        with folder_errors():
            self._check_sync_folder()
            try:
                # Windows has no O_NOFOLLOW, and a link there is rare enough.
                if path.is_symlink():
                    return None
                with os.fdopen(os.open(path, flags), "rb") as source:
                    if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                        return None
                    return source.read(limit + 1)
            except (FileNotFoundError, PermissionError):
                # A cloud program can hold a file that it still writes.
                return None

    def put(self, name: str, data: bytes) -> None:
        path = self._folder / checked_name(name)
        with folder_errors():
            self._check_sync_folder()
            self._folder.mkdir(exist_ok=True)
            temporary = path.with_name(f"{name}{_TEMPORARY}{secrets.token_hex(4)}")
            try:
                with temporary.open("xb") as target:
                    _ = target.write(data)
                    target.flush()
                    os.fsync(target.fileno())
                os.replace(temporary, path)
            finally:
                _remove_quietly(temporary)

    def delete(self, name: str) -> None:
        with folder_errors():
            self._check_sync_folder()
            (self._folder / checked_name(name)).unlink(missing_ok=True)


def _remove_quietly(path: str | Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _upload_time(data: bytes) -> float:
    return 60 + len(data) / SLOW_BYTES_PER_SECOND


def _answer(data: bytes) -> dict[str, object]:
    try:
        value = cast(object, json.loads(data))
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise SyncError(
            msg("sync.message.server_or_sync_file_returned_invalid"), "invalid_answer"
        )
    return cast(dict[str, object], value)


def _entries(answer: Mapping[str, object], key: str) -> list[dict[str, object]]:
    found = answer.get(key)
    return [
        cast(dict[str, object], entry)
        for entry in (cast(list[object], found) if isinstance(found, list) else [])
        if isinstance(entry, dict)
    ]


def _stored(size: object, modified: object) -> StoredCover | None:
    try:
        return StoredCover(
            int(str(size)), datetime.fromisoformat(str(modified)).timestamp()
        )
    except ValueError:
        return None


class DropboxCoverStore:
    def __init__(self, dropbox: DropboxRequests) -> None:
        self._dropbox: DropboxRequests = dropbox

    def _path(self, name: str) -> str:
        return f"{DROPBOX_COVERS}/{checked_name(name)}"

    def list(self) -> dict[str, StoredCover]:
        found: dict[str, StoredCover] = {}
        data, _ = self._dropbox.request(
            "files/list_folder", arguments={"path": DROPBOX_COVERS, "limit": 2000}
        )
        while data != b"null":  # No folder yet: nobody uploaded a cover.
            page = _answer(data)
            for entry in _entries(page, "entries"):
                name = str(entry.get("name") or "")
                stored = _stored(entry.get("size"), entry.get("server_modified"))
                if (
                    entry.get(".tag") == "file"
                    and is_cover_file_name(name)
                    and stored is not None
                ):
                    found[name] = stored
            if page.get("has_more") is not True:
                break
            data, _ = self._dropbox.request(
                "files/list_folder/continue",
                arguments={"cursor": str(page.get("cursor") or "")},
            )
        return found

    def get(self, name: str, limit: int) -> bytes | None:
        try:
            return self._dropbox.request(
                "files/download", arguments={"path": self._path(name)}, limit=limit
            )[0]
        except SyncError as exc:
            if exc.error_code == "sync_conflict":  # Deleted after the listing.
                return None
            raise

    def put(self, name: str, data: bytes) -> None:
        try:
            _ = self._dropbox.request(
                "files/upload",
                arguments={
                    "path": self._path(name),
                    "mode": "overwrite",
                    "autorename": False,
                    "mute": True,
                },
                data=data,
                timeout=_upload_time(data),
            )
        except SyncError as exc:
            if exc.error_code == "sync_conflict":
                raise SyncError(
                    msg("sync.message.dropbox_refused_upload"), "dropbox_request_failed"
                ) from exc
            raise

    def delete(self, name: str) -> None:
        _ = self._dropbox.request(
            "files/delete_v2", arguments={"path": self._path(name)}
        )


class DriveCoverStore:
    """Two computers can make the same name twice. Both files hold the same picture,
    so each of them is right, and a deletion removes them all."""

    def __init__(self, drive: DriveRequests) -> None:
        self._drive: DriveRequests = drive
        # The files of each name, from the last listing.
        self._ids: dict[str, list[str]] = {}

    def list(self) -> dict[str, StoredCover]:
        found: dict[str, StoredCover] = {}
        self._ids = {}
        token = ""
        while True:
            # Only wLib's own files are in this folder. The search by the start of
            # a name splits names into words, so the names are checked here.
            parameters = {
                "spaces": "appDataFolder",
                "q": "trashed=false",
                "orderBy": "createdTime",
                "pageSize": "1000",
                "fields": "nextPageToken,files(id,name,size,modifiedTime)",
            }
            if token:
                parameters["pageToken"] = token
            page = _answer(
                self._drive.request("GET", f"{DRIVE_FILES}?{urlencode(parameters)}")[0]
            )
            for entry in _entries(page, "files"):
                full_name, file_id = str(entry.get("name") or ""), entry.get("id")
                name = full_name.removeprefix(DRIVE_PREFIX)
                stored = _stored(entry.get("size"), entry.get("modifiedTime"))
                if (
                    name != full_name
                    and is_cover_file_name(name)
                    and stored is not None
                    and isinstance(file_id, str)
                ):
                    self._ids.setdefault(name, []).append(file_id)
                    _ = found.setdefault(name, stored)
            token = str(page.get("nextPageToken") or "")
            if not token:
                return found

    def get(self, name: str, limit: int) -> bytes | None:
        ids = self._ids.get(checked_name(name))
        if not ids:
            return None
        try:
            return self._drive.request(
                "GET",
                f"{DRIVE_FILES}/{quote(ids[0], safe='')}?alt=media",
                file_request=True,
                limit=limit,
            )[0]
        except SyncError as exc:
            if exc.error_code == "sync_conflict":  # Deleted after the listing.
                return None
            raise

    def put(self, name: str, data: bytes) -> None:
        metadata = json.dumps(
            {"name": DRIVE_PREFIX + checked_name(name), "parents": ["appDataFolder"]}
        ).encode("utf-8")
        answer = (
            self._send_together(metadata, data)
            if len(data) + len(metadata) + 1024 <= DRIVE_MULTIPART_MAX
            else self._send_large(metadata, data)
        )
        file_id = str(_answer(answer).get("id") or "")
        if not file_id:
            raise SyncError(
                msg("sync.message.google_drive_returned_no_upload_revision"),
                "gdrive_request_failed",
            )
        # Damaged files of this name go only now, when the whole one is there.
        for old in self._ids.get(name, []):
            self._remove(old)
        self._ids[name] = [file_id]

    def _send_together(self, metadata: bytes, data: bytes) -> bytes:
        boundary = secrets.token_hex(16)
        body = b"".join(
            (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode(),  # i18n-ignore: for the service
                metadata,
                f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n".encode(),  # i18n-ignore: for the service
                data,
                f"\r\n--{boundary}--".encode(),
            )
        )
        return self._drive.request(
            "POST",
            f"{DRIVE_UPLOAD}?uploadType=multipart&fields=id",
            data=body,
            content_type=f"multipart/related; boundary={boundary}",  # i18n-ignore: for the service
            timeout=_upload_time(data),
        )[0]

    def _send_large(self, metadata: bytes, data: bytes) -> bytes:
        _, address = self._drive.request(
            "POST",
            f"{DRIVE_UPLOAD}?uploadType=resumable&fields=id",
            data=metadata,
            content_type="application/json; charset=UTF-8",  # i18n-ignore: for the service
        )
        # The access token goes along, so only to Google's upload address.
        if not address.startswith(DRIVE_UPLOAD + "?"):
            raise SyncError(
                msg("sync.message.google_drive_rejected_request"),
                "gdrive_request_failed",
            )
        return self._drive.request(
            "PUT",
            address,
            data=data,
            content_type="application/octet-stream",
            timeout=_upload_time(data),
        )[0]

    def delete(self, name: str) -> None:
        for file_id in self._ids.pop(checked_name(name), []):
            self._remove(file_id)

    def _remove(self, file_id: str) -> None:
        try:
            _ = self._drive.request(
                "DELETE", f"{DRIVE_FILES}/{quote(file_id, safe='')}", file_request=True
            )
        except SyncError as exc:
            if exc.error_code != "sync_conflict":  # That is: already gone.
                raise
