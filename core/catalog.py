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
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import HTTPMessage, HTTPResponse
from pathlib import Path
from typing import IO, Protocol, cast, override
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request

from core.network_policy import open_game_request as urlopen

from core.network_policy import explicit_network_scope
from core.source_choices import automatic_network_allowed
from core.catalog_format import (
    GALLERY_PACKAGE_TABLES,
    MANIFEST_GENERATED_AT,
    MANIFEST_KEY,
    MANIFEST_PACKAGES,
    MANIFEST_SCHEMA_VERSION,
    MANIFEST_SNAPSHOT,
    MANIFEST_SOURCES,
    MAX_MANIFEST_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_PACKAGE_UNCOMPRESSED_BYTES,
    MAX_PACKAGES,
    META_PACKAGE_FORMAT,
    META_PACKAGE_KIND,
    META_SCHEMA_VERSION,
    PACKAGE_CORE_SHA256,
    PACKAGE_FORMAT,
    PACKAGE_KIND,
    PACKAGE_KIND_GALLERY,
    PACKAGE_KIND_RELEASES,
    RELEASE_PACKAGE_TABLES,
    PACKAGE_KINDS,
    PACKAGE_ROWS,
    SNAPSHOT_PATH,
    SNAPSHOT_SHA256,
    SNAPSHOT_SIZE,
    SNAPSHOT_UNCOMPRESSED_SIZE,
    SOURCE_COUNT,
    SOURCE_UPDATED_AT,
    SUPPORTED_PACKAGE_FORMATS,
    SUPPORTED_SCHEMA_VERSIONS,
)

DEFAULT_MANIFEST_URL = "https://wlib-db.thekirin.net/" + MANIFEST_KEY
MANIFEST_URL_ENV = "WLIB_CATALOG_MANIFEST_URL"
CATALOG_FILE = "catalog.db"
# Device-local setting ("true"/"false", off when unset): download optional
# packages. Never exported or synced: it decides this device's disk use.
CATALOG_OPTIONAL_SETTING = "catalog_optional_data"
SIDECAR_FILE = "catalog.json"
# Sidecar key: SHA-256 of the installed (decompressed) catalog.db.
SIDECAR_DB_SHA256 = "catalog_sha256"
CHECK_INTERVAL_SECONDS = 6 * 60 * 60
# After a failed check (offline, server error) the next start tries again sooner.
FAILED_CHECK_RETRY_SECONDS = 15 * 60
MAX_SNAPSHOT_BYTES = 200 * 1024 * 1024
STALE_TEMP_SECONDS = 60 * 60
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
_CHUNK = 256 * 1024
_SNAPSHOT_PATH_RE = re.compile(r"^v\d+/snapshots/[A-Za-z0-9._-]+\.sqlite\.xz$")
# Optional packages (device-local, off by default): one installed database per
# kind under this folder, with a sidecar that binds each to the core snapshot
# it was verified for. A package bound to another core is never read.
PACKAGES_DIR = "catalog-packages"
PACKAGES_SIDECAR = "packages.json"
_PACKAGE_TEMP_PREFIX = ".package-"
_PACKAGE_PATH_RE = re.compile(
    r"^v\d+/packages/(?P<kind>[a-z]+)-(?P<sha256>[0-9a-f]{64})\.sqlite\.xz$"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PACKAGE_TABLES: dict[str, frozenset[str]] = {
    PACKAGE_KIND_GALLERY: GALLERY_PACKAGE_TABLES,
    PACKAGE_KIND_RELEASES: RELEASE_PACKAGE_TABLES,
}


class CatalogError(Exception):
    pass


class PackageCancelled(CatalogError):
    """Optional data was switched off, or the core changed, during an install."""


@dataclass(frozen=True)
class PackageDescriptor:
    kind: str
    path: str
    size: int
    sha256: str
    uncompressed_size: int
    core_sha256: str
    rows: int


def _descriptor(raw: object) -> PackageDescriptor | None:
    """A supported, well-formed package descriptor, or None to skip it."""
    if not isinstance(raw, dict):
        return None
    entry = cast(dict[str, object], raw)
    kind = entry.get(PACKAGE_KIND)
    version = entry.get(PACKAGE_FORMAT)
    path = entry.get(SNAPSHOT_PATH)
    size = entry.get(SNAPSHOT_SIZE)
    digest = entry.get(SNAPSHOT_SHA256)
    expanded = entry.get(SNAPSHOT_UNCOMPRESSED_SIZE)
    core = entry.get(PACKAGE_CORE_SHA256)
    rows = entry.get(PACKAGE_ROWS)
    if not isinstance(kind, str) or kind not in PACKAGE_KINDS:
        return None
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version not in SUPPORTED_PACKAGE_FORMATS
    ):
        return None
    if not (
        isinstance(path, str)
        and isinstance(digest, str)
        and isinstance(core, str)
        and _SHA256_RE.fullmatch(digest)
        and _SHA256_RE.fullmatch(core)
    ):
        return None
    match = _PACKAGE_PATH_RE.fullmatch(path)
    # The path is immutable: its name is the kind and the file's own digest.
    if match is None or match["kind"] != kind or match["sha256"] != digest:
        return None
    for value, limit in (
        (size, MAX_PACKAGE_BYTES),
        (expanded, MAX_PACKAGE_UNCOMPRESSED_BYTES),
    ):
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        if not 0 < value <= limit:
            return None
    return PackageDescriptor(
        kind,
        path,
        cast(int, size),
        digest,
        cast(int, expanded),
        core,
        rows if isinstance(rows, int) and not isinstance(rows, bool) else 0,
    )


def package_descriptors(manifest: Mapping[str, object]) -> list[PackageDescriptor]:
    """The manifest's usable package descriptors, first per kind and core.

    Unknown kinds and formats are skipped, so a later builder can add them.
    """
    raw = manifest.get(MANIFEST_PACKAGES)
    if not isinstance(raw, list):
        return []
    items = cast(list[object], raw)[:MAX_PACKAGES]
    found: list[PackageDescriptor] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        descriptor = _descriptor(item)
        if descriptor is None:
            continue
        key = (descriptor.kind, descriptor.core_sha256)
        if key not in seen:
            seen.add(key)
            found.append(descriptor)
    return found


def installed_core_sha256(data_dir: str) -> str:
    """SHA-256 of the installed core snapshot, or "" when none is installed."""
    try:
        with open(os.path.join(data_dir, SIDECAR_FILE), encoding="utf-8") as handle:
            sidecar = cast(object, json.load(handle))
    except (OSError, ValueError):
        return ""
    if not isinstance(sidecar, dict):
        return ""
    manifest = cast(dict[str, object], sidecar).get("manifest")
    if not isinstance(manifest, dict) or not os.path.isfile(
        os.path.join(data_dir, CATALOG_FILE)
    ):
        return ""
    snapshot = cast(dict[str, object], manifest).get(MANIFEST_SNAPSHOT)
    if not isinstance(snapshot, dict):
        return ""
    digest = cast(dict[str, object], snapshot).get(SNAPSHOT_SHA256)
    return digest if isinstance(digest, str) else ""


def active_package_path(data_dir: str, kind: str) -> str:
    """The installed package of this kind when it was verified for the
    installed core, else "". Only this path may be read."""
    core = installed_core_sha256(data_dir)
    entry = installed_packages(data_dir).get(kind)
    if not core or entry is None or entry.get("core_sha256") != core:
        return ""
    path = _package_path(data_dir, kind, entry.get("sha256"))
    try:
        if not os.path.islink(path) and os.path.getsize(path) == entry.get(
            "uncompressed_size"
        ):
            return path
    except OSError:
        pass
    return ""


def _package_path(data_dir: str, kind: str, digest: object) -> str:
    if kind not in PACKAGE_KINDS:
        raise ValueError("Unknown catalog package")
    suffix = (
        f"-{digest}" if isinstance(digest, str) and _SHA256_RE.fullmatch(digest) else ""
    )
    return os.path.join(data_dir, PACKAGES_DIR, f"{kind}{suffix}.db")


def package_file(data_dir: str, kind: str) -> str:
    entry = installed_packages(data_dir).get(kind, {})
    return _package_path(data_dir, kind, entry.get("sha256"))


def _linked_folder(folder: str) -> bool:
    return os.path.islink(folder) or os.path.isjunction(folder)


def package_data_files(data_dir: str) -> list[str]:
    """Only wLib package databases, excluding work files and unrelated data."""
    folder = os.path.join(data_dir, PACKAGES_DIR)
    if _linked_folder(folder):
        return []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return [
        os.path.join(folder, name)
        for name in names
        if any(
            re.fullmatch(rf"{kind}(?:-[0-9a-f]{{64}})?\.db", name)
            for kind in PACKAGE_KINDS
        )
        and not os.path.islink(os.path.join(folder, name))
        and os.path.isfile(os.path.join(folder, name))
    ]


def read_package_sidecar(data_dir: str) -> dict[str, object]:
    if _linked_folder(os.path.join(data_dir, PACKAGES_DIR)):
        return {}
    try:
        with open(
            os.path.join(data_dir, PACKAGES_DIR, PACKAGES_SIDECAR), encoding="utf-8"
        ) as handle:
            data = cast(object, json.load(handle))
    except (OSError, ValueError):
        return {}
    return cast(dict[str, object], data) if isinstance(data, dict) else {}


def installed_packages(data_dir: str) -> dict[str, dict[str, object]]:
    raw = read_package_sidecar(data_dir).get("installed")
    if not isinstance(raw, dict):
        return {}
    return {
        str(kind): cast(dict[str, object], entry)
        for kind, entry in cast(dict[str, object], raw).items()
        if kind in PACKAGE_KINDS and isinstance(entry, dict)
    }


class _Response(Protocol):
    def read(self, amt: int | None = None, /) -> bytes: ...

    def close(self) -> None: ...


class _Writable(Protocol):
    def write(self, data: bytes, /) -> int: ...


Opener = Callable[[str, Mapping[str, str]], _Response]


def _origin(url: str) -> tuple[str, str, int | None]:
    try:
        parts = urlsplit(url)
        return parts.scheme.lower(), (parts.hostname or "").lower(), parts.port
    except ValueError:
        return "", "", None


class _SameOriginRedirects(HTTPRedirectHandler):
    """Follow a redirect only to the host the catalog request started at."""

    def __init__(self, origin: tuple[str, str, int | None]) -> None:
        super().__init__()
        self._allowed: tuple[str, str, int | None] = origin

    @override
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        _validate_request_url(newurl)
        if _origin(newurl) != self._allowed:
            raise CatalogError("The catalog server redirected to another host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _validate_request_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.username is None
            and not parts.query
            and not parts.fragment
            and _origin(url)[0]
        ):
            return
    except ValueError:
        pass
    raise CatalogError("Invalid catalog request address")


def _urllib_open(url: str, headers: Mapping[str, str]) -> _Response:
    _validate_request_url(url)
    request = Request(url, headers=dict(headers), method="GET")
    return cast(
        HTTPResponse,
        urlopen(
            request,
            timeout=30,
            context=ssl.create_default_context(),
            handlers=(_SameOriginRedirects(_origin(url)),),
        ),
    )


def manifest_url() -> str:
    return os.environ.get(MANIFEST_URL_ENV, "").strip() or DEFAULT_MANIFEST_URL


def snapshot_url(manifest: str, path: str) -> str:
    """Resolve the manifest's relative snapshot path against its base URL."""
    if not _SNAPSHOT_PATH_RE.fullmatch(path):
        raise CatalogError("The catalog manifest has an invalid snapshot path")
    return _relative_url(manifest, path)


def package_url(manifest: str, path: str) -> str:
    """Resolve an optional package path; only the manifest's own host serves it."""
    if not _PACKAGE_PATH_RE.fullmatch(path):
        raise CatalogError("The catalog manifest has an invalid package path")
    url = _relative_url(manifest, path)
    if _origin(url) != _origin(manifest):
        raise CatalogError("The catalog package is not on the catalog server")
    return url


def _relative_url(manifest: str, path: str) -> str:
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
        optional_enabled: Callable[[], bool] = lambda: False,
        on_gallery_changed: Callable[[], object] | None = None,
    ) -> None:
        self.data_dir: str = data_dir
        # Optional packages download only while this is on (a device setting).
        self._optional_enabled: Callable[[], bool] = optional_enabled
        self._on_gallery_changed: Callable[[], object] | None = on_gallery_changed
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
        self._remove_stale_package_files()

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

    def _remove_stale_package_files(self) -> None:
        """Delete interrupted package downloads and package files the sidecar
        no longer names (a removal Windows could not finish while a reader
        had the file open)."""
        folder = self.packages_dir
        if _linked_folder(folder):
            return
        try:
            names = os.listdir(folder)
        except OSError:
            return
        cutoff = time.time() - STALE_TEMP_SECONDS
        named = {
            package_file(self.data_dir, kind)
            for kind in installed_packages(self.data_dir)
        }
        stale = set(package_data_files(self.data_dir)) - named
        for name in names:
            path = os.path.join(folder, name)
            try:
                if name.startswith(_PACKAGE_TEMP_PREFIX):
                    if os.path.getmtime(path) < cutoff:
                        os.remove(path)
                elif path in stale:
                    os.remove(path)
            except OSError:
                pass

    @property
    def packages_dir(self) -> str:
        return os.path.join(self.data_dir, PACKAGES_DIR)

    @property
    def packages_sidecar_path(self) -> str:
        return os.path.join(self.packages_dir, PACKAGES_SIDECAR)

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
            "optional": self.package_status(),
        }

    def package_status(self) -> dict[str, object]:
        """Optional data: on or off, and per kind whether a package is
        installed, its size on disk, its listings, and if it matches the
        installed core (only then is it read)."""
        core = self.installed_sha256()
        sidecar = read_package_sidecar(self.data_dir)
        kinds: dict[str, dict[str, object]] = {}
        for kind, entry in installed_packages(self.data_dir).items():
            path = package_file(self.data_dir, kind)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            rows = entry.get("rows")
            kinds[kind] = {
                "size": size,
                "rows": rows if isinstance(rows, int) else 0,
                "active": bool(core)
                and entry.get("core_sha256") == core
                and size == entry.get("uncompressed_size")
                and self._optional_enabled(),
                "installed_at": entry.get("installed_at"),
            }
        return {
            "enabled": self._optional_enabled(),
            "packages": kinds,
            "last_check": sidecar.get("last_check"),
            "last_error": sidecar.get("last_error"),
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
            previous = active_package_path(self.data_dir, PACKAGE_KIND_GALLERY)
            result = self._check(force, allow_network_once=allow_network_once)
            if result.get("updated") or previous != active_package_path(
                self.data_dir, PACKAGE_KIND_GALLERY
            ):
                self._gallery_changed()
            return result
        finally:
            with self._lock:
                self._checking = False

    def _gallery_changed(self) -> None:
        if self._on_gallery_changed is not None:
            try:
                _ = self._on_gallery_changed()
            except Exception as exc:
                print(f"[wLib] Catalog gallery callback failed: {exc}")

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
        manifest: dict[str, object] | None = None
        try:
            if allow_network_once:
                with explicit_network_scope():
                    updated, manifest = self._update(sidecar, allow_network_once=True)
            else:
                updated, manifest = self._update(sidecar, allow_network_once=False)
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
        result: dict[str, object] = {"success": True, "updated": updated}
        if self._optional_enabled():
            if allow_network_once:
                with explicit_network_scope():
                    result["optional"] = self._update_packages(
                        manifest_url(), manifest, allow_network_once=True
                    )
            else:
                result["optional"] = self._update_packages(
                    manifest_url(), manifest, allow_network_once=False
                )
        return result

    def _write_sidecar_if_enabled(self, sidecar: Mapping[str, object]) -> None:
        # Turning the setting off saves it and then calls remove(). Checking
        # and writing under the same lock stops a write after that removal.
        with self._files_lock:
            if self._enabled():
                self._write_sidecar(sidecar)

    def installed_sha256(self) -> str:
        """SHA-256 of the installed snapshot, or "" when none is installed."""
        return installed_core_sha256(self.data_dir)

    def _fetch_manifest(
        self, url: str, *, allow_network_once: bool = False
    ) -> dict[str, object]:
        if not self._may_dispatch(allow_network_once=allow_network_once):
            raise CatalogError("Local only is enabled")
        _validate_request_url(url)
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
    ) -> tuple[bool, dict[str, object]]:
        """Install the manifest's snapshot when it differs; return whether it
        did, and the manifest."""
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
                        return False, manifest
                    if recorded == on_disk:
                        return False, manifest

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
                return False, manifest
            _replace_retrying(db_tmp, self.catalog_path)
            self._sync_dir()
            if not self._enabled():
                # The setting was turned off while this check was finishing.
                # Do not leave a catalog we just installed behind.
                _remove(self.catalog_path)
                return False, manifest
        finally:
            _remove(xz_tmp)
            _remove(db_tmp)
        sidecar["manifest"] = manifest
        sidecar[SIDECAR_DB_SHA256] = db_digest
        return True, manifest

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
        """Delete the local catalog and its optional data; used when the
        setting is turned off."""
        with self._files_lock:
            self._remove_packages_locked()
            _remove(self.catalog_path)
            _remove(self.sidecar_path)
        self._gallery_changed()

    # Optional packages -------------------------------------------------

    def remove_packages(self) -> None:
        """Delete every optional package; the core catalog stays."""
        with self._files_lock:
            self._remove_packages_locked()
        self._gallery_changed()

    def _remove_packages_locked(self) -> None:
        if _linked_folder(self.packages_dir):
            return
        # The sidecar goes first: without it nothing reads the files, even if
        # Windows keeps one open; the next start deletes a leftover file.
        _remove(self.packages_sidecar_path)
        for path in package_data_files(self.data_dir):
            try:
                _remove_retrying(path)
            except OSError:
                pass
        try:
            os.rmdir(self.packages_dir)
        except OSError:
            pass

    def _write_package_sidecar(self, data: Mapping[str, object]) -> None:
        if _linked_folder(self.packages_dir):
            raise OSError("The catalog package folder is a link")
        os.makedirs(self.packages_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=self.packages_dir, prefix=_PACKAGE_TEMP_PREFIX, suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(dict(data), handle, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            _replace_retrying(tmp, self.packages_sidecar_path)
        except BaseException:
            _remove(tmp)
            raise

    def _package_allowed(self, *, allow_network_once: bool) -> bool:
        return (
            self._enabled()
            and self._optional_enabled()
            and self._may_dispatch(allow_network_once=allow_network_once)
        )

    def _update_packages(
        self,
        url: str,
        manifest: Mapping[str, object] | None,
        *,
        allow_network_once: bool = False,
    ) -> dict[str, object]:
        """Install, rebind or drop each optional package for the active core.

        Never raises and never touches the core: a failure keeps the last
        verified package of that kind and records the error.
        """
        installed: list[str] = []
        error = ""
        for kind in sorted(PACKAGE_KINDS):
            try:
                if self._update_package(
                    url, manifest or {}, kind, allow_network_once=allow_network_once
                ):
                    installed.append(kind)
            except PackageCancelled:
                return {"success": True, "installed": installed, "cancelled": True}
            except (
                CatalogError,
                OSError,
                EOFError,
                ValueError,
                sqlite3.Error,
                lzma.LZMAError,
            ) as exc:
                error = str(exc) or type(exc).__name__
        with self._files_lock:
            if self._optional_enabled() and self._enabled():
                sidecar = read_package_sidecar(self.data_dir)
                sidecar["last_check"] = _utc_now(self._clock)
                sidecar["last_error"] = error or None
                try:
                    self._write_package_sidecar(sidecar)
                except OSError as exc:
                    error = error or str(exc) or "Could not save optional data status"
        if error:
            return {"success": False, "installed": installed, "error": error}
        return {"success": True, "installed": installed}

    def _update_package(
        self,
        url: str,
        manifest: Mapping[str, object],
        kind: str,
        *,
        allow_network_once: bool,
    ) -> bool:
        """Return True when a new package file was activated."""
        core = self.installed_sha256()
        wanted = next(
            (
                item
                for item in package_descriptors(manifest)
                if item.kind == kind and core and item.core_sha256 == core
            ),
            None,
        )
        current = installed_packages(self.data_dir).get(kind)
        path = package_file(self.data_dir, kind)
        if wanted is None:
            # Withdrawn, or built for another core: it would never be read.
            if current is not None:
                with self._files_lock:
                    self._drop_package_locked(kind)
            return False
        if (
            current is not None
            and current.get("sha256") == wanted.sha256
            and os.path.isfile(path)
        ):
            try:
                same = _file_sha256(path) == current.get("db_sha256")
            except OSError:
                same = False
            if not same:
                # Never keep serving bytes that failed local verification,
                # even if fetching their replacement also fails.
                with self._files_lock:
                    self._drop_package_locked(kind)
            elif current.get("uncompressed_size") == wanted.uncompressed_size:
                if current.get("core_sha256") != core:
                    # The manifest declares these verified bytes for the new
                    # core: no download, only the binding changes.
                    with self._files_lock:
                        if (
                            not self._package_allowed(
                                allow_network_once=allow_network_once
                            )
                            or self.installed_sha256() != core
                            or not os.path.isfile(path)
                        ):
                            raise PackageCancelled(
                                "The catalog changed during verification"
                            )
                        self._record_package_locked(
                            kind, {**current, "core_sha256": core}
                        )
                return False
        self._install_package(url, wanted, allow_network_once=allow_network_once)
        return True

    def _install_package(
        self, url: str, wanted: PackageDescriptor, *, allow_network_once: bool
    ) -> None:
        if not self._package_allowed(allow_network_once=allow_network_once):
            raise PackageCancelled("Optional catalog data is off")
        source = package_url(url, wanted.path)
        if _linked_folder(self.packages_dir):
            raise OSError("The catalog package folder is a link")
        os.makedirs(self.packages_dir, exist_ok=True)
        xz_fd, xz_tmp = tempfile.mkstemp(
            dir=self.packages_dir, prefix=_PACKAGE_TEMP_PREFIX, suffix=".xz"
        )
        try:
            db_fd, db_tmp = tempfile.mkstemp(
                dir=self.packages_dir, prefix=_PACKAGE_TEMP_PREFIX, suffix=".db"
            )
        except BaseException:
            os.close(xz_fd)
            _remove(xz_tmp)
            raise
        os.close(db_fd)
        try:
            with os.fdopen(xz_fd, "wb") as target:
                self._download_package(
                    source, target, wanted, allow_network_once=allow_network_once
                )
            db_digest = self._decompress(
                xz_tmp,
                db_tmp,
                min(wanted.uncompressed_size, MAX_PACKAGE_UNCOMPRESSED_BYTES),
            )
            if os.path.getsize(db_tmp) != wanted.uncompressed_size:
                raise CatalogError(
                    "The optional catalog data expanded to the wrong size"
                )
            _verify_package(db_tmp, wanted.kind)
            with self._files_lock:
                # Check again at replacement: the user may have switched it
                # off, Local only may be on, or a new core may have landed.
                if not self._package_allowed(allow_network_once=allow_network_once):
                    raise PackageCancelled("Optional catalog data is off")
                if self.installed_sha256() != wanted.core_sha256:
                    raise PackageCancelled("The catalog changed during the download")
                # Stage immutable bytes beside the previous generation. The
                # sidecar replace is the commit point, even on Windows where
                # readers can keep the previous database open.
                old = package_file(self.data_dir, wanted.kind)
                target = _package_path(self.data_dir, wanted.kind, wanted.sha256)
                _replace_retrying(db_tmp, target)
                try:
                    self._record_package_locked(
                        wanted.kind,
                        {
                            "sha256": wanted.sha256,
                            "db_sha256": db_digest,
                            "core_sha256": wanted.core_sha256,
                            "size": wanted.size,
                            "uncompressed_size": wanted.uncompressed_size,
                            "rows": wanted.rows,
                            "installed_at": _utc_now(self._clock),
                        },
                    )
                except OSError:
                    if target != old:
                        _remove(target)
                    raise
                if target != old:
                    try:
                        _remove_retrying(old)
                    except OSError:
                        pass  # Stale files are retried at startup.
        finally:
            _remove(xz_tmp)
            _remove(db_tmp)

    def _download_package(
        self,
        url: str,
        target: _Writable,
        wanted: PackageDescriptor,
        *,
        allow_network_once: bool,
    ) -> None:
        hasher = hashlib.sha256()
        received = 0
        with closing(self._opener(url, self._headers())) as response:
            while chunk := response.read(_CHUNK):
                if not self._package_allowed(allow_network_once=allow_network_once):
                    raise PackageCancelled("Optional catalog data is off")
                received += len(chunk)
                if received > wanted.size:
                    raise CatalogError(
                        "The optional catalog data is larger than the manifest says"
                    )
                hasher.update(chunk)
                _ = target.write(chunk)
        if received != wanted.size:
            raise CatalogError("The optional catalog data download was incomplete")
        if hasher.hexdigest() != wanted.sha256:
            raise CatalogError("The optional catalog data failed its checksum")

    def _record_package_locked(self, kind: str, entry: Mapping[str, object]) -> None:
        sidecar = read_package_sidecar(self.data_dir)
        raw = sidecar.get("installed")
        packages = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
        packages[kind] = dict(entry)
        sidecar["installed"] = packages
        self._write_package_sidecar(sidecar)

    def _drop_entry_locked(self, kind: str) -> None:
        sidecar = read_package_sidecar(self.data_dir)
        raw = sidecar.get("installed")
        if isinstance(raw, dict) and kind in raw:
            packages = cast(dict[str, object], raw)
            del packages[kind]
            sidecar["installed"] = packages
            self._write_package_sidecar(sidecar)

    def _drop_package_locked(self, kind: str) -> None:
        path = package_file(self.data_dir, kind)
        self._drop_entry_locked(kind)
        try:
            _remove_retrying(path)
        except OSError:
            pass  # unread without its entry; the next start deletes it


def _remove_retrying(path: str) -> None:
    """Delete a file, waiting out a reader on Windows (see _replace_retrying)."""
    deadline = time.monotonic() + REPLACE_RETRY_SECONDS
    while True:
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if not _ON_WINDOWS or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _verify_package(path: str, kind: str) -> None:
    """A readable SQLite file of this kind and a supported format, with every
    table a reader uses."""
    try:
        conn = sqlite3.connect(
            f"{Path(os.path.abspath(path)).as_uri()}?mode=ro", uri=True
        )
        try:
            check = cast(
                tuple[str] | None, conn.execute("PRAGMA quick_check").fetchone()
            )
            tables = {
                str(row[0])
                for row in cast(
                    list[tuple[object]],
                    conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall(),
                )
            }
            if kind == PACKAGE_KIND_GALLERY and GALLERY_PACKAGE_TABLES <= tables:
                # Compile the reader's projections before replacing a good package.
                _ = conn.execute(
                    "SELECT asset_id, provider, role, url FROM gallery_assets LIMIT 0"
                )
                _ = conn.execute(
                    "SELECT provider, listing_id, revision, position, asset_id FROM gallery_listings LIMIT 0"
                )
            if kind == PACKAGE_KIND_RELEASES and RELEASE_PACKAGE_TABLES <= tables:
                _ = conn.execute(
                    "SELECT provider, release_id, data FROM release_evidence LIMIT 0"
                )
                _ = conn.execute(
                    "SELECT provider, listing_id, release_id, rtype FROM release_listings LIMIT 0"
                )
            meta = (
                dict(
                    cast(
                        list[tuple[str, str]],
                        conn.execute("SELECT key, value FROM meta").fetchall(),
                    )
                )
                if "meta" in tables
                else {}
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise CatalogError(
            "The optional catalog data is not a readable database"
        ) from exc
    if check is None or check[0] != "ok":
        raise CatalogError("The optional catalog data failed its integrity check")
    version = meta.get(META_PACKAGE_FORMAT, "")
    if (
        meta.get(META_PACKAGE_KIND) != kind
        or version not in {str(v) for v in SUPPORTED_PACKAGE_FORMATS}
        or not _PACKAGE_TABLES.get(kind, frozenset({""})) <= tables
    ):
        raise CatalogError("The optional catalog data does not match its manifest")
