# SPDX-License-Identifier: GPL-3.0-or-later
"""Download and keep a local, read-only copy of the published game catalog.

The catalog lives next to the library database as `catalog.db`, with a
`catalog.json` sidecar that records the installed manifest entry and the last
check. Requests are plain GETs for the manifest and snapshot; nothing from the
library is sent. The library database is never touched here.
"""

import hashlib
import json
import lzma
import os
import re
import sqlite3
import ssl
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import UTC, datetime
from http.client import HTTPResponse
from pathlib import Path
from typing import Protocol, cast
from urllib.request import Request

from core.network_policy import open_game_request as urlopen

from core.network_policy import explicit_network_scope
from core.source_choices import automatic_network_allowed
from core.catalog_format import (
    MANIFEST_GENERATED_AT,
    MANIFEST_KEY,
    MANIFEST_SCHEMA_VERSION,
    MANIFEST_SNAPSHOT,
    MANIFEST_SOURCES,
    META_SCHEMA_VERSION,
    SNAPSHOT_PATH,
    SNAPSHOT_SHA256,
    SNAPSHOT_SIZE,
    SNAPSHOT_UNCOMPRESSED_SIZE,
    SOURCE_COUNT,
    SOURCE_UPDATED_AT,
    SUPPORTED_SCHEMA_VERSIONS,
)

DEFAULT_MANIFEST_URL = "https://wlib-db.thekirin.net/" + MANIFEST_KEY
MANIFEST_URL_ENV = "WLIB_CATALOG_MANIFEST_URL"
CATALOG_FILE = "catalog.db"
SIDECAR_FILE = "catalog.json"
# Sidecar key: SHA-256 of the installed (decompressed) catalog.db.
SIDECAR_DB_SHA256 = "catalog_sha256"
CHECK_INTERVAL_SECONDS = 6 * 60 * 60
# After a failed check (offline, server error) the next start tries again sooner.
FAILED_CHECK_RETRY_SECONDS = 15 * 60
MAX_SNAPSHOT_BYTES = 200 * 1024 * 1024
STALE_TEMP_SECONDS = 60 * 60
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
_CHUNK = 256 * 1024
_SNAPSHOT_PATH_RE = re.compile(r"^v\d+/snapshots/[A-Za-z0-9._-]+\.sqlite\.xz$")


class CatalogError(Exception):
    pass


class _Response(Protocol):
    def read(self, amt: int | None = None, /) -> bytes: ...

    def close(self) -> None: ...


class _Writable(Protocol):
    def write(self, data: bytes, /) -> int: ...


Opener = Callable[[str, Mapping[str, str]], _Response]


def _urllib_open(url: str, headers: Mapping[str, str]) -> _Response:
    request = Request(url, headers=dict(headers), method="GET")
    return cast(
        HTTPResponse, urlopen(request, timeout=30, context=ssl.create_default_context())
    )


def manifest_url() -> str:
    return os.environ.get(MANIFEST_URL_ENV, "").strip() or DEFAULT_MANIFEST_URL


def snapshot_url(manifest: str, path: str) -> str:
    """Resolve the manifest's relative snapshot path against its base URL."""
    if not _SNAPSHOT_PATH_RE.match(path):
        raise CatalogError("The catalog manifest has an invalid snapshot path")
    if manifest.endswith(MANIFEST_KEY):
        return manifest[: -len(MANIFEST_KEY)] + path
    return manifest.rsplit("/", 1)[0] + "/" + path


def _utc_now(clock: Callable[[], float]) -> str:
    return datetime.fromtimestamp(clock(), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


REPLACE_RETRY_SECONDS = 5.0
_ON_WINDOWS: bool = os.name == "nt"


def _replace_retrying(source: str, target: str) -> None:
    """os.replace that waits out a reader holding the target open.

    Windows refuses to replace a file another handle has open, and a game
    lookup keeps catalog.db open for the length of a query.
    """
    deadline = time.monotonic() + REPLACE_RETRY_SECONDS
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not _ON_WINDOWS or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _file_sha256(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            hasher.update(chunk)
    return hasher.hexdigest()


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


class CatalogClient:
    def __init__(
        self,
        data_dir: str,
        *,
        app_version: str,
        enabled: Callable[[], bool] = lambda: True,
        network_allowed: Callable[[], bool] = automatic_network_allowed,
        opener: Opener = _urllib_open,
        clock: Callable[[], float] = time.time,
        on_installed: Callable[[], object] | None = None,
    ) -> None:
        self.data_dir: str = data_dir
        # Runs on the checking thread after a new snapshot installs.
        self.on_installed: Callable[[], object] | None = on_installed
        self._startup_callback_done: bool = False
        self._app_version: str = app_version
        self._enabled: Callable[[], bool] = enabled
        self._network_allowed: Callable[[], bool] = network_allowed
        self._opener: Opener = opener
        self._clock: Callable[[], float] = clock
        self._lock: threading.Lock = threading.Lock()
        # Serializes the last enabled check and the sidecar write with
        # remove(). Never held across network or decompression work.
        self._files_lock: threading.Lock = threading.Lock()
        self._checking: bool = False
        self._remove_stale_temp_files()

    def _remove_stale_temp_files(self) -> None:
        """Delete temporary files a download killed mid-way left behind.

        Only files older than an hour go, so a download another thread just
        started keeps its files.
        """
        cutoff = time.time() - STALE_TEMP_SECONDS
        try:
            names = os.listdir(self.data_dir)
        except OSError:
            return
        for name in names:
            if not name.startswith(".catalog-"):
                continue
            path = os.path.join(self.data_dir, name)
            try:
                if os.path.isfile(path) and os.path.getmtime(path) < cutoff:
                    os.remove(path)
            except OSError:
                pass

    @property
    def catalog_path(self) -> str:
        return os.path.join(self.data_dir, CATALOG_FILE)

    @property
    def sidecar_path(self) -> str:
        return os.path.join(self.data_dir, SIDECAR_FILE)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": f"wLib/{self._app_version} (+https://github.com/kirin-3/wLib)"
        }

    def _read_sidecar(self) -> dict[str, object]:
        try:
            with open(self.sidecar_path, encoding="utf-8") as handle:
                data = cast(object, json.load(handle))
        except (OSError, ValueError):
            return {}
        return cast(dict[str, object], data) if isinstance(data, dict) else {}

    def _write_sidecar(self, data: Mapping[str, object]) -> None:
        os.makedirs(self.data_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=self.data_dir, prefix=".catalog-", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(dict(data), handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            _replace_retrying(tmp, self.sidecar_path)
            self._sync_dir()
        except BaseException:
            _remove(tmp)
            raise

    def _sync_dir(self) -> None:
        """Make a completed rename durable; directory fsync is POSIX-only."""
        if os.name == "nt":
            return  # pyright: ignore[reportUnreachable]
        try:
            fd = os.open(self.data_dir, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    def status(self) -> dict[str, object]:
        sidecar = self._read_sidecar()
        manifest = sidecar.get("manifest")
        installed = isinstance(manifest, dict) and os.path.isfile(self.catalog_path)
        sources: dict[str, dict[str, object]] = {}
        built_at: object = None
        if installed:
            body = cast(dict[str, object], manifest)
            built_at = body.get(MANIFEST_GENERATED_AT)
            raw_sources = body.get(MANIFEST_SOURCES)
            if isinstance(raw_sources, dict):
                for name, value in cast(dict[str, object], raw_sources).items():
                    if isinstance(value, dict):
                        entry = cast(dict[str, object], value)
                        sources[name] = {
                            "count": entry.get(SOURCE_COUNT),
                            "updated_at": entry.get(SOURCE_UPDATED_AT),
                        }
        return {
            "installed": installed,
            "built_at": built_at,
            "sources": sources,
            "last_check": sidecar.get("last_check"),
            "last_error": sidecar.get("last_error"),
            "checking": self._checking,
        }

    def start_background(
        self, *, force: bool = False, allow_network_once: bool = False
    ) -> bool:
        """Start a check on a daemon thread; False if one is already running."""
        with self._lock:
            if self._checking:
                return False
            self._checking = True
        try:
            threading.Thread(
                target=self._run_check,
                args=(force, allow_network_once),
                daemon=True,
            ).start()
        except Exception as exc:
            # A catalog problem must never stop the app from starting.
            print(f"[wLib] Could not start the catalog check: {exc}")
            with self._lock:
                self._checking = False
            return False
        return True

    def _run_check(self, force: bool, allow_network_once: bool = False) -> None:
        if not self._startup_callback_done:
            # Once per start, the callback also sees a snapshot that an
            # earlier run installed; the callback decides if it has work.
            self._startup_callback_done = True
            if self.installed_sha256():
                self._call_on_installed()
        try:
            _ = self.check(
                force=force,
                allow_network_once=allow_network_once,
                _claimed=True,
            )
        except Exception as exc:  # never let a catalog problem escape the thread
            print(f"[wLib] Catalog check failed: {exc}")

    def _call_on_installed(self) -> None:
        if self.on_installed is None:
            return
        try:
            _ = self.on_installed()
        except Exception as exc:  # a callback problem never fails the check
            print(f"[wLib] Catalog install callback failed: {exc}")

    def check(
        self,
        *,
        force: bool = False,
        allow_network_once: bool = False,
        _claimed: bool = False,
    ) -> dict[str, object]:
        """Fetch the manifest and install a newer snapshot when there is one."""
        if not _claimed:
            with self._lock:
                if self._checking:
                    return {
                        "success": False,
                        "error": "A catalog check is already running",
                    }
                self._checking = True
        try:
            return self._check(force, allow_network_once=allow_network_once)
        finally:
            with self._lock:
                self._checking = False

    def _may_dispatch(self, *, allow_network_once: bool) -> bool:
        return bool(allow_network_once or self._network_allowed())

    def _check(
        self, force: bool, *, allow_network_once: bool = False
    ) -> dict[str, object]:
        if not self._enabled():
            return {"success": True, "skipped": "disabled"}
        if not self._may_dispatch(allow_network_once=allow_network_once):
            return {"success": True, "skipped": "local_only"}
        sidecar = self._read_sidecar()
        last = _parse_time(sidecar.get("last_check"))
        interval = (
            FAILED_CHECK_RETRY_SECONDS
            if sidecar.get("last_error")
            else CHECK_INTERVAL_SECONDS
        )
        if not force and last is not None and self._clock() - last < interval:
            return {"success": True, "skipped": "recent"}
        sidecar["last_check"] = _utc_now(self._clock)
        try:
            if allow_network_once:
                with explicit_network_scope():
                    updated = self._update(sidecar, allow_network_once=True)
            else:
                updated = self._update(sidecar, allow_network_once=False)
        except CatalogError as exc:
            if str(exc) == "Local only is enabled":
                return {"success": True, "skipped": "local_only"}
            sidecar["last_error"] = str(exc) or type(exc).__name__
            self._write_sidecar_if_enabled(sidecar)
            return {"success": False, "error": sidecar["last_error"]}
        except Exception as exc:
            sidecar["last_error"] = str(exc) or type(exc).__name__
            self._write_sidecar_if_enabled(sidecar)
            return {"success": False, "error": sidecar["last_error"]}
        if not self._may_dispatch(allow_network_once=allow_network_once):
            return {"success": True, "skipped": "local_only"}
        sidecar["last_error"] = None
        self._write_sidecar_if_enabled(sidecar)
        if updated:
            self._call_on_installed()
        return {"success": True, "updated": updated}

    def _write_sidecar_if_enabled(self, sidecar: Mapping[str, object]) -> None:
        # Turning the setting off saves it and then calls remove(). Checking
        # and writing under the same lock stops a write after that removal.
        with self._files_lock:
            if self._enabled():
                self._write_sidecar(sidecar)

    def installed_sha256(self) -> str:
        """SHA-256 of the installed snapshot, or "" when none is installed."""
        manifest = self._read_sidecar().get("manifest")
        if not isinstance(manifest, dict) or not os.path.isfile(self.catalog_path):
            return ""
        snapshot = cast(dict[str, object], manifest).get(MANIFEST_SNAPSHOT)
        if not isinstance(snapshot, dict):
            return ""
        digest = cast(dict[str, object], snapshot).get(SNAPSHOT_SHA256)
        return digest if isinstance(digest, str) else ""

    def _fetch_manifest(
        self, url: str, *, allow_network_once: bool = False
    ) -> dict[str, object]:
        if not self._may_dispatch(allow_network_once=allow_network_once):
            raise CatalogError("Local only is enabled")
        with closing(self._opener(url, self._headers())) as response:
            data = response.read(MAX_MANIFEST_BYTES + 1)
        if len(data) > MAX_MANIFEST_BYTES:
            raise CatalogError("The catalog manifest is too large")
        try:
            manifest = cast(object, json.loads(data))
        except ValueError as exc:
            raise CatalogError("The catalog manifest is not valid JSON") from exc
        if not isinstance(manifest, dict):
            raise CatalogError("The catalog manifest is not an object")
        return cast(dict[str, object], manifest)

    def _update(
        self, sidecar: dict[str, object], *, allow_network_once: bool = False
    ) -> bool:
        url = manifest_url()
        manifest = self._fetch_manifest(url, allow_network_once=allow_network_once)
        version = manifest.get(MANIFEST_SCHEMA_VERSION)
        if not isinstance(version, int) or version not in SUPPORTED_SCHEMA_VERSIONS:
            raise CatalogError("The published catalog needs a newer version of wLib")
        raw_snapshot = manifest.get(MANIFEST_SNAPSHOT)
        if not isinstance(raw_snapshot, dict):
            raise CatalogError("The catalog manifest has no snapshot")
        snapshot = cast(dict[str, object], raw_snapshot)
        path = snapshot.get(SNAPSHOT_PATH)
        size = snapshot.get(SNAPSHOT_SIZE)
        digest = snapshot.get(SNAPSHOT_SHA256)
        if (
            not isinstance(path, str)
            or not isinstance(size, int)
            or not isinstance(digest, str)
        ):
            raise CatalogError("The catalog manifest's snapshot entry is incomplete")
        if not 0 < size <= MAX_SNAPSHOT_BYTES:
            raise CatalogError("The catalog snapshot is larger than allowed")

        installed = sidecar.get("manifest")
        if isinstance(installed, dict) and os.path.isfile(self.catalog_path):
            current = cast(dict[str, object], installed).get(MANIFEST_SNAPSHOT)
            if (
                isinstance(current, dict)
                and cast(dict[str, object], current).get(SNAPSHOT_SHA256) == digest
            ):
                # A crash, manual edit or partial replacement can leave a
                # corrupt file behind while the sidecar still names this hash.
                # A valid but different file (an older catalog.db restored
                # by hand) must not pass as this snapshot either.
                try:
                    self._verify(self.catalog_path)
                    on_disk = _file_sha256(self.catalog_path)
                except (CatalogError, OSError):
                    pass
                else:
                    recorded = sidecar.get(SIDECAR_DB_SHA256)
                    if not isinstance(recorded, str):
                        # A sidecar from before the fingerprint: keep the
                        # file and record what is installed now.
                        sidecar[SIDECAR_DB_SHA256] = on_disk
                        return False
                    if recorded == on_disk:
                        return False

        os.makedirs(self.data_dir, exist_ok=True)
        xz_fd, xz_tmp = tempfile.mkstemp(
            dir=self.data_dir, prefix=".catalog-", suffix=".xz"
        )
        try:
            db_fd, db_tmp = tempfile.mkstemp(
                dir=self.data_dir, prefix=".catalog-", suffix=".db"
            )
        except BaseException:
            os.close(xz_fd)
            _remove(xz_tmp)
            raise
        os.close(db_fd)
        try:
            with os.fdopen(xz_fd, "wb") as target:
                self._download(
                    snapshot_url(url, path),
                    target,
                    size,
                    digest,
                    allow_network_once=allow_network_once,
                )
            limit = snapshot.get(SNAPSHOT_UNCOMPRESSED_SIZE)
            db_digest = self._decompress(
                xz_tmp,
                db_tmp,
                limit if isinstance(limit, int) else MAX_UNCOMPRESSED_BYTES,
            )
            self._verify(db_tmp)
            if not self._enabled() or not self._may_dispatch(
                allow_network_once=allow_network_once
            ):
                return False
            _replace_retrying(db_tmp, self.catalog_path)
            self._sync_dir()
            if not self._enabled():
                # The setting was turned off while this check was finishing.
                # Do not leave a catalog we just installed behind.
                _remove(self.catalog_path)
                return False
        finally:
            _remove(xz_tmp)
            _remove(db_tmp)
        sidecar["manifest"] = manifest
        sidecar[SIDECAR_DB_SHA256] = db_digest
        return True

    def _download(
        self,
        url: str,
        target: _Writable,
        size: int,
        digest: str,
        *,
        allow_network_once: bool = False,
    ) -> None:
        if not self._may_dispatch(allow_network_once=allow_network_once):
            raise CatalogError("Local only is enabled")
        hasher = hashlib.sha256()
        received = 0
        with closing(self._opener(url, self._headers())) as response:
            while chunk := response.read(_CHUNK):
                if not self._may_dispatch(allow_network_once=allow_network_once):
                    raise CatalogError("Local only is enabled")
                received += len(chunk)
                if received > size or received > MAX_SNAPSHOT_BYTES:
                    raise CatalogError(
                        "The catalog snapshot is larger than the manifest says"
                    )
                hasher.update(chunk)
                _ = target.write(chunk)
        if received != size:
            raise CatalogError("The catalog snapshot download was incomplete")
        if hasher.hexdigest() != digest:
            raise CatalogError("The catalog snapshot failed its checksum")

    def _decompress(self, source: str, target: str, expected: int) -> str:
        """Decompress source into target; return the SHA-256 of target."""
        limit = min(max(expected, 0), MAX_UNCOMPRESSED_BYTES)
        hasher = hashlib.sha256()
        written = 0
        try:
            with lzma.open(source, "rb") as reader, open(target, "wb") as writer:
                while chunk := reader.read(_CHUNK):
                    written += len(chunk)
                    if written > limit:
                        raise CatalogError(
                            "The catalog snapshot is larger than allowed"
                        )
                    hasher.update(chunk)
                    _ = writer.write(chunk)
                writer.flush()
                os.fsync(writer.fileno())
        except lzma.LZMAError as exc:
            raise CatalogError(
                "The catalog snapshot could not be decompressed"
            ) from exc
        return hasher.hexdigest()

    def _verify(self, path: str) -> None:
        try:
            conn = sqlite3.connect(
                f"{Path(os.path.abspath(path)).as_uri()}?mode=ro", uri=True
            )
            try:
                check = cast(
                    tuple[str] | None, conn.execute("PRAGMA quick_check").fetchone()
                )
                row = cast(
                    tuple[str] | None,
                    conn.execute(
                        "SELECT value FROM meta WHERE key = ?", (META_SCHEMA_VERSION,)
                    ).fetchone(),
                )
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise CatalogError(
                "The catalog snapshot is not a readable database"
            ) from exc
        if check is None or check[0] != "ok":
            raise CatalogError("The catalog snapshot failed its integrity check")
        if (
            row is None
            or not row[0].isdigit()
            or int(row[0]) not in SUPPORTED_SCHEMA_VERSIONS
        ):
            raise CatalogError("The published catalog needs a newer version of wLib")

    def remove(self) -> None:
        """Delete the local catalog; used when the setting is turned off."""
        with self._files_lock:
            _remove(self.catalog_path)
            _remove(self.sidecar_path)
