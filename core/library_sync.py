# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import datetime, timedelta, UTC
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol, cast, final

from core import database, own_covers
from core.library_backup import (
    ENCRYPTED_FORMAT,
    SYNC_SECTIONS,
    BackupValidationError,
    apply_library_backup,
    build_sync_backup,
    combine_from_backup,
    decrypt_library_backup,
    derive_backup_key,
    encrypt_library_backup,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_CONFIG,
    SECTION_LAUNCH_TARGETS,
    encrypted_backup_salt,
    list_sync_snapshots,
    load_library_backup,
    sync_snapshot_path,
    validate_library_backup,
)
from core.cover_store import (
    CoverStore,
    DriveCoverStore,
    DropboxCoverStore,
    FolderCoverStore,
)
from core.cover_sync import Connection, CoverSync
from core.messages import msg, read_message, record_text
from core.sync_errors import (
    FOLDER_UNAVAILABLE,
    STALE_TEMPORARY_SECONDS,
    SyncError,
    folder_errors,
)

SYNC_FILENAME = "wlib-library.json"
RESTORE_SECTIONS = (
    *SYNC_SECTIONS,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_CONFIG,
    SECTION_LAUNCH_TARGETS,
)
DROPBOX_APP_KEY = "l5ybaj3u18tq492"
DROPBOX_REDIRECT_URI = "http://127.0.0.1:8183/dropbox/callback"
# App-folder tokens already root paths at /Apps/wLib.
DROPBOX_PATH = "/wlib-library.json"
DROPBOX_SCOPES = "files.content.read files.content.write files.metadata.read account_info.read"  # i18n-ignore: names of the service
DROPBOX_TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"
# Desktop client IDs are public. The matching secret is not; see _gdrive_client_secret.
GDRIVE_CLIENT_ID = (
    "176038770966-nglo31o6lcqd3l31klmvrbl4fisoo3na.apps.googleusercontent.com"
)
GDRIVE_REDIRECT_URI = "http://127.0.0.1:8183/gdrive/callback"
GDRIVE_SCOPE = "https://www.googleapis.com/auth/drive.appdata"
GDRIVE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GDRIVE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GDRIVE_API = "https://www.googleapis.com/drive/v3/"
GDRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/"
# Pages of revisions.list (1000 each) read to check an upload.
GDRIVE_REVISION_PAGES = 5
# Seconds to wait for a provider. A file upload or download gets longer: a
# large library can take more than the short timeout, and a timeout after an
# upload that worked leaves this device unsure what the remote file is.
REQUEST_TIMEOUT = 8
FILE_TRANSFER_TIMEOUT = 60
CALLBACK_UNAVAILABLE = msg("sync.message.local_callback_server_on_port_8183")
# A Drive upload replaced another device's upload and could not restore it.
GDRIVE_RESTORE_FAILED = "gdrive_restore_failed"
# Runs that try to put back a replaced Drive upload before sync goes on without it.
RESTORE_ATTEMPTS = 5
# Errors that only delay a restore (see `_restore_replaced`); they use up no attempt.
RESTORE_WAIT_ERRORS = frozenset(
    {"location_unavailable", "rate_limited", "gdrive_auth_failed"}
)
STALE_CHOICE_ERROR = msg("sync.message.sync_file_changed_before_choice_applied")
# The locations that can hold the pictures of own covers.
COVER_LOCATIONS = frozenset({"folder", "dropbox", "gdrive"})
# How long the question about own covers waits for the sizes of files that are
# only a path, which can be on a network drive that is gone.
COVER_SIZE_WAIT_SECONDS = 3.0
# How often the watcher checks the sync file for changes from other devices.
FULL_SYNC_INTERVAL = 300.0
FULL_SYNC_RETRY_MAX = 1800.0
# Errors a timed retry cannot fix. A broken sync file is not one: a cloud
# client can deliver it half-written, then finish it, so it retries with the
# normal backoff.
NO_RETRY_ERRORS = frozenset(
    {
        "dropbox_auth_failed",
        "gdrive_auth_failed",
        "sync_off",
        "invalid_sync_choice",
        "dropbox_full",
        "gdrive_full",
    }
)


def _retry_after(exc: urllib.error.HTTPError) -> float:
    try:
        return max(0.0, float(str(exc.headers.get("Retry-After") or "")))
    except (TypeError, ValueError):
        return 0.0


def _rate_limited(provider: str, exc: urllib.error.HTTPError) -> SyncError:
    return SyncError(
        msg("sync.message.limiting_requests", provider=provider),
        "rate_limited",
        _retry_after(exc) or 60.0,
    )


class DriveRestoreFailed(SyncError):
    """This upload replaced another device's Drive upload and could not put it back.

    The replaced revision stays marked "keep forever", so the next run can put
    it back. `error_code` is the cause's when sign-in or rate limits stopped
    the restore, so the user sees the real problem.
    """

    def __init__(
        self, cause: SyncError, replaced_revision: str, own_checksum: str
    ) -> None:
        if cause.error_code in ("rate_limited", "gdrive_auth_failed"):
            message, code = str(cause), cause.error_code
        else:
            message = msg("sync.message.upload_replaced_another_devices_google_drive")
            code = GDRIVE_RESTORE_FAILED
        super().__init__(message, code, cause.retry_after)
        self.replaced_revision: str = replaced_revision
        self.own_checksum: str = own_checksum


class SyncConflict(SyncError):
    def __init__(self) -> None:
        super().__init__(
            msg("sync.message.sync_file_changed_during_sync"), "sync_conflict"
        )


class SyncLocation(Protocol):
    def revision(self) -> str | None: ...
    def read(self) -> tuple[bytes, str]: ...
    def write(self, data: bytes, expected_revision: str | None) -> str: ...


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def timestamp(value: str) -> float:
    if not value:
        return 0
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Missing timezone")  # i18n-ignore: never shown
        return parsed.timestamp()
    except ValueError as exc:
        raise SyncError(
            msg("sync.message.sync_file_has_invalid_change_time"), "invalid_sync_file"
        ) from exc


def _folder_revision(stat: os.stat_result) -> str:
    # mtime ticks coarsely (ms on Linux); the inode changes on every os.replace.
    return f"{stat.st_ino}:{stat.st_mtime_ns}:{stat.st_size}"


try:
    import fcntl as _fcntl_module
except ImportError:  # Windows has no fcntl; threads still serialize below.
    _fcntl_module = None


_folder_write_locks: dict[str, threading.Lock] = {}
_folder_write_locks_guard = threading.Lock()


def _folder_write_lock(folder: Path) -> threading.Lock:
    key = str(folder)
    with _folder_write_locks_guard:
        existing = _folder_write_locks.get(key)
        if existing is None:
            existing = threading.Lock()
            _folder_write_locks[key] = existing
        return existing


class FolderLocation:
    def __init__(self, folder: str) -> None:
        self.folder: Path = Path(os.path.expanduser(folder))
        self.path: Path = self.folder / SYNC_FILENAME

    def available(self) -> bool:
        try:
            return self.folder.is_dir()
        except OSError:
            return False

    def _check_folder(self) -> None:
        with folder_errors():
            if not self.folder.is_dir():
                raise SyncError(FOLDER_UNAVAILABLE, "location_unavailable")

    def revision(self) -> str | None:
        with folder_errors():
            self._check_folder()
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                return None
            return _folder_revision(stat)

    def read(self) -> tuple[bytes, str]:
        with folder_errors():
            self._check_folder()
            try:
                with self.path.open("rb") as source:
                    stat = os.fstat(source.fileno())
                    data = source.read()
            except FileNotFoundError as exc:
                # Deleted between revision() and read(): retry as a conflict so
                # the next attempt sees revision None and pushes.
                raise SyncConflict() from exc
            revision = _folder_revision(stat)
            if self.revision() != revision:
                raise SyncConflict()
            return data, revision

    def write(self, data: bytes, expected_revision: str | None) -> str:
        with folder_errors():
            self._check_folder()
            self._remove_stale_temporaries()
            # Serialize writers for one folder: the revision check below is
            # only meaningful if no other writer can slip in before os.replace.
            with _folder_write_lock(self.folder):
                return self._write_exclusive(data, expected_revision)

    def _remove_stale_temporaries(self) -> None:
        """Delete temporary files a writer killed mid-write left behind.

        They sit in the user's synced folder, so a cloud client would upload
        them. Only files older than an hour go: another machine may be
        writing one right now.
        """
        cutoff = time.time() - STALE_TEMPORARY_SECONDS
        try:
            candidates = list(self.folder.glob(f"{SYNC_FILENAME}.tmp.*"))
        except OSError:
            return
        for candidate in candidates:
            try:
                if candidate.is_file() and candidate.stat().st_mtime < cutoff:
                    candidate.unlink()
            except OSError:
                pass

    def _write_exclusive(self, data: bytes, expected_revision: str | None) -> str:
        # The threading lock above only covers this process. A second wLib
        # process (or a manual edit) uses the same folder, so hold an
        # advisory lock file while checking and replacing.
        if _fcntl_module is None:
            return self._write_file(data, expected_revision)
        lock_path = self.path.with_name(SYNC_FILENAME + ".lock")
        with open(lock_path, "a+b") as guard:
            try:
                _fcntl_module.flock(guard.fileno(), _fcntl_module.LOCK_EX)
            except OSError:
                # Some FUSE/network filesystems do not support flock; keep the
                # in-process serialization rather than failing every write.
                return self._write_file(data, expected_revision)
            try:
                return self._write_file(data, expected_revision)
            finally:
                _fcntl_module.flock(guard.fileno(), _fcntl_module.LOCK_UN)

    def _write_file(self, data: bytes, expected_revision: str | None) -> str:
        if self.revision() != expected_revision:
            raise SyncConflict()
        # Unique per writer: concurrent writers must never share (and delete)
        # each other's temporary file.
        suffix = f"{os.getpid()}.{threading.get_ident():x}.{secrets.token_hex(4)}"
        temporary = self.path.with_name(f"{SYNC_FILENAME}.tmp.{suffix}")
        try:
            with temporary.open("wb") as target:
                _ = target.write(data)
                target.flush()
                os.fsync(target.fileno())
                written = os.fstat(target.fileno())
            if self.revision() != expected_revision:
                raise SyncConflict()
            if expected_revision is not None:
                try:
                    _ = shutil.copy2(
                        self.path, self.path.with_name(SYNC_FILENAME + ".bak")
                    )
                except FileNotFoundError as exc:
                    # Deleted after the revision check (a cloud client or the
                    # user): re-evaluate as a conflict instead of failing the
                    # whole sync. A vanished folder surfaces from revision().
                    raise SyncConflict() from exc
            if self.revision() != expected_revision:
                raise SyncConflict()
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        # Report the revision of the content this writer installed. A program
        # that does not take the advisory lock (a cloud client, an editor) can
        # replace the file right after the rename; re-statting the path would
        # then record that writer's revision as synced and this machine would
        # never read the replacement.
        return _folder_revision(written)


def _json_object(data: bytes) -> dict[str, object]:
    try:
        value = cast(object, json.loads(data))
        if not isinstance(value, dict):
            raise ValueError("Expected object")  # i18n-ignore: never shown
        return cast(dict[str, object], value)
    except (ValueError, UnicodeError) as exc:
        raise SyncError(
            msg("sync.message.server_or_sync_file_returned_invalid"),
            "invalid_sync_file",
        ) from exc


def _gdrive_client_secret() -> str:
    secret = os.environ.get("WLIB_GDRIVE_CLIENT_SECRET", "")
    if secret:
        return secret
    try:
        # Written by the build scripts and gitignored. It must stay a plain import
        # statement: PyInstaller only bundles modules it finds that way.
        from core import _gdrive_secret  # pyright: ignore[reportMissingModuleSource]
    except ImportError:
        return ""
    return _gdrive_secret.CLIENT_SECRET


def _pkce() -> tuple[str, str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge, secrets.token_urlsafe(32)


def _form_post(url: str, parameters: Mapping[str, str]) -> bytes:
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(parameters).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with cast(
        HTTPResponse,
        urllib.request.urlopen(
            request, context=ssl.create_default_context(), timeout=8
        ),
    ) as response:
        return response.read()


def _token_request(
    url: str, parameters: Mapping[str, str], provider: str, error_code: str
) -> dict[str, object]:
    try:
        return _json_object(_form_post(url, parameters))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise _rate_limited(provider, exc) from exc
        if exc.code >= 500:
            raise SyncError(
                msg(
                    "sync.message.unavailable_wlib_will_try_again_later",
                    provider=provider,
                )
            ) from exc
        # 400/401: the grant was refused or revoked; only a new sign-in helps.
        raise SyncError(
            msg("sync.message.sign_in_could_not_completed", provider=provider),
            error_code,
        ) from exc
    except (OSError, urllib.error.URLError) as exc:
        # Offline or a timeout: the sign-in may still be fine.
        raise SyncError(
            msg("sync.message.could_not_reached", provider=provider)
        ) from exc
    except SyncError as exc:
        # A non-JSON reply (an HTML page from a captive portal or proxy) says
        # nothing about the sign-in.
        raise SyncError(
            msg("sync.message.sent_unexpected_reply", provider=provider)
        ) from exc


class _OAuthLocation:
    provider: str = ""
    auth_error: str = ""
    _refresh_token: str
    _access_token: str
    _expires_at: float

    def __init__(self, refresh_token: str) -> None:
        self._refresh_token = refresh_token
        self._access_token = ""
        self._expires_at = 0.0

    def accept_token(self, payload: Mapping[str, object]) -> None:
        self._access_token = str(payload.get("access_token") or "")
        try:
            self._expires_at = (
                time.monotonic() + float(str(payload.get("expires_in", 3600))) - 30
            )
        except ValueError as exc:
            raise SyncError(
                msg(
                    "sync.message.returned_invalid_token_response",
                    provider=self.provider,
                ),
                self.auth_error,
            ) from exc
        if not self._access_token:
            raise SyncError(
                msg("sync.message.returned_no_access_token", provider=self.provider),
                self.auth_error,
            )


@final
class DropboxLocation(_OAuthLocation):
    provider: str = "Dropbox"
    auth_error: str = "dropbox_auth_failed"

    def _refresh(self) -> None:
        self.accept_token(
            _token_request(
                DROPBOX_TOKEN_URL,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token,
                    "client_id": DROPBOX_APP_KEY,
                },
                self.provider,
                self.auth_error,
            )
        )

    def request(
        self,
        endpoint: str,
        *,
        arguments: Mapping[str, object] | None = None,
        data: bytes | None = None,
        limit: int | None = None,
        timeout: float = FILE_TRANSFER_TIMEOUT,
    ) -> tuple[bytes, str]:
        """The answer and its metadata; `b"null"` for a path that is not there,
        where that is no error. Reads at most `limit` + 1 bytes of a file, and
        `timeout` counts for file uploads and downloads."""
        for attempt in range(2):
            if not self._access_token or time.monotonic() >= self._expires_at:
                self._refresh()
            content = endpoint in ("files/download", "files/upload")
            base = (
                "https://content.dropboxapi.com/2/"
                if content
                else "https://api.dropboxapi.com/2/"
            )
            headers = {
                "Authorization": f"Bearer {self._access_token}"  # i18n-ignore: for the service
            }
            if content:
                headers["Dropbox-API-Arg"] = json.dumps(
                    arguments or {}, ensure_ascii=True
                )
                if data is not None:
                    headers["Content-Type"] = "application/octet-stream"
                body = data
            else:
                headers["Content-Type"] = "application/json"
                body = json.dumps(arguments).encode("utf-8")
            request = urllib.request.Request(
                base + endpoint, data=body, headers=headers, method="POST"
            )
            try:
                with cast(
                    HTTPResponse,
                    urllib.request.urlopen(
                        request,
                        context=ssl.create_default_context(),
                        timeout=timeout if content else REQUEST_TIMEOUT,
                    ),
                ) as response:
                    content_read = (
                        response.read() if limit is None else response.read(limit + 1)
                    )
                    return content_read, str(
                        response.headers.get("Dropbox-API-Result", "")
                    )
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    if attempt == 0:
                        self._access_token = ""
                        continue
                    # The refresh itself was rejected: the grant is gone, so a
                    # generic request error would mislead. Report auth failure.
                    raise SyncError(
                        msg("sync.message.sign_in_expired", provider=self.provider),
                        self.auth_error,
                    ) from exc
                if exc.code == 429 or exc.code == 503:
                    raise _rate_limited(self.provider, exc) from exc
                if exc.code >= 500:
                    raise SyncError(msg("sync.message.dropbox_unavailable")) from exc
                if exc.code == 409:
                    try:
                        error = _json_object(exc.read())
                    except SyncError:
                        error = {}
                    summary = str(error.get("error_summary", ""))
                    if "insufficient_space" in summary:
                        raise SyncError(
                            msg("sync.message.dropbox_full"),
                            "dropbox_full",
                        ) from exc
                    if endpoint == "files/upload":
                        if "conflict" in summary or not summary:
                            raise SyncConflict() from exc
                        raise SyncError(
                            msg("sync.message.dropbox_refused_upload"),
                            "dropbox_request_failed",
                        ) from exc
                    if (
                        endpoint == "files/delete_v2"
                        and summary.startswith("path_lookup/not_found")
                    ) or (
                        endpoint == "files/list_folder"
                        and summary.startswith("path/not_found")
                    ):
                        return b"null", ""
                    if summary.startswith("path/not_found"):
                        if endpoint == "files/get_metadata":
                            return b"null", ""
                        if endpoint == "files/download":
                            # Deleted between revision() and read(): retry so
                            # the next attempt sees a missing file and pushes.
                            raise SyncConflict() from exc
                raise SyncError(
                    msg("sync.message.dropbox_rejected_request"),
                    "dropbox_request_failed",
                ) from exc
            except (OSError, urllib.error.URLError) as exc:
                raise SyncError(msg("sync.message.dropbox_could_not_reached")) from exc
        raise SyncError(
            msg("sync.message.dropbox_sign_in_expired"), "dropbox_auth_failed"
        )

    def revision(self) -> str | None:
        data, _ = self.request("files/get_metadata", arguments={"path": DROPBOX_PATH})
        if data == b"null":
            return None
        revision = str(_json_object(data).get("rev") or "")
        if not revision:
            raise SyncError(
                msg("sync.message.dropbox_returned_no_file_revision"),
                "dropbox_request_failed",
            )
        return revision

    def read(self) -> tuple[bytes, str]:
        data, metadata = self.request(
            "files/download", arguments={"path": DROPBOX_PATH}
        )
        revision = str(_json_object(metadata.encode("utf-8")).get("rev") or "")
        if not revision:
            raise SyncError(
                msg("sync.message.dropbox_returned_no_file_revision"),
                "dropbox_request_failed",
            )
        return data, revision

    def write(self, data: bytes, expected_revision: str | None) -> str:
        mode: object = (
            {".tag": "update", "update": expected_revision}
            if expected_revision
            else "add"
        )
        result, _ = self.request(
            "files/upload",
            arguments={
                "path": DROPBOX_PATH,
                "mode": mode,
                "autorename": False,
                "strict_conflict": True,
                "mute": True,
            },
            data=data,
        )
        revision = str(_json_object(result).get("rev") or "")
        if not revision:
            raise SyncError(
                msg("sync.message.dropbox_returned_no_upload_revision"),
                "dropbox_request_failed",
            )
        return revision

    def account_name(self) -> str:
        data, _ = self.request("users/get_current_account")
        account = _json_object(data)
        name = account.get("name")
        display = (
            str(cast(dict[str, object], name).get("display_name") or "Dropbox")
            if isinstance(name, dict)
            else "Dropbox"
        )
        # Display names repeat across people; the email tells accounts apart,
        # which signing in again relies on to keep the sync state.
        email = str(account.get("email") or "")
        return f"{display} ({email})" if email else display

    def revoke(self) -> None:
        _ = self.request("auth/token/revoke")


@final
class GoogleDriveLocation(_OAuthLocation):
    provider: str = "Google"
    auth_error: str = "gdrive_auth_failed"

    def __init__(self, refresh_token: str) -> None:
        super().__init__(refresh_token)
        self._file_id: str = ""

    def _refresh(self) -> None:
        self.accept_token(
            _token_request(
                GDRIVE_TOKEN_URL,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": self._refresh_token,
                    "client_id": GDRIVE_CLIENT_ID,
                    "client_secret": _gdrive_client_secret(),
                },
                self.provider,
                self.auth_error,
            )
        )

    def _request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
        file_request: bool = False,
    ) -> bytes:
        return self.request(
            method,
            url,
            data=data,
            content_type=content_type,
            file_request=file_request,
        )[0]

    def request(
        self,
        method: str,
        url: str,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
        file_request: bool = False,
        limit: int | None = None,
        timeout: float = FILE_TRANSFER_TIMEOUT,
    ) -> tuple[bytes, str]:
        """The answer and its `Location` header (the address of a resumable upload).

        Reads at most `limit` + 1 bytes, and `timeout` counts for file requests."""
        for attempt in range(2):
            if not self._access_token or time.monotonic() >= self._expires_at:
                self._refresh()
            headers = {
                "Authorization": f"Bearer {self._access_token}"  # i18n-ignore: for the service
            }
            if data is not None:
                headers["Content-Type"] = content_type
            request = urllib.request.Request(
                url, data=data, headers=headers, method=method
            )
            try:
                with cast(
                    HTTPResponse,
                    urllib.request.urlopen(
                        request,
                        context=ssl.create_default_context(),
                        timeout=(
                            timeout
                            if file_request or url.startswith(GDRIVE_UPLOAD)
                            else REQUEST_TIMEOUT
                        ),
                    ),
                ) as response:
                    content_read = (
                        response.read() if limit is None else response.read(limit + 1)
                    )
                    return content_read, str(response.headers.get("Location", ""))
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    if attempt == 0:
                        self._access_token = ""
                        continue
                    # The refresh itself was rejected: the grant is gone, so a
                    # generic request error would mislead. Report auth failure.
                    raise SyncError(
                        msg("sync.message.sign_in_expired", provider=self.provider),
                        self.auth_error,
                    ) from exc
                if exc.code == 404 and file_request:
                    # The resolved file was deleted before download/upload:
                    # retry so the next attempt re-resolves it.
                    raise SyncConflict() from exc
                if exc.code == 429:
                    raise _rate_limited("Google Drive", exc) from exc
                if exc.code >= 500:
                    raise SyncError(
                        msg("sync.message.google_drive_unavailable")
                    ) from exc
                if exc.code == 403:
                    try:
                        reason = exc.read().decode("utf-8", "replace")
                    except OSError:
                        reason = ""
                    if "storageQuotaExceeded" in reason:
                        raise SyncError(
                            msg("sync.message.google_drive_full"),
                            "gdrive_full",
                        ) from exc
                    if "RateLimitExceeded" in reason or "rateLimitExceeded" in reason:
                        raise _rate_limited("Google Drive", exc) from exc
                raise SyncError(
                    msg("sync.message.google_drive_rejected_request"),
                    "gdrive_request_failed",
                ) from exc
            except (OSError, urllib.error.URLError) as exc:
                raise SyncError(
                    msg("sync.message.google_drive_could_not_reached")
                ) from exc
        raise SyncError(
            msg("sync.message.google_sign_in_expired"), "gdrive_auth_failed"
        )

    def _lookup(self) -> tuple[str, str] | None:
        # Earliest-created wins so every machine agrees if duplicates exist. The
        # revision is the content checksum: Drive's `version` keeps rising after an
        # upload, so a value read from the upload response is already stale.
        query = urllib.parse.urlencode(
            {
                "spaces": "appDataFolder",
                "q": f"name='{SYNC_FILENAME}' and trashed=false",  # i18n-ignore: for the service
                "orderBy": "createdTime",
                "pageSize": "1",
                "fields": "files(id,md5Checksum)",
            }
        )
        files = _json_object(self._request("GET", GDRIVE_API + "files?" + query)).get(
            "files"
        )
        if not isinstance(files, list) or not files:
            self._file_id = ""
            return None
        first = cast(list[object], files)[0]
        item = cast(dict[str, object], first) if isinstance(first, dict) else {}
        file_id, checksum = (
            str(item.get("id") or ""),
            str(item.get("md5Checksum") or ""),
        )
        if not file_id or not checksum:
            raise SyncError(
                msg("sync.message.google_drive_returned_no_file_revision"),
                "gdrive_request_failed",
            )
        self._file_id = file_id
        return file_id, checksum

    def revision(self) -> str | None:
        found = self._lookup()
        return found[1] if found else None

    def read(self) -> tuple[bytes, str]:
        found = self._lookup()
        if found is None:
            raise SyncConflict()
        file_id, checksum = found
        data = self._request(
            "GET",
            GDRIVE_API + "files/" + urllib.parse.quote(file_id) + "?alt=media",
            file_request=True,
        )
        return data, checksum

    def _update_content(self, file_id: str, data: bytes) -> dict[str, object]:
        return _json_object(
            self._request(
                "PATCH",
                GDRIVE_UPLOAD
                + "files/"
                + urllib.parse.quote(file_id)
                + "?uploadType=media&fields=md5Checksum,headRevisionId",
                data=data,
                file_request=True,
            )
        )

    def _revisions(self, file_id: str) -> list[tuple[str, str]]:
        """(id, md5Checksum) of each content revision, oldest first."""
        found: list[tuple[str, str]] = []
        token = ""
        for _ in range(GDRIVE_REVISION_PAGES):
            parameters = {
                "pageSize": "1000",
                "fields": "nextPageToken,revisions(id,md5Checksum)",
            }
            if token:
                parameters["pageToken"] = token
            page = _json_object(
                self._request(
                    "GET",
                    GDRIVE_API
                    + "files/"
                    + urllib.parse.quote(file_id)
                    + "/revisions?"
                    + urllib.parse.urlencode(parameters),
                    file_request=True,
                )
            )
            revisions = page.get("revisions")
            for entry in (
                cast(list[object], revisions) if isinstance(revisions, list) else []
            ):
                item = cast(dict[str, object], entry) if isinstance(entry, dict) else {}
                found.append(
                    (str(item.get("id") or ""), str(item.get("md5Checksum") or ""))
                )
            token = str(page.get("nextPageToken") or "")
            if not token:
                break
        return found

    def _check_update(
        self, file_id: str, own_revision: str, checksum: str, expected: str
    ) -> None:
        """Find an upload from another device that this upload replaced.

        Drive v3 has no conditional upload (no ETag or If-Match on
        files.update), so another device can upload between the checksum
        check and this upload. Drive keeps every upload as a revision, in
        order: the revision just before this one must hold the content this
        device expected. If it holds other content, that device's upload was
        replaced. Put it back and report a conflict, so the retry reads it and
        asks the user, like a refused Dropbox upload.
        """
        if not own_revision:
            return
        try:
            revisions = self._revisions(file_id)
        except SyncConflict:
            raise
        except SyncError:
            # The upload worked; only the check failed. Keep the result, as
            # before this check existed, instead of failing every sync.
            return
        ids = [revision_id for revision_id, _ in revisions]
        if own_revision not in ids:
            # Cannot tell what came before (revision history not readable).
            return
        index = ids.index(own_revision)
        if index == 0:
            return
        previous_id, previous_checksum = revisions[index - 1]
        if not previous_checksum or previous_checksum in (expected, checksum):
            return
        if index != len(ids) - 1:
            # A third upload already followed this one. Putting the replaced
            # content back would now replace that upload instead.
            raise SyncConflict()
        try:
            # Drive serves an earlier revision's content only when that
            # revision is marked "keep forever". The mark also keeps it past
            # Drive's 30-day purge if putting it back fails.
            self._keep_revision(file_id, previous_id, True)
            replaced = self._revision_content(file_id, previous_id)
            # Another upload can land while the previous revision downloads.
            if self._head_revision(file_id) != own_revision:
                raise SyncConflict()
            _ = self._update_content(file_id, replaced)
        except SyncConflict:
            # Another upload followed; it replaces the content anyway.
            self.release_revision(previous_id)
            raise
        except SyncError as exc:
            raise DriveRestoreFailed(exc, previous_id, checksum) from exc
        # The content is the head revision again; free the mark (Drive
        # allows 200 per file).
        self.release_revision(previous_id)
        raise SyncConflict()

    def restore_replaced(self, revision_id: str, own_checksum: str) -> bool:
        """Put back a revision an earlier upload replaced; False when it is too late.

        Only while the file is still that upload (`own_checksum`). After any
        later upload, the replaced revision is released instead. A SyncError
        leaves the revision marked, so a later run can try again.
        """
        found = self._lookup()
        if found is None or found[1] != own_checksum:
            self.release_revision(revision_id)
            return False
        file_id = found[0]
        try:
            # The mark can be missing when setting it was what failed.
            self._keep_revision(file_id, revision_id, True)
            replaced = self._revision_content(file_id, revision_id)
        except SyncConflict:
            # The revision is gone; nothing is left to put back.
            return False
        # Another device can upload while the revision downloads. Putting the
        # old content back would then replace that upload instead.
        found = self._lookup()
        if found is None or found[1] != own_checksum:
            self.release_revision(revision_id)
            return False
        _ = self._update_content(file_id, replaced)
        self.release_revision(revision_id)
        return True

    def release_revision(self, revision_id: str) -> None:
        """Remove the "keep forever" mark; errors are ignored (best effort)."""
        if not self._file_id:
            return
        try:
            self._keep_revision(self._file_id, revision_id, False)
        except SyncError:
            pass

    @staticmethod
    def _revision_url(file_id: str, revision_id: str) -> str:
        return (
            GDRIVE_API
            + "files/"
            + urllib.parse.quote(file_id)
            + "/revisions/"
            + urllib.parse.quote(revision_id)
        )

    def _revision_content(self, file_id: str, revision_id: str) -> bytes:
        return self._request(
            "GET",
            self._revision_url(file_id, revision_id) + "?alt=media",
            file_request=True,
        )

    def _head_revision(self, file_id: str) -> object:
        head = _json_object(
            self._request(
                "GET",
                GDRIVE_API
                + "files/"
                + urllib.parse.quote(file_id)
                + "?fields=headRevisionId",
                file_request=True,
            )
        )
        return head.get("headRevisionId")

    def _keep_revision(self, file_id: str, revision_id: str, keep: bool) -> None:
        _ = self._request(
            "PATCH",
            self._revision_url(file_id, revision_id) + "?fields=id",
            data=json.dumps({"keepForever": keep}).encode("utf-8"),
            file_request=True,
        )

    def write(self, data: bytes, expected_revision: str | None) -> str:
        if self.revision() != expected_revision:
            raise SyncConflict()
        if self._file_id:
            file_id = self._file_id
            updated = self._update_content(file_id, data)
            checksum = str(updated.get("md5Checksum") or "")
            if not checksum:
                raise SyncError(
                    msg("sync.message.google_drive_returned_no_upload_revision"),
                    "gdrive_request_failed",
                )
            if expected_revision is not None:
                self._check_update(
                    file_id,
                    str(updated.get("headRevisionId") or ""),
                    checksum,
                    expected_revision,
                )
            return checksum
        boundary = secrets.token_hex(16)
        metadata = json.dumps(
            {"name": SYNC_FILENAME, "parents": ["appDataFolder"]}
        ).encode("utf-8")
        body = b"".join(
            (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode(),  # i18n-ignore: for the service
                metadata,
                f"\r\n--{boundary}\r\nContent-Type: application/json\r\n\r\n".encode(),  # i18n-ignore: for the service
                data,
                f"\r\n--{boundary}--".encode(),
            )
        )
        result = self._request(
            "POST",
            GDRIVE_UPLOAD + "files?uploadType=multipart&fields=md5Checksum",
            data=body,
            content_type=f"multipart/related; boundary={boundary}",  # i18n-ignore: for the service
        )
        checksum = str(_json_object(result).get("md5Checksum") or "")
        if not checksum:
            raise SyncError(
                msg("sync.message.google_drive_returned_no_upload_revision"),
                "gdrive_request_failed",
            )
        return checksum

    def account_name(self) -> str:
        query = urllib.parse.urlencode({"fields": "user(displayName,emailAddress)"})
        user = _json_object(self._request("GET", GDRIVE_API + "about?" + query)).get(
            "user"
        )
        fields = cast(dict[str, object], user) if isinstance(user, dict) else {}
        return str(
            fields.get("emailAddress") or fields.get("displayName") or "Google Drive"
        )

    def revoke(self) -> None:
        _ = _form_post(GDRIVE_REVOKE_URL, {"token": self._refresh_token})


def _save_last_error(message: str) -> None:
    """Keep the error for the next start. The record beside it holds its name and
    values, for another language; `read_message()` ignores one of an older error."""
    database.update_settings(
        {"sync_last_error": message, "sync_last_error_message": record_text(message)}
    )


class SyncManager:
    def __init__(
        self,
        location: SyncLocation | None = None,
        on_pull: Callable[[], None] | None = None,
        on_covers: Callable[[], None] | None = None,
    ) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._worker_lock: threading.Lock = threading.Lock()
        self._location_override: SyncLocation | None = location
        self._dropbox: DropboxLocation | None = None
        self._gdrive: GoogleDriveLocation | None = None
        self._on_pull: Callable[[], None] | None = on_pull
        self._state: str = "idle"
        self._error_code: str = ""
        self._signin_error_message: str = ""
        self.server_available: bool = False
        self._remote_encrypted: bool = False
        # Remote revision a first-connection run read, and the pending
        # needs_choice/needs_passphrase result it left for that revision.
        self._first_revision: str | None = None
        self._first_pending: tuple[str, str] | None = None
        # (revision, modified_at) of a remote file a push-only run read and
        # left for a full sync to apply.
        self._newer_remote: tuple[str, str] | None = None
        # Remote revision of a later sync that needs the user to choose a
        # library, and why ("conflict": both sides changed; "removal": the
        # sync file would remove most of this library).
        self._choice_revision: str | None = None
        self._choice_reason: str = ""
        # Remote revision of the last first-connection run that asked the
        # user to choose a library.
        self._first_choice_revision: str | None = None
        # (state, PKCE verifier, expiry, provider)
        self._pending: tuple[str, str, float, str] | None = None
        self._stop: threading.Event = threading.Event()
        self._worker: threading.Thread | None = None
        self._timer: threading.Thread | None = None
        # time.monotonic() after which the watcher starts a full sync, so
        # changes from other devices arrive and a failed run is retried.
        self._next_full_run: float = 0.0
        self._failures: int = 0
        self.covers: CoverSync = CoverSync(
            self._cover_connection, self._cover_store, on_covers, self._stop
        )

    def _setting(self, key: str) -> str:
        return database.get_setting("sync_" + key) or ""

    def _gdrive_unavailable(self) -> str:
        if not GDRIVE_CLIENT_ID or not _gdrive_client_secret():
            return msg("sync.message.build_of_wlib_has_no_google")
        return "" if self.server_available else CALLBACK_UNAVAILABLE

    def status(self) -> dict[str, object]:
        location = self._setting("location")
        enabled = bool(location)
        gdrive_reason = self._gdrive_unavailable()
        error = read_message(
            self._setting("last_error"), self._setting("last_error_message")
        )
        pending = self._pending
        # An expired sign-in can no longer complete, so it is not "connecting".
        connecting = pending is not None and time.monotonic() <= pending[2]
        paused = enabled and self.paused()
        if not enabled:
            state = "off"
        elif paused and self._state != "syncing":
            # A run that started before the pause still reports "syncing".
            state = "paused"
        elif self._state != "idle":
            state = self._state
        else:
            state = "error" if error else "idle"
        return {
            "success": True,
            "state": state,
            "paused": paused,
            "location": location,
            "folder_path": self._setting("folder_path"),
            "account": (
                self._setting(location + "_account")
                if location in ("dropbox", "gdrive")
                else ""
            ),
            "encrypted": bool(self._setting("encryption_key")),
            "last_synced_at": self._setting("last_synced_at"),
            "last_device": self._setting("last_device"),
            "last_error": error,
            "error_code": self._error_code,
            "signin_error": self._signin_error_message,
            "dropbox_available": self.server_available,
            "dropbox_unavailable_reason": (
                "" if self.server_available else CALLBACK_UNAVAILABLE
            ),
            "gdrive_available": not gdrive_reason,
            "gdrive_unavailable_reason": gdrive_reason,
            "connecting": connecting,
            # Why a choice is needed: "first" connection, "conflict" (both
            # sides changed) or "removal" (the sync file would empty most of
            # this library).
            "choice_reason": (
                (self._choice_reason or "first")
                if enabled and self._state == "needs_choice"
                else ""
            ),
            "covers": self._covers_status(location),
        }

    def _covers_status(self, location: str) -> dict[str, object]:
        """ "Sync your own covers" on the Sync page. A problem with covers never
        changes the state of the library sync."""
        on = bool(location) and database.own_covers_synced()
        return {
            "available": location in COVER_LOCATIONS,
            "on": on,
            **(self.covers.status() if on else {}),
        }

    def _error_details(self, error: Exception) -> tuple[str, str]:
        code = (
            error.error_code
            if isinstance(error, (SyncError, BackupValidationError))
            else "sync_failed"
        )
        # Provider errors may include credentials in their body or URL. Never expose raw exceptions.
        message = (
            str(error)
            if isinstance(error, (SyncError, BackupValidationError))
            else msg("sync.message.sync_could_not_completed")
        )
        return message, code

    def _error(self, error: Exception) -> dict[str, object]:
        message, code = self._error_details(error)
        if code in ("passphrase_required", "decrypt_failed"):
            self._state = "needs_passphrase"
        elif code == "location_unavailable":
            # Not a fault the user must fix: wLib retries on its own.
            self._state = "offline"
        else:
            self._state = "error"
        self._error_code = code
        self._failures += 1
        # Back off after failures: 1, 2, 4 ... minutes up to 30, or as long as
        # the provider asked.
        delay = min(FULL_SYNC_RETRY_MAX, 60.0 * (1 << min(self._failures - 1, 5)))
        if isinstance(error, SyncError) and error.retry_after:
            delay = max(delay, error.retry_after)
        self._next_full_run = time.monotonic() + delay
        _save_last_error(message)
        return {**self.status(), "success": False, "error": message, "error_code": code}

    def _signin_error(self, error: Exception) -> dict[str, object]:
        """Report a sign-in callback failure without altering the active connection."""
        message, code = self._error_details(error)
        pending = self._pending
        if pending is None or time.monotonic() > pending[2]:
            self._signin_error_message = message
        return {**self.status(), "success": False, "error": message, "error_code": code}

    def _location(self) -> SyncLocation:
        if self._location_override is not None:
            return self._location_override
        if self._setting("location") == "folder":
            return FolderLocation(self._setting("folder_path"))
        if self._setting("location") == "dropbox" and self._setting(
            "dropbox_refresh_token"
        ):
            if self._dropbox is None:
                self._dropbox = DropboxLocation(self._setting("dropbox_refresh_token"))
            return self._dropbox
        if self._setting("location") == "gdrive" and self._setting(
            "gdrive_refresh_token"
        ):
            if self._gdrive is None:
                self._gdrive = GoogleDriveLocation(
                    self._setting("gdrive_refresh_token")
                )
            return self._gdrive
        raise SyncError(msg("sync.message.choose_sync_location_first"), "sync_off")

    def _cover_key(self) -> bytes | None:
        """The key for pictures; None while the sync file is not encrypted."""
        return base64.b64decode(self._setting("encryption_key")) or None

    def _cover_connection(self) -> Connection | None:
        """What the pictures of own covers move with, or None while none may move."""
        location = self._setting("location")
        if (
            not location
            or self.paused()
            or not database.own_covers_synced()
            # The first sync decides which library to use, and the file must be
            # under the passphrase of today before any picture is.
            or not self._setting("last_synced_at")
            or self._setting("encryption_change")
            or self._choice_revision is not None
            or self._state in ("needs_choice", "needs_passphrase")
        ):
            return None
        token = (
            self._setting(location + "_refresh_token") if location != "folder" else ""
        )
        return Connection(
            database.DB_PATH,
            (location, self._setting("folder_path"), token),
            self._cover_key(),
        )

    def _cover_store(self) -> CoverStore:
        """Opened for each pass: the services keep their access token in memory,
        and the library sync uses its own location at the same time."""
        location = self._setting("location")
        if location == "dropbox":
            return DropboxCoverStore(
                DropboxLocation(self._setting("dropbox_refresh_token"))
            )
        if location == "gdrive":
            return DriveCoverStore(
                GoogleDriveLocation(self._setting("gdrive_refresh_token"))
            )
        return FolderCoverStore(self._setting("folder_path"))

    def _retire_cover_names(self, new_key: bytes | None) -> None:
        """Remember the encrypted pictures: the passphrase that names them ends.

        Also while this computer does not share covers, because no other computer
        has to know the old passphrase any more."""
        old_key = self._cover_key()
        if old_key is None or old_key == new_key:
            return
        now = utc_now()
        in_use = [cover for cover in database.get_own_covers().values() if cover.sha256]
        known = [(cover.sha256, cover.ext, now) for cover in in_use]
        known += [
            (row.sha256, row.ext, row.since)
            for row in database.get_retired_covers()
            if not row.name
        ]
        database.retire_cover_files(
            database.RetiredCover(
                sha256,
                ext,
                own_covers.cover_file_name(
                    own_covers.OwnCover(sha256, ext, 0, ""), old_key
                ),
                since,
            )
            for sha256, ext, since in known
        )

    def own_covers_amount(self) -> dict[str, object]:
        """What the question before the switch turns on says."""
        count, size, paths = self.covers.paths.amount(COVER_SIZE_WAIT_SECONDS)
        return {"success": True, "count": count, "bytes": size, "paths": paths}

    def set_own_covers(self, on: bool) -> dict[str, object]:
        """The switch "Sync your own covers" of this computer."""
        if on and self._setting("location") not in COVER_LOCATIONS:
            return {
                **self.status(),
                "success": False,
                "error": msg("sync.message.choose_sync_location_first"),
                "error_code": "sync_off",
            }
        if on == database.own_covers_synced():
            return self.status()
        if on:
            self.covers.turned_on()
        database.update_setting(database.SYNC_OWN_COVERS_SETTING, "true" if on else "")
        if not on:
            return self.status()
        # A full sync first, so that this computer knows the covers of the others.
        self._next_full_run = 0.0
        return self.start_run()

    def _reset_connection(self, values: Mapping[str, str]) -> None:
        database.update_settings(
            {
                "sync_last_revision": "",
                "sync_last_synced_at": "",
                "sync_last_error": "",
                "sync_last_device": "",
                "sync_pending_push": "",
                "sync_gdrive_replaced": "",
                "sync_paused": "",
                database.SYNC_OWN_COVERS_SETTING: "",
                **values,
            }
        )
        database.forget_own_covers()
        self._state, self._error_code = "idle", ""
        self._signin_error_message = ""
        self._first_pending = None
        self._newer_remote = None
        self._choice_revision, self._choice_reason = None, ""
        self._first_choice_revision = None

    def set_folder(self, folder: object) -> dict[str, object]:
        selected = folder if isinstance(folder, str) else ""
        rejected = {
            "success": False,
            "error": msg("sync.message.choose_existing_writable_sync_folder"),
            "error_code": "invalid_sync_folder",
        }
        with self._lock:
            try:
                location = FolderLocation(selected)
                usable = (
                    bool(selected.strip())
                    and location.folder.is_dir()
                    and os.access(location.folder, os.W_OK)
                )
            except (OSError, ValueError):
                usable = False
                location = None
            if not usable or location is None:
                # A rejected pick must not report the connection in use as
                # failed; keep its state and only return the pick error.
                return {**self.status(), **rejected}
            try:
                resolved = str(location.folder.resolve())
                # Re-selecting the folder already in use must not forget the
                # sync state (revision, last sync time, encryption key) and
                # look like a fresh connection.
                if (
                    self._setting("location") == "folder"
                    and self._setting("folder_path") == resolved
                ):
                    self._signin_error_message = ""
                    return self.status()
                self._disconnect_locked()
                self._reset_connection(
                    {
                        "sync_location": "folder",
                        "sync_folder_path": resolved,
                    }
                )
                return self.status()
            except Exception as error:
                return self._error(error)

    def _decode(self, document: Mapping[str, object]) -> dict[str, object]:
        if document.get("format") != ENCRYPTED_FORMAT:
            return validate_library_backup(document)
        salt = encrypted_backup_salt(document)
        try:
            stored_salt = base64.b64decode(
                self._setting("encryption_salt"), validate=True
            )
            key = base64.b64decode(self._setting("encryption_key"), validate=True)
        except ValueError:
            stored_salt, key = b"", b""
        if salt != stored_salt or len(key) != 32:
            raise BackupValidationError(
                msg("sync.message.enter_passphrase_for_sync_file"),
                "passphrase_required",
            )
        return decrypt_library_backup(document, key=key)

    def _remote(self, location: SyncLocation) -> tuple[dict[str, object], str]:
        data, revision = location.read()
        document = _json_object(data)
        self._remote_encrypted = document.get("format") == ENCRYPTED_FORMAT
        backup = self._decode(document)
        sync = backup.get("sync")
        if not isinstance(sync, dict) or not timestamp(
            str(cast(dict[str, object], sync).get("modified_at") or "")
        ):
            raise SyncError(
                msg("sync.message.file_has_no_valid_sync_change"), "invalid_sync_file"
            )
        return backup, revision

    def _winning_settings(
        self, modified: str, device: str, revision: str
    ) -> dict[str, str]:
        return {
            "sync_last_synced_at": modified,
            "sync_last_revision": revision,
            "sync_last_device": device,
            "sync_last_error": "",
            "sync_encryption_change": "",
            "sync_pending_push": "",
        }

    def _pull(
        self, backup: dict[str, object], revision: str, local_modified: str
    ) -> None:
        sync = cast(dict[str, object], backup["sync"])
        modified, device = str(sync["modified_at"]), str(sync.get("device") or "")
        # Recheck inside the write transaction so an edit made during a download is not lost.
        settings = {
            **self._winning_settings(modified, device, revision),
            "sync_local_modified_at": modified,
        }
        if not self._remote_encrypted:
            self._retire_cover_names(None)
            settings.update({"sync_encryption_key": "", "sync_encryption_salt": ""})
        result = apply_library_backup(
            backup,
            {"sections": SYNC_SECTIONS},
            mirror=True,
            sync=True,
            play_mode="combine",
            sync_settings=settings,
            expected_local_modified_at=local_modified,
        )
        if result["ambiguous"]:
            _save_last_error(msg("sync.message.games_kept_separate"))
        if self._on_pull is not None:
            self._on_pull()

    def _push_combined(self, location: SyncLocation, revision: str) -> None:
        """Upload play history that the file just applied does not have."""
        if not self.local_changed():
            return
        try:
            self._push(location, revision)
        except SyncConflict:
            # Another device wrote the file meanwhile. The library here still
            # counts as changed, so the next run looks at the new file.
            pass

    def _push_over(
        self, location: SyncLocation, backup: dict[str, object], revision: str
    ) -> None:
        """Replace the sync file with this library, but keep its play history."""
        if combine_from_backup(backup) and self._on_pull is not None:
            self._on_pull()
        self._push(location, revision)

    def _push(self, location: SyncLocation, revision: str | None) -> None:
        # Capture payload and its timestamp under one SQLite write lock.
        with closing(database.get_connection()) as connection:
            _ = connection.execute("BEGIN IMMEDIATE")
            modified = self._setting("local_modified_at") or utc_now()
            device = socket.gethostname()
            backup = build_sync_backup(modified, device)
            connection.commit()
        document = backup
        if self._setting("encryption_key"):
            document = encrypt_library_backup(
                backup,
                key=base64.b64decode(self._setting("encryption_key"), validate=True),
                salt=base64.b64decode(self._setting("encryption_salt"), validate=True),
            )
        # If the upload works but its reply is lost (a timeout), the next run
        # finds this file under a new revision. This marker lets it see that
        # the file is its own upload, not a change from another device.
        database.update_setting(
            "sync_pending_push",
            json.dumps({"modified_at": modified, "device": device}),
        )
        try:
            new_revision = location.write(
                json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8"),
                revision,
            )
        except DriveRestoreFailed as exc:
            # The file is this upload, but it replaced another device's
            # upload. Never record it as synced; the next run puts the
            # replaced upload back and then asks.
            self._remember_replaced(location, exc)
            raise
        # Do not reset local_modified_at: another local edit may have occurred during upload.
        database.update_settings(self._winning_settings(modified, device, new_revision))

    def _remember_replaced(
        self, location: SyncLocation, exc: DriveRestoreFailed
    ) -> None:
        previous = self._replaced_record()
        if (
            previous is not None
            and previous[0] != exc.replaced_revision
            and isinstance(location, GoogleDriveLocation)
        ):
            # Keep one marked revision at most: the newest replaced upload.
            location.release_revision(previous[0])
        database.update_settings(
            {
                "sync_pending_push": "",
                "sync_gdrive_replaced": json.dumps(
                    {
                        "revision": exc.replaced_revision,
                        "checksum": exc.own_checksum,
                    }
                ),
            }
        )

    def _replaced_record(self) -> tuple[str, str, int] | None:
        raw = self._setting("gdrive_replaced")
        if not raw:
            return None
        try:
            record = cast(object, json.loads(raw))
        except ValueError:
            return None
        if not isinstance(record, dict):
            return None
        fields = cast(dict[str, object], record)
        revision, checksum = fields.get("revision"), fields.get("checksum")
        attempts = fields.get("attempts", 0)
        if not isinstance(revision, str) or not isinstance(checksum, str):
            return None
        if not revision or not checksum:
            return None
        return revision, checksum, attempts if isinstance(attempts, int) else 0

    def _restore_replaced(self, location: SyncLocation) -> None:
        """Put back another device's upload that an earlier upload replaced."""
        if not self._setting("gdrive_replaced"):
            return
        record = self._replaced_record()
        if record is not None and isinstance(location, GoogleDriveLocation):
            revision, checksum, attempts = record
            try:
                _ = location.restore_replaced(revision, checksum)
            except SyncError as exc:
                # Being offline, rate limited or signed out says nothing about
                # the restore itself: such a run does not use up an attempt.
                if exc.error_code in RESTORE_WAIT_ERRORS:
                    raise
                if attempts + 1 < RESTORE_ATTEMPTS:
                    # Keep the record; the next run tries again.
                    database.update_setting(
                        "sync_gdrive_replaced",
                        json.dumps(
                            {
                                "revision": revision,
                                "checksum": checksum,
                                "attempts": attempts + 1,
                            }
                        ),
                    )
                    raise
                # Do not block sync forever. The revision stays marked in
                # Drive, so its content is not purged.
                print(f"[wLib] Gave up putting back Drive revision {revision}")
        database.update_setting("sync_gdrive_replaced", "")

    def local_changed(self) -> bool:
        return bool(self._setting("location")) and (
            timestamp(self._setting("local_modified_at"))
            > timestamp(self._setting("last_synced_at"))
            or bool(self._setting("encryption_change"))
        )

    def _auto_push_due(self) -> bool:
        """True when local changes have been quiet long enough for a push."""
        if not self.local_changed():
            return False
        elapsed = time.time() - timestamp(self._setting("local_modified_at"))
        # A pull from a device with a fast clock stores a change time ahead of
        # this machine's clock. That value cannot measure a quiet period, so
        # push at the next tick instead of stalling until the clock catches up.
        return elapsed >= 30 or elapsed < 0

    def run(
        self, choice: str | None = None, *, push_only: bool = False, wait: bool = False
    ) -> dict[str, object]:
        # The worker was already reported as "syncing", so it must wait its turn.
        if not self._lock.acquire(
            blocking=wait or threading.current_thread() is self._worker
        ):
            return self.status()
        self._first_revision = None
        try:
            if not self._setting("location"):
                return self.status()
            if choice is not None and choice not in (
                "use-remote",
                "use-local",
                "merge-once",
            ):
                raise SyncError(
                    msg("sync.message.choose_one_of_three_library_options"),
                    "invalid_sync_choice",
                )
            self._state = "syncing"
            turn = self.covers.turn
            if not push_only:
                self.covers.before_full_sync()
            for attempt in range(2):
                try:
                    self._run_once(choice, push_only=push_only)
                    self._error_code = ""
                    self._failures = 0
                    if not push_only:
                        # Covers turned on during this run wait for a later one.
                        self._next_full_run = (
                            time.monotonic() + FULL_SYNC_INTERVAL
                            if turn == self.covers.turn
                            else 0.0
                        )
                    if self._state != "syncing":
                        return self.status()
                    self._state = "idle"
                    result = self.status()
                    # Last, so that the covers take no time from this run.
                    self.covers.after_sync(full=not push_only, turn=turn)
                    return result
                except (SyncConflict, BackupValidationError) as error:
                    if error.error_code != "sync_conflict" or attempt:
                        raise
            return self.status()
        except Exception as error:
            return self._error(error)
        finally:
            self._first_pending = (
                (self._first_revision, self._state)
                if self._first_revision is not None
                and self._state in ("needs_choice", "needs_passphrase")
                else None
            )
            self._lock.release()

    def _run_once(self, choice: str | None, *, push_only: bool) -> None:
        location = self._location()
        self._restore_replaced(location)
        last_revision = self._setting("last_revision") or None
        revision = location.revision()
        first = not self._setting("last_synced_at")
        self._first_revision = revision if first else None
        if choice is not None and not first and self._choice_revision is None:
            raise SyncError(
                msg("sync.message.no_library_choice_needed"), "invalid_sync_choice"
            )
        if (
            not first
            and choice is None
            and self._choice_revision is not None
            and self._choice_revision == revision
        ):
            # Still waiting for the user's answer about this remote file;
            # don't download it again or resolve it behind their back.
            self._state = "needs_choice"
            return
        local_modified = self._setting("local_modified_at")
        local_changed = self.local_changed()
        remote_changed = revision != last_revision
        if not first and not local_changed and not remote_changed:
            database.update_setting("sync_last_error", "")
            return
        if revision is None:
            if first and database.get_game_count() == 0:
                # Nothing to share yet. Pushing an empty library would make it
                # the newest file, and a folder sync tool that has not yet
                # delivered the real file would spread it to other devices.
                return
            self._push(location, None)
            return
        pending = self._first_pending
        if (
            push_only
            and first
            and choice is None
            and pending is not None
            and pending[0] == revision
            and (pending[1] != "needs_choice" or database.get_game_count() > 0)
        ):
            # The quiet-period watcher and the exit push never apply a
            # first-connection file. While the remote is unchanged since the
            # run that asked the user, keep that answer instead of downloading
            # and decrypting the whole file every minute.
            self._state = pending[1]
            return
        seen = self._newer_remote
        if (
            push_only
            and not first
            and remote_changed
            and seen is not None
            and seen[0] == revision
            and (not local_changed or timestamp(seen[1]) >= timestamp(local_modified))
        ):
            # Same newer remote the last push-only run read: it still wins and
            # still waits for a full sync, so don't download it every minute.
            return
        backup: dict[str, object] | None = None
        if first or remote_changed:
            backup, revision = self._remote(location)
        stale_choice = False
        if choice is not None and not first and revision != self._choice_revision:
            # The sync file changed after the user was asked. Their answer was
            # for the earlier file, so it must not overwrite or mirror this
            # one: evaluate the new file as if no answer was given.
            choice, stale_choice = None, True
        if (
            choice is not None
            and first
            and self._first_choice_revision is not None
            and revision != self._first_choice_revision
        ):
            # Same rule on the first connection: an empty replacement file
            # must not mirror away every local game.
            choice, stale_choice = None, True
        if first:
            assert backup is not None
            if choice is None and self._adopt_unconfirmed_push(
                location, cast(dict[str, object], backup["sync"]), revision
            ):
                return
            local_games, remote_games = (
                database.get_all_games(),
                cast(list[object], backup["games"]),
            )
            if push_only and choice is None:
                if local_games and remote_games:
                    self._ask_first_choice(revision, stale=stale_choice)
                    return
                if not local_games:
                    # Push-only runs never pull, even when both game lists are
                    # empty and only remote settings would be mirrored.
                    return
            if local_games and remote_games and choice is None:
                self._ask_first_choice(revision, stale=stale_choice)
                return
            if choice == "merge-once":
                result = apply_library_backup(
                    backup,
                    {"sections": SYNC_SECTIONS},
                    sync=True,
                    play_mode="combine",
                )
                if self._on_pull is not None:
                    self._on_pull()
                self._push(location, revision)
                if result["ambiguous"]:
                    _save_last_error(msg("sync.message.games_kept_separate"))
            elif choice == "use-local" or (
                choice is None and local_games and not remote_games
            ):
                self._push_over(location, backup, revision)
            elif not push_only:
                self._pull(backup, revision, local_modified)
                self._push_combined(location, revision)
            return
        if remote_changed:
            assert backup is not None
            remote_sync = cast(dict[str, object], backup["sync"])
            remote_time = str(remote_sync["modified_at"])
            # The file can get a new revision without new content (a sync tool
            # rewrote it). Its change time is then still the one this device
            # last synced, so only the local side changed.
            remote_content_changed = timestamp(remote_time) != timestamp(
                self._setting("last_synced_at")
            )
            if choice is not None:
                self._resolve_choice(choice, location, backup, revision, local_modified)
                return
            if self._adopt_unconfirmed_push(location, remote_sync, revision):
                return
            if remote_content_changed and local_changed:
                # Both sides changed since the last sync. Newest-wins would
                # silently drop one side's work, so ask instead.
                self._ask_choice(revision, "conflict", stale=stale_choice)
                return
            if not remote_content_changed and not local_changed:
                # Same content under a new revision: remember the revision so
                # the next run does not download the file again.
                database.update_setting("sync_last_revision", revision)
                self._choice_revision, self._choice_reason = None, ""
                return
            if remote_content_changed:
                if self._removes_most_games(backup):
                    self._ask_choice(revision, "removal", stale=stale_choice)
                    return
                if push_only:
                    self._newer_remote = (revision, remote_time)
                else:
                    self._pull(backup, revision, local_modified)
                    self._push_combined(location, revision)
                return
        self._choice_revision, self._choice_reason = None, ""
        if local_changed:
            self._push(location, revision)

    def _adopt_unconfirmed_push(
        self,
        location: SyncLocation,
        remote_sync: Mapping[str, object],
        revision: str,
    ) -> bool:
        """Record the remote file as synced when it is our upload with no reply.

        Then push any edit made after that upload. False when the file is not
        this device's unconfirmed upload.
        """
        if not self._is_unconfirmed_push(remote_sync):
            return False
        database.update_settings(
            self._winning_settings(
                str(remote_sync.get("modified_at") or ""),
                str(remote_sync.get("device") or ""),
                revision,
            )
        )
        self._choice_revision, self._choice_reason = None, ""
        if self.local_changed():
            self._push(location, revision)
        return True

    def _is_unconfirmed_push(self, remote_sync: Mapping[str, object]) -> bool:
        """True when the remote file is this device's upload with no reply."""
        raw = self._setting("pending_push")
        if not raw:
            return False
        try:
            pending = cast(object, json.loads(raw))
        except ValueError:
            return False
        if not isinstance(pending, dict):
            return False
        marker = cast(dict[str, object], pending)
        return str(marker.get("modified_at") or "") == str(
            remote_sync.get("modified_at") or ""
        ) and str(marker.get("device") or "") == str(remote_sync.get("device") or "")

    def _ask_first_choice(self, revision: str, *, stale: bool = False) -> None:
        self._state = "needs_choice"
        self._first_choice_revision = revision
        if stale:
            _save_last_error(STALE_CHOICE_ERROR)

    def _ask_choice(self, revision: str, reason: str, *, stale: bool = False) -> None:
        self._state = "needs_choice"
        self._choice_revision, self._choice_reason = revision, reason
        if stale:
            _save_last_error(STALE_CHOICE_ERROR)

    @staticmethod
    def _removes_most_games(backup: dict[str, object]) -> bool:
        """True when mirroring backup would empty most of this library.

        A device that synced before its folder sync tool delivered the real
        file can push an empty or near-empty library; mirroring it would
        delete every game here without a word.
        """
        local_count = database.get_game_count()
        games = backup.get("games")
        remote_count = len(cast(list[object], games)) if isinstance(games, list) else 0
        if local_count == 0:
            return False
        if remote_count == 0:
            return True
        return local_count >= 10 and remote_count * 2 < local_count

    def _resolve_choice(
        self,
        choice: str,
        location: SyncLocation,
        backup: dict[str, object],
        revision: str,
        local_modified: str,
    ) -> None:
        """Apply the user's answer to a later-sync choice.

        The caller checked that revision is the one the user was asked
        about. The pending choice is cleared only once the answer was
        applied, so the retry after a conflicting local edit can still use
        it; a retry after the sync file changed finds a new revision and
        asks again.
        """
        if choice == "use-remote":
            self._pull(backup, revision, local_modified)
            # Applied: a failing upload below must not ask again.
            self._choice_revision, self._choice_reason = None, ""
            self._push_combined(location, revision)
        elif choice == "use-local":
            self._push_over(location, backup, revision)
        else:
            result = apply_library_backup(
                backup,
                {"sections": SYNC_SECTIONS},
                sync=True,
                play_mode="combine",
            )
            if self._on_pull is not None:
                self._on_pull()
            self._push(location, revision)
            if result["ambiguous"]:
                _save_last_error(msg("sync.message.games_kept_separate"))
        self._choice_revision, self._choice_reason = None, ""
        self._newer_remote = None

    def _bumped_local_modified_at(self) -> str:
        # Mirror the SQLite bump trigger: never move backwards under clock skew.
        now, previous = utc_now(), self._setting("local_modified_at")
        if not previous or timestamp(now) > timestamp(previous):
            return now
        bumped = datetime.fromisoformat(previous.replace("Z", "+00:00"))
        return (
            (bumped + timedelta(milliseconds=1))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )

    def set_passphrase(self, passphrase: str | None) -> dict[str, object]:
        with self._lock:
            try:
                if (
                    not self._setting("location")
                    or not self._setting("last_synced_at")
                    or self._state in ("needs_choice", "needs_passphrase")
                ):
                    raise SyncError(
                        msg(
                            "sync.message.complete_first_sync_before_changing_encryption"
                        ),
                        "sync_not_ready",
                    )
                if passphrase is None:
                    key, salt = "", ""
                else:
                    raw_salt = secrets.token_bytes(16)
                    key = base64.b64encode(
                        derive_backup_key(passphrase, raw_salt)
                    ).decode("ascii")
                    salt = base64.b64encode(raw_salt).decode("ascii")
                self._retire_cover_names(base64.b64decode(key) or None)
                database.update_settings(
                    {
                        "sync_encryption_key": key,
                        "sync_encryption_salt": salt,
                        "sync_encryption_change": "true",
                        "sync_local_modified_at": self._bumped_local_modified_at(),
                    }
                )
                return self.status()
            except Exception as error:
                return self._error(error)

    def unlock(self, passphrase: str) -> dict[str, object]:
        with self._lock:
            try:
                data, _ = self._location().read()
                document = _json_object(data)
                salt = encrypted_backup_salt(document)
                key = derive_backup_key(passphrase, salt)
                _ = decrypt_library_backup(document, key=key)
                self._retire_cover_names(key)
                database.update_settings(
                    {
                        "sync_encryption_key": base64.b64encode(key).decode("ascii"),
                        "sync_encryption_salt": base64.b64encode(salt).decode("ascii"),
                        "sync_last_error": "",
                    }
                )
                self._state, self._error_code = "idle", ""
                self._first_pending = None
                self._newer_remote = None
                return self.status()
            except Exception as error:
                return self._error(error)

    def _start_signin(
        self, provider: str, authorize_url: str, parameters: Mapping[str, str]
    ) -> dict[str, object]:
        verifier, challenge, state = _pkce()
        self._pending = (state, verifier, time.monotonic() + 600, provider)
        self._signin_error_message = ""
        query = urllib.parse.urlencode(
            {
                **parameters,
                "response_type": "code",
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "state": state,
            }
        )
        return {"success": True, "url": authorize_url + "?" + query}

    def _take_pending(self, provider: str, label: str, code: str, state: str) -> str:
        """Check the callback against the pending sign-in and return its PKCE verifier."""
        pending = self._pending
        if (
            pending is None
            or pending[3] != provider
            or not secrets.compare_digest(state, pending[0])
            or time.monotonic() > pending[2]
        ):
            raise SyncError(
                msg("sync.message.sign_in_did_not_match", provider=label),
                "invalid_oauth_state",
            )
        self._pending = None
        if not code:
            raise SyncError(
                msg("sync.message.sign_in_cancelled", provider=label),
                provider + "_auth_failed",  # i18n-ignore: a code
            )
        return pending[1]

    def cancel_signin(self) -> None:
        with self._lock:
            self._pending = None
            self._signin_error_message = ""

    def connect_dropbox(self) -> dict[str, object]:
        with self._lock:
            if not self.server_available:
                return {
                    "success": False,
                    "error": CALLBACK_UNAVAILABLE,
                    "error_code": "callback_unavailable",
                }
            return self._start_signin(
                "dropbox",
                "https://www.dropbox.com/oauth2/authorize",
                {
                    "client_id": DROPBOX_APP_KEY,
                    "redirect_uri": DROPBOX_REDIRECT_URI,
                    "token_access_type": "offline",
                    "scope": DROPBOX_SCOPES,
                },
            )

    def connect_gdrive(self) -> dict[str, object]:
        with self._lock:
            reason = self._gdrive_unavailable()
            if reason:
                return {
                    "success": False,
                    "error": reason,
                    "error_code": "gdrive_unavailable",
                }
            return self._start_signin(
                "gdrive",
                "https://accounts.google.com/o/oauth2/v2/auth",
                {
                    "client_id": GDRIVE_CLIENT_ID,
                    "redirect_uri": GDRIVE_REDIRECT_URI,
                    "scope": GDRIVE_SCOPE,
                    "access_type": "offline",
                    "prompt": "consent",
                },
            )

    def complete_gdrive(self, code: str, state: str) -> dict[str, object]:
        with self._lock:
            try:
                verifier = self._take_pending("gdrive", "Google", code, state)
                token = _token_request(
                    GDRIVE_TOKEN_URL,
                    {
                        "client_id": GDRIVE_CLIENT_ID,
                        "client_secret": _gdrive_client_secret(),
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": GDRIVE_REDIRECT_URI,
                        "code_verifier": verifier,
                    },
                    "Google",
                    "gdrive_auth_failed",
                )
                refresh = str(token.get("refresh_token") or "")
                if not refresh:
                    raise SyncError(
                        msg("sync.message.google_returned_no_refresh_token"),
                        "gdrive_auth_failed",
                    )
                location = GoogleDriveLocation(refresh)
                location.accept_token(token)
                name = location.account_name()
                if self._reconnect_same("gdrive", name, refresh):
                    self._gdrive = location
                    return self.status()
                # Same account, same grant: revoking the old token would kill the new one.
                database.update_setting("sync_gdrive_refresh_token", "")
                self._gdrive = None
                self._disconnect_locked()
                self._gdrive = location
                self._reset_connection(
                    {
                        "sync_location": "gdrive",
                        "sync_folder_path": "",
                        "sync_gdrive_refresh_token": refresh,
                        "sync_gdrive_account": name,
                    }
                )
                return self.status()
            except Exception as error:
                return self._signin_error(error)

    def complete_dropbox(self, code: str, state: str) -> dict[str, object]:
        with self._lock:
            try:
                verifier = self._take_pending("dropbox", "Dropbox", code, state)
                token = _token_request(
                    DROPBOX_TOKEN_URL,
                    {
                        "client_id": DROPBOX_APP_KEY,
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": DROPBOX_REDIRECT_URI,
                        "code_verifier": verifier,
                    },
                    "Dropbox",
                    "dropbox_auth_failed",
                )
                refresh = str(token.get("refresh_token") or "")
                if not refresh:
                    raise SyncError(
                        msg("sync.message.dropbox_returned_no_refresh_token"),
                        "dropbox_auth_failed",
                    )
                location = DropboxLocation(refresh)
                location.accept_token(token)
                name = location.account_name()
                if self._reconnect_same("dropbox", name, refresh):
                    self._dropbox = location
                    return self.status()
                self._disconnect_locked()
                self._dropbox = location
                self._reset_connection(
                    {
                        "sync_location": "dropbox",
                        "sync_folder_path": "",
                        "sync_dropbox_refresh_token": refresh,
                        "sync_dropbox_account": name,
                    }
                )
                return self.status()
            except Exception as error:
                return self._signin_error(error)

    def _reconnect_same(self, provider: str, account: str, refresh: str) -> bool:
        """Signing in again to the account in use keeps its sync state.

        Only the token changes; the last revision, sync time and encryption key
        stay, so the next run is a normal sync, not a first connection."""
        if (
            self._setting("location") != provider
            or self._setting(provider + "_account") != account
        ):
            return False
        database.update_settings(
            {
                f"sync_{provider}_refresh_token": refresh,
                "sync_last_error": "",
            }
        )
        self._state, self._error_code = "idle", ""
        self._signin_error_message = ""
        self._failures, self._next_full_run = 0, 0.0
        return True

    def _disconnect_locked(self) -> None:
        for provider, cached, cls in (
            ("dropbox", self._dropbox, DropboxLocation),
            ("gdrive", self._gdrive, GoogleDriveLocation),
        ):
            token = self._setting(provider + "_refresh_token")
            if token:
                try:
                    (cached or cls(token)).revoke()
                except Exception:
                    pass
        database.update_settings(
            {
                "sync_" + key: ""
                for key in (
                    "location",
                    "folder_path",
                    "dropbox_refresh_token",
                    "dropbox_account",
                    "gdrive_refresh_token",
                    "gdrive_account",
                    "encryption_key",
                    "encryption_salt",
                    "encryption_change",
                    "last_revision",
                    "last_synced_at",
                    "last_device",
                    "last_error",
                    "paused",
                    "own_covers",
                )
            }
        )
        database.forget_own_covers()
        self._dropbox, self._gdrive, self._pending = None, None, None
        self._state, self._error_code = "idle", ""
        self._signin_error_message = ""
        self._first_pending = None
        self._newer_remote = None
        self._choice_revision, self._choice_reason = None, ""

    def list_snapshots(self) -> dict[str, object]:
        return {"success": True, "snapshots": list_sync_snapshots()}

    def restore_snapshot(self, name: object) -> dict[str, object]:
        """Put the library back as it was before a sync changed it.

        The restore is itself a mirror apply, so it saves the current library
        as a new snapshot first and can be undone the same way. The next sync
        uploads the restored library.
        """
        path = sync_snapshot_path(name)
        if path is None or not os.path.isfile(path):
            return {
                "success": False,
                "error": msg("sync.message.library_copy_no_longer_exists"),
                "error_code": "snapshot_not_found",
            }
        with self._lock:
            try:
                backup = load_library_backup(path)
                # What sync changes, plus the per-game launch data: the copy
                # came from this machine, so its executable paths and launch
                # options are this machine's own, and a game a pull removed
                # comes back ready to launch. Path settings (library folders)
                # are never touched by sync and stay as they are now.
                result = apply_library_backup(
                    backup,
                    {"sections": RESTORE_SECTIONS},
                    mirror=True,
                    sync=True,
                    snapshot_empty=True,
                    play_mode="replace",
                )
            except BackupValidationError as error:
                return {
                    "success": False,
                    "error": str(error),
                    "error_code": error.error_code,
                }
            except OSError as error:
                return {
                    "success": False,
                    "error": str(error),
                    "error_code": "write_failed",
                }
        if self._on_pull is not None:
            self._on_pull()
        return {
            "success": True,
            "created": result["created"],
            "updated": result["updated"],
            "deleted": result["deleted"],
        }

    def disconnect(self) -> dict[str, object]:
        with self._lock:
            self._disconnect_locked()
            return self.status()

    def start_run(
        self, choice: str | None = None, *, push_only: bool = False
    ) -> dict[str, object]:
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return self.status()
            if self.paused():
                return self.status()
            if self._setting("location"):
                self._state = "syncing"
            self._worker = threading.Thread(
                target=self.run,
                args=(choice,),
                kwargs={"push_only": push_only},
                daemon=True,
            )
            self._worker.start()
            return self.status()

    def paused(self) -> bool:
        return bool(self._setting("paused"))

    def pause(self) -> dict[str, object]:
        """Stop automatic, startup and exit sync on this device until resume().

        It does not take self._lock, so it returns at once while a run holds
        the lock; that run finishes normally.
        """
        if self._setting("location"):
            database.update_setting("sync_paused", "1")
        return self.status()

    def resume(self) -> dict[str, object]:
        database.update_setting("sync_paused", "")
        self._failures, self._next_full_run = 0, 0.0
        return self.start_run()

    def _watch_tick(self) -> None:
        if self.paused() or not self._setting("location"):
            return
        # While a choice or passphrase is pending, a push-only run could only
        # repeat the question; leave it to the user.
        if self._state in ("needs_choice", "needs_passphrase"):
            return
        # A rejected sign-in or a full account needs the user; retrying on a
        # timer would only repeat the error.
        if self._state == "error" and self._error_code in NO_RETRY_ERRORS:
            return
        if self._state == "offline":
            # A folder that is back syncs at once instead of after the backoff.
            location = self._location_override or (
                FolderLocation(self._setting("folder_path"))
                if self._setting("location") == "folder"
                else None
            )
            if isinstance(location, FolderLocation) and location.available():
                self._next_full_run = 0.0
        if time.monotonic() >= self._next_full_run:
            _ = self.start_run()
        elif self._state not in ("error", "offline") and self._auto_push_due():
            _ = self.start_run(push_only=True)

    def start(self) -> None:
        _ = self.start_run()

        def watch() -> None:
            while not self._stop.wait(60):
                try:
                    self._watch_tick()
                except (
                    Exception
                ):  # Keep auto-sync alive through transient DB/OS errors.
                    pass

        self._timer = threading.Thread(target=watch, daemon=True)
        self._timer.start()

    def finish(self, timeout: float = 10) -> None:
        self._stop.set()
        if not self._setting("location") or self.paused():
            return

        def final_push() -> None:
            # Wait for a running sync, then queue on the lock instead of
            # skipping the push if another run grabs it first.
            worker = self._worker
            if worker is not None and worker.is_alive():
                worker.join()
            if self.local_changed():
                _ = self.run(push_only=True, wait=True)

        final = threading.Thread(target=final_push, daemon=True)
        final.start()
        final.join(timeout)
