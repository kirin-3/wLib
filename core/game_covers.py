# SPDX-License-Identifier: GPL-3.0-or-later
"""Device-only, bounded image storage; names never contain source game data."""

from __future__ import annotations

import hashlib
import io
import logging
import threading
import time
import os
import re
import secrets
import sqlite3
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from collections import OrderedDict
from typing import BinaryIO
from collections.abc import Callable, Iterable, Mapping
from uuid import uuid4

from core import database, lewdcorner
from core.data_folder import make_data_folder
from core.image_validation import (
    MAX_COVER_SIZE as MAX_COVER_SIZE,
    MAX_TYPE_BOX_SIZE as MAX_TYPE_BOX_SIZE,
    UNSUPPORTED_IMAGE,
    COVER_TYPES as COVER_TYPES,
    image_looks_complete as image_looks_complete,
    inspect_image as _inspect_image,
    validate_image_bytes as validate_image_bytes,
)
from core.messages import msg
from core.own_covers import CoverPicture, OwnCover

COVER_NAME_RE = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp|gif|avif)\Z")
# Covers of games that a sync or a restored library copy removed wait here as
# "<sync uid>.<extension>" while a kept library copy names the game.
HELD_FOLDER = "held"
# Device-local copies of LC screenshots in the cover cache folder.
LC_COPY_RE = re.compile(r"lc-([0-9a-f]{32})\.(jpg|png|webp|gif|avif)\Z")
LC_KEY_RE = re.compile(r"[0-9a-f]{32}\Z")
# Copies no library game shows (Discover previews) are kept until unused this
# long, and at most this much of them, least recently used deleted first.
# "Used" is the file's mtime: a new copy, or a serve that touches it.
LC_COPY_MAX_AGE_SECONDS = 30 * 24 * 3600
LC_COPY_MAX_OTHER_BYTES = 500 * 1024 * 1024
# A served copy whose mtime is older than this gets a new one.
LC_COPY_TOUCH_AFTER_SECONDS = 24 * 3600
# A failed LC screenshot fetch is not tried again for this long.
LC_FAILURE_RETRY_SECONDS = 24 * 3600


def covers_dir() -> Path:
    return Path(database.DATA_DIR, "covers")


def _child_entry(folder: Path, name: str) -> tuple[Path, os.stat_result | None] | None:
    """``folder / name`` and its stat (links followed; None when missing).

    None when the path leaves ``folder``. ``folder`` must be resolved, and
    ``name`` must already match a strict name pattern (no separators, no
    ``..``). Then only the last part can be a link, so one ``lstat`` decides;
    the full ``resolve()`` check runs only for links. A missing file gives its
    path, as a non-strict ``resolve()`` would."""
    path = folder / name
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return path, None
    except OSError:
        pass
    else:
        if not stat.S_ISLNK(info.st_mode):
            return path, info
    if path.resolve().parent != folder:
        return None
    try:
        return path, os.stat(path)
    except OSError:
        return path, None


def child_in_folder(folder: Path, name: str) -> Path | None:
    """``folder / name`` when it stays in ``folder``, else None (see ``_child_entry``)."""
    entry = _child_entry(folder, name)
    return None if entry is None else entry[0]


def child_file(folder: Path, name: str) -> tuple[Path, os.stat_result] | None:
    """``folder / name`` and its stat when it is a regular file that stays in
    ``folder``; same rules as ``child_in_folder``."""
    entry = _child_entry(folder, name)
    if entry is None or entry[1] is None or not stat.S_ISREG(entry[1].st_mode):
        return None
    return entry[0], entry[1]


def cover_path(name: object, *, folder: Path | None = None) -> Path | None:
    """A local cover file path; ``folder`` is the resolved covers folder, if known."""
    if not isinstance(name, str) or not COVER_NAME_RE.fullmatch(name):
        return None
    return child_in_folder(folder or covers_dir().resolve(), name)


def cover_file(
    name: object, *, folder: Path | None = None
) -> tuple[Path, os.stat_result] | None:
    """A local cover that exists as a regular file, with its stat."""
    if not isinstance(name, str) or not COVER_NAME_RE.fullmatch(name):
        return None
    return child_file(folder or covers_dir().resolve(), name)


def _open_image_source(path: str | Path) -> BinaryIO:
    """Open a regular file for reading; reject FIFOs/devices before touching them.

    Opening a FIFO for reading blocks until a writer appears, which would hang
    the bridge thread (a picked file, or a cover path in an imported backup).
    O_NONBLOCK makes the open itself safe, then the fstat check rejects
    anything that is not a regular file.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(os.fspath(path), flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(UNSUPPORTED_IMAGE)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def open_image_source(path: str | Path) -> BinaryIO:
    """A regular file to read an image from (also for core/user_screenshots.py)."""
    return _open_image_source(path)


def read_cover_preview(path: str) -> tuple[bytes, int]:
    """Read a single regular file snapshot for staging and confirmed copies."""
    with _open_image_source(path) as stream:
        stamp = os.fstat(stream.fileno()).st_mtime_ns
        data = stream.read(MAX_COVER_SIZE + 1)
    if len(data) > MAX_COVER_SIZE:
        raise ValueError(msg("game.screenshots.image_is_larger_than_20"))
    return data, stamp


def cover_file_problem(exc: OSError | ValueError) -> str:
    """Why an image file cannot be used, in plain words."""
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return msg("game.message.file_not_found")
    if isinstance(exc, OSError):
        return msg("game.message.cover_file_cannot_read")
    return str(exc)


def validate_cover_file(path: str | Path) -> str:
    with _open_image_source(path) as stream:
        extension, _ = _inspect_image(stream)
        return extension


def store_image(source: BinaryIO, folder: Path, stem: str = "") -> str:
    """Check an image and store it in ``folder`` under a random name (or ``stem``).

    The one place for the type check, the 20 MiB limit and the atomic write of
    covers and of the user's own screenshots (core/user_screenshots.py)."""
    make_data_folder(database.DATA_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        extension, header = _inspect_image(source)
        name = f"{stem or uuid4().hex}.{extension}"
        with tempfile.NamedTemporaryFile(
            dir=folder, prefix=".cover-", delete=False
        ) as dest:
            temp_name = dest.name
            _ = dest.write(header)
            total = len(header)
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_COVER_SIZE:
                    raise ValueError(msg("game.screenshots.image_is_larger_than_20"))
                _ = dest.write(chunk)
        os.replace(temp_name, folder / name)
        temp_name = None
        return name
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)


def read_picture(name: object) -> CoverPicture | None:
    """The checksum, type and size of a local cover file, or None without one."""
    found = cover_file(name)
    if found is None:
        return None
    try:
        with open_image_source(found[0]) as source:
            data = source.read(MAX_COVER_SIZE + 1)
    except (OSError, ValueError):
        return None
    if not data or len(data) > MAX_COVER_SIZE:
        return None
    return CoverPicture(
        hashlib.sha256(data).hexdigest(), found[0].suffix.lstrip("."), len(data)
    )


def delete_cover_file(name: object) -> None:
    path = cover_path(name)
    if path is not None:
        path.unlink(missing_ok=True)


def held_covers_dir() -> Path:
    return covers_dir() / HELD_FOLDER


def _held_covers() -> dict[str, Path]:
    """The held covers by the sync uid of their game."""
    try:
        entries = list(held_covers_dir().iterdir())
    except OSError:
        return {}
    return {
        entry.stem: entry for entry in entries if COVER_NAME_RE.fullmatch(entry.name)
    }


def held_cover_uids() -> list[str]:
    return list(_held_covers())


def drop_cover_file(name: object) -> None:
    """Delete a cover; one that another program has open on Windows stays."""
    try:
        delete_cover_file(name)
    except OSError as exc:
        print(f"[wLib] Failed to delete a cover that no game uses: {exc}")


def hold_cover_file(name: object, sync_uid: str) -> None:
    """Keep the cover of a removed game; without a uid or a file it is deleted.

    Never raises for a file problem: the covers of other games must go on.
    """
    path = cover_path(name)
    if path is None:
        return
    held = f"{sync_uid}{path.suffix}"
    if not COVER_NAME_RE.fullmatch(held):
        drop_cover_file(name)
        return
    folder = held_covers_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for extension in COVER_TYPES:
            (folder / f"{sync_uid}.{extension}").unlink(missing_ok=True)
        try:
            os.replace(path, folder / held)
        except PermissionError:
            # Windows moves no file that another program has open, but it can
            # usually be read.
            with open_image_source(path) as source:
                changed = os.fstat(source.fileno()).st_mtime_ns
                _ = store_image(source, folder, sync_uid)
            os.utime(folder / held, ns=(changed, changed))
            drop_cover_file(name)
    except FileNotFoundError:
        return
    except (OSError, ValueError) as exc:
        print(f"[wLib] Failed to keep the cover of a removed game: {exc}")
        drop_cover_file(name)


def take_held_covers(games: Iterable[Mapping[str, object]]) -> None:
    """Give games that came back their own covers again."""
    held = _held_covers()
    if not held:
        return
    for game in games:
        path = held.get(str(game.get("sync_uid") or ""))
        if path is None or game.get("cover_local"):
            continue
        name = f"{uuid4().hex}{path.suffix}"
        try:
            try:
                os.replace(path, covers_dir() / name)
            except PermissionError:
                # Open in another program on Windows: the held file stays and
                # goes with the library copies.
                with open_image_source(path) as source:
                    changed = os.fstat(source.fileno()).st_mtime_ns
                    name = store_image(source, covers_dir())
                # The time of a cover file is the time it was chosen.
                os.utime(covers_dir() / name, ns=(changed, changed))
        except (OSError, ValueError) as exc:
            print(f"[wLib] Failed to give a game its cover back: {exc}")
            continue
        try:
            _ = database.set_game_local_cover(int(str(game["id"])), name)
        except (ValueError, sqlite3.Error):
            os.replace(covers_dir() / name, path)
            raise


def prune_held_covers(keep_uids: set[str]) -> None:
    """Delete held covers whose game no kept library copy names."""
    for uid, path in _held_covers().items():
        if uid not in keep_uids:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue


def set_cover(game_id: int, path: str | bytes) -> str:
    if isinstance(path, bytes):
        with io.BytesIO(path) as source:
            name = store_image(source, covers_dir())
    else:
        name = copy_cover_file(path)
    try:
        old = database.set_game_local_cover(
            game_id, name, picture=picture_to_share(name), chosen=True
        )
    except Exception:
        delete_cover_file(name)
        raise
    delete_cover_file(old)
    return name


def receive_cover(game_id: int, data: bytes, cover: OwnCover) -> bool:
    """Put a checked picture from another computer in place.

    False when the game has another own cover by now."""
    with io.BytesIO(data) as source:
        name = store_image(source, covers_dir())
    try:
        # The time of a cover file is the time it was chosen. The half millisecond
        # keeps a file system that rounds from giving an earlier one.
        chosen = round(datetime.fromisoformat(cover.changed_at).timestamp() * 1000)
        stamp = chosen * 1_000_000 + 500_000
        os.utime(covers_dir() / name, ns=(stamp, stamp))
        unused = database.receive_own_cover(game_id, name, cover)
    except Exception:
        drop_cover_file(name)
        raise
    drop_cover_file(unused)
    return unused != name


def drop_removed_cover(game_id: int, cover: OwnCover) -> None:
    """Another computer removed the cover of this game."""
    drop_cover_file(database.receive_own_cover(game_id, None, cover))


def picture_to_share(
    name: str, connection: sqlite3.Connection | None = None
) -> CoverPicture | None:
    """What a new cover file holds, worked out only while own covers sync."""
    return read_picture(name) if database.own_covers_synced(connection) else None


def clear_cover(game_id: int) -> None:
    delete_cover_file(database.clear_game_local_cover(game_id, chosen=True))


def copy_cover_file(path: str | Path) -> str:
    with _open_image_source(path) as source:
        return store_image(source, covers_dir())


def cache_covers_dir() -> Path:
    return covers_dir() / "cache"


def cached_cover_path(name: object, *, folder: Path | None = None) -> Path | None:
    """A cached cover file path; ``folder`` is the resolved cache folder, if known."""
    if not isinstance(name, str) or not COVER_NAME_RE.fullmatch(name):
        return None
    return child_in_folder(folder or cache_covers_dir().resolve(), name)


def cached_cover_file(
    name: object, *, folder: Path | None = None
) -> tuple[Path, os.stat_result] | None:
    """A cached cover that exists as a regular file, with its stat."""
    if not isinstance(name, str) or not COVER_NAME_RE.fullmatch(name):
        return None
    return child_file(folder or cache_covers_dir().resolve(), name)


def store_cached_cover(data: bytes) -> str:
    with io.BytesIO(data) as source:
        return store_image(source, cache_covers_dir())


def delete_cached_cover(name: object) -> None:
    path = cached_cover_path(name)
    if path is not None:
        path.unlink(missing_ok=True)


def lc_image_key(url: str) -> str:
    """The local key of an LC image URL: 32 hex characters of its SHA-256."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


def lc_copy_file(key: str) -> Path | None:
    """The cached copy of an LC screenshot, when one exists as a regular file."""
    if not LC_KEY_RE.fullmatch(key):
        return None
    folder = cache_covers_dir().resolve()
    for extension in COVER_TYPES:
        entry = child_file(folder, f"lc-{key}.{extension}")
        if entry is not None:
            return entry[0]
    return None


def store_lc_copy(key: str, data: bytes) -> Path:
    if not LC_KEY_RE.fullmatch(key):
        raise ValueError(msg("internal.game_covers.invalid_lewdcorner_image_key"))
    with io.BytesIO(data) as source:
        return cache_covers_dir() / store_image(source, cache_covers_dir(), f"lc-{key}")


def fetch_lc_image(url: str, *, background: bool) -> bytes:
    """An LC image through the browser extension; wLib never requests LC itself.

    Raises ``BridgeUnavailable`` when no extension can fetch LC images, and
    ``ValueError`` or ``BridgeFailed`` for an answer that is not an image."""
    from core import extension_bridge

    answer = extension_bridge.fetch_image(url, background=background)
    content_type = answer.content_type.split(";", 1)[0].strip().lower()
    if answer.status != 200:
        raise ValueError(
            msg("game.message.lewdcorner_answered_http", status=answer.status)
        )
    if content_type not in COVER_TYPES.values():
        raise ValueError(
            msg(
                "internal.game_covers.lewdcorner_answered_not_image",
                content_type=content_type
                or msg("internal.game_covers.no_content_type"),
            )
        )
    if not answer.body or len(answer.body) > MAX_COVER_SIZE:
        raise ValueError(msg("game.message.lewdcorner_image_empty_or_larger"))
    _ = validate_image_bytes(answer.body)
    if not image_looks_complete(answer.body):
        raise ValueError(msg("game.message.lewdcorner_image_cut_off"))
    return answer.body


class LcImageKeys:
    """Bounded in-memory ``key -> LC URL`` map for local screenshot addresses.

    Only ``get_game_screenshots`` and ``get_discover_screenshots`` fill it,
    so another local program cannot make wLib fetch an LC URL of its choice. The keys are random for each
    app session (one per URL), not ``lc_image_key``: that hash names the disk
    copy, and a program that knows the URL could work it out and read the
    image without a pairing token."""

    LIMIT: int = 500

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._urls: OrderedDict[str, str] = OrderedDict()
        self._keys: dict[str, str] = {}

    def add(self, url: str) -> str:
        with self._lock:
            key = self._keys.get(url)
            if key is None:
                key = secrets.token_hex(16)
                self._keys[url] = key
            self._urls[key] = url
            self._urls.move_to_end(key)
            while len(self._urls) > self.LIMIT:
                _, old_url = self._urls.popitem(last=False)
                _ = self._keys.pop(old_url, None)
        return key

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._urls.get(key)


class LcImageFailures:
    """Bounded in-memory ``LC URL -> monotonic retry time`` map of screenshot
    fetches LC answered with no usable image, for this app session only.

    Keyed by URL, so new catalog URLs are never blocked by old entries."""

    LIMIT: int = 2000

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._retry_at: OrderedDict[str, float] = OrderedDict()

    def add(self, url: str) -> None:
        with self._lock:
            self._retry_at[url] = time.monotonic() + LC_FAILURE_RETRY_SECONDS
            self._retry_at.move_to_end(url)
            while len(self._retry_at) > self.LIMIT:
                _ = self._retry_at.popitem(last=False)

    def active(self, url: str) -> bool:
        """True while the URL must not be fetched again."""
        with self._lock:
            retry_at = self._retry_at.get(url)
            if retry_at is None:
                return False
            if time.monotonic() >= retry_at:
                del self._retry_at[url]
                return False
            return True


LC_IMAGE_ADDRESS = "http://127.0.0.1:8183/lc-images/"

RETRY_BASE_SECONDS = 15 * 60
RETRY_MAX_SECONDS = 24 * 60 * 60
ERROR_RETRY_SECONDS = 60


class CoverCacheService:
    def __init__(
        self,
        on_change: Callable[[], None] | None = None,
        lc_screenshot_urls: Callable[[], Iterable[str]] | None = None,
        on_lc_cover: Callable[[], None] | None = None,
    ) -> None:
        self.on_change: Callable[[], None] | None = on_change
        # Called after an LC cover copy is saved: until the window reloads the
        # library, it shows the placeholder (it never loads the LC URL).
        self.on_lc_cover: Callable[[], None] | None = on_lc_cover
        # Every LC screenshot URL a library game shows; copies of others are deleted.
        self.lc_screenshot_urls: Callable[[], Iterable[str]] | None = lc_screenshot_urls
        self.disabled: bool = False
        self._stop: threading.Event = threading.Event()
        self._wake: threading.Event = threading.Event()
        self._store_lock: threading.Lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # url -> (failures, monotonic time it may be tried again)
        self._failed: dict[str, tuple[int, float]] = {}
        # Monotonic time background LC fetches may start again after the hourly limit.
        self._lc_resume_at: float = 0.0
        # Upper bound of the bytes of LC copies no library game shows: the real
        # total after a sweep, plus every copy stored since.
        self._lc_other_bytes: int = 0
        self._lc_cap_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None and not self._stop.is_set():
            self._thread = threading.Thread(
                target=self._run, name="cover-cache", daemon=True
            )
            self._thread.start()
            self.wake()

    def wake(self) -> None:
        if not self.disabled:
            self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def status(self) -> dict[str, object]:
        with self._store_lock:
            sizes: list[int] = []
            for name in database.referenced_cover_cache_names():
                path = cached_cover_path(name)
                try:
                    if path is not None and path.is_file():
                        sizes.append(path.stat().st_size)
                except OSError:
                    pass
            for path in self._lc_copies():
                try:
                    sizes.append(path.stat().st_size)
                except OSError:
                    pass
            return {
                "success": True,
                "count": len(sizes),
                "bytes": sum(sizes),
                "running": bool(
                    self._thread and self._thread.is_alive() and not self.disabled
                ),
            }

    def purge(self) -> None:
        with self._store_lock:
            self.disabled = True
            database.clear_game_cover_cache()
            if cache_covers_dir().exists():
                for path in cache_covers_dir().iterdir():
                    if path.is_file() or path.is_symlink():
                        path.unlink(missing_ok=True)
            self._lc_other_bytes = 0

    def delete_game(self, game_id: int) -> None:
        with self._store_lock:
            game = database.get_game(game_id)
            database.delete_game(game_id)
            if game:
                # The row is gone; a stale cache file must not fail the removal.
                try:
                    delete_cached_cover(game.get("cover_cache"))
                except OSError as exc:
                    logging.getLogger(__name__).warning(
                        "Could not delete cached cover of game %s: %s", game_id, exc
                    )

    @staticmethod
    def _lc_copies() -> list[Path]:
        folder = cache_covers_dir()
        if not folder.exists():
            return []
        return [
            path
            for path in folder.iterdir()
            if LC_COPY_RE.fullmatch(path.name) and path.is_file()
        ]

    def _sweep(self) -> None:
        with self._store_lock:
            names = database.referenced_cover_cache_names()
            if cache_covers_dir().exists():
                for path in cache_covers_dir().iterdir():
                    if LC_COPY_RE.fullmatch(path.name):
                        continue
                    if path.name not in names and (path.is_file() or path.is_symlink()):
                        path.unlink(missing_ok=True)
        self._sweep_lc_copies()

    def _library_lc_keys(self) -> set[str] | None:
        """Disk keys of every LC screenshot a library game shows; None when unknown."""
        if self.lc_screenshot_urls is None:
            return None
        return {
            lc_image_key(url)
            for url in self.lc_screenshot_urls()
            if lewdcorner.fetchable_image_url(url)
        }

    def _trim_lc_copies(self, library: set[str], *, by_age: bool) -> int:
        """Delete LC copies no library game shows: with `by_age`, those unused
        for `LC_COPY_MAX_AGE_SECONDS`; then the least recently used until they
        total at most `LC_COPY_MAX_OTHER_BYTES`. Returns their remaining total.
        The caller holds the store lock."""
        others: list[tuple[float, int, Path]] = []
        for path in self._lc_copies():
            match = LC_COPY_RE.fullmatch(path.name)
            if match is None or match.group(1) in library:
                continue
            try:
                info = path.stat()
            except OSError:
                continue
            others.append((info.st_mtime, info.st_size, path))
        if by_age:
            oldest = time.time() - LC_COPY_MAX_AGE_SECONDS
            for _mtime, _size, path in [item for item in others if item[0] < oldest]:
                path.unlink(missing_ok=True)
            others = [item for item in others if item[0] >= oldest]
        others.sort(key=lambda item: item[0])
        total = sum(size for _mtime, size, _path in others)
        for _mtime, size, path in others:
            if total <= LC_COPY_MAX_OTHER_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= size
        return total

    def _sweep_lc_copies(self) -> None:
        """Delete old LC screenshot copies that no library game shows, and keep
        those within the size cap."""
        library = self._library_lc_keys()
        if library is None:
            return
        with self._store_lock:
            self._lc_other_bytes = self._trim_lc_copies(library, by_age=True)

    def _cap_lc_copies(self) -> None:
        """The size cap pass during a session, on a worker thread."""
        try:
            library = self._library_lc_keys()
            if library is None:
                return
            with self._store_lock:
                if not self.disabled:
                    self._lc_other_bytes = self._trim_lc_copies(library, by_age=False)
        except Exception:
            logging.getLogger(__name__).exception("LC screenshot copy cap failed")

    def store_lc_screenshot(self, key: str, data: bytes) -> Path | None:
        """Keep a copy of a fetched LC screenshot; None after a purge turned the cache off.

        When the copies may pass the size cap, a worker thread checks them."""
        with self._store_lock:
            if self.disabled:
                return None
            path = store_lc_copy(key, data)
            self._lc_other_bytes += len(data)
            if self._lc_other_bytes <= LC_COPY_MAX_OTHER_BYTES or (
                self._lc_cap_thread is not None and self._lc_cap_thread.is_alive()
            ):
                return path
            self._lc_cap_thread = threading.Thread(
                target=self._cap_lc_copies, name="lc-copy-cap", daemon=True
            )
            self._lc_cap_thread.start()
            return path

    @staticmethod
    def _automatic_fetch_allowed(url: str) -> bool:
        """True when Local only and the URL's site allow an unattended fetch."""
        from core.network_policy import request_allowed

        allowed, _code, _message = request_allowed(url=url)
        return allowed

    def _fill(self) -> None:
        from core import extension_bridge
        from core.scraper import f95_get_bytes
        from core.source_choices import local_only

        if local_only():
            # Local copies stay readable; nothing is fetched, nothing counts
            # as a failure, and no retry timer runs. Leaving Local only wakes
            # the cache again.
            self._failed.clear()
            return

        # URLs still waiting on a retry; a failure for any other URL (the game
        # was removed or its cover changed) is dropped after the pass, or its
        # past retry time would wake the loop every second.
        waiting: set[str] = set()
        # LC covers go after the F95 ones, so LC pacing never delays them.
        lc_work: list[tuple[int, str]] = []
        from core.sources.field_state import blocked_cover, unavailable_origins

        from core.artwork import (
            ArtworkRef,
            CONTENT_ALL_AGES,
            content_filter,
            fetch_artwork,
            store_host_provider,
            vndb_cover_classes,
        )

        work = database.get_cover_cache_work()
        origins = database.get_field_origins([int(str(game["id"])) for game in work])
        blocked = unavailable_origins(origins)
        classes = vndb_cover_classes(work, origins)
        filters = content_filter()
        for game in work:
            if self.disabled or self._stop.is_set():
                return
            game_id = int(str(game["id"]))
            if game_id in classes and not filters.allows(classes[game_id]):
                continue
            if blocked_cover(game, origins.get(game_id, {}), blocked):
                continue
            url = str(game.get("cover_image_path") or "")
            with self._store_lock:
                if self.disabled or self._stop.is_set():
                    return
                path = cached_cover_path(game.get("cover_cache"))
                if (
                    url
                    and game.get("cover_cache_url") == url
                    and path is not None
                    and path.is_file()
                ):
                    continue
                delete_cached_cover(game.get("cover_cache"))
                database.clear_game_cover_cache(game_id)
            if not url:
                continue
            if not self._automatic_fetch_allowed(url):
                # A turned-off site (or a Local only switch during the pass):
                # skip without a failure; the cache wakes when the policy changes.
                continue
            if lewdcorner.hosts_url(url):
                # Other LC images (thumbnails, proxy images) are never fetched.
                if lewdcorner.fetchable_image_url(url):
                    lc_work.append((game_id, url))
            elif store := store_host_provider(url):
                ref = ArtworkRef(url, store, classes.get(game_id, CONTENT_ALL_AGES))
                if not self._fetch_and_store(
                    game_id, url, lambda _, ref=ref: fetch_artwork(ref)[0], waiting
                ):
                    return
            elif not self._fetch_and_store(
                game_id, url, lambda url: f95_get_bytes(url, MAX_COVER_SIZE), waiting
            ):
                return
        for index, (game_id, url) in enumerate(lc_work):
            # A missing extension is not a failure: the URL waits, without a
            # timer, until an extension with LC image support connects. The
            # hourly limit is not a failure either: the rest waits for it.
            # Waiting URLs keep their failure counts.
            if (
                time.monotonic() < self._lc_resume_at
                or not extension_bridge.can_fetch_lc_images()
            ):
                waiting.update(url for _game_id, url in lc_work[index:])
                break
            try:
                if not self._fetch_and_store(
                    game_id,
                    url,
                    lambda url: fetch_lc_image(url, background=True),
                    waiting,
                ):
                    return
                if self.on_lc_cover is not None and url not in self._failed:
                    self.on_lc_cover()
            except extension_bridge.LcImageLimitReached as exc:
                self._lc_resume_at = time.monotonic() + max(1.0, exc.retry_in)
                waiting.update(url for _game_id, url in lc_work[index:])
                break
            except extension_bridge.BridgeUnavailable:
                waiting.update(url for _game_id, url in lc_work[index:])
                break
        for url in [url for url in self._failed if url not in waiting]:
            del self._failed[url]

    def _fetch_and_store(
        self,
        game_id: int,
        url: str,
        download: Callable[[str], bytes],
        waiting: set[str],
    ) -> bool:
        """Cache one remote cover; False when the pass must stop (purge or stop).

        Re-raises ``BridgeUnavailable`` and ``LcImageLimitReached``, which
        are not failures of the URL."""
        from core import extension_bridge

        failure = self._failed.get(url)
        if failure is not None and time.monotonic() < failure[1]:
            waiting.add(url)
            return True
        if not self._automatic_fetch_allowed(url):
            return True
        try:
            data = download(url)
            if not image_looks_complete(data):
                # Cached for good otherwise: the URL never changes.
                raise ValueError(msg("common.message.cover_download_cut_off"))
            with self._store_lock:
                if self.disabled or self._stop.is_set():
                    return False
                if not self._automatic_fetch_allowed(url):
                    return True
                name = store_cached_cover(data)
                try:
                    if not database.set_game_cover_cache(game_id, url, name):
                        delete_cached_cover(name)
                    elif self.on_change is not None:
                        self.on_change()
                except Exception:
                    delete_cached_cover(name)
                    raise
            _ = self._failed.pop(url, None)
        except (
            extension_bridge.BridgeUnavailable,
            extension_bridge.LcImageLimitReached,
        ):
            raise
        except Exception as exc:
            if not self._automatic_fetch_allowed(url):
                return True
            count = (failure[0] if failure else 0) + 1
            delay = min(RETRY_BASE_SECONDS * (1 << (count - 1)), RETRY_MAX_SECONDS)
            self._failed[url] = (count, time.monotonic() + delay)
            waiting.add(url)
            logging.getLogger(__name__).info("Cover cache skipped %s: %s", game_id, exc)
        return True

    def _next_retry_in(self) -> float | None:
        from core import extension_bridge
        from core.source_choices import local_only

        if local_only():
            return None

        # LC URLs wait without a timer while no extension can fetch them (its
        # connection wakes the cache), and at least until the hourly limit ends.
        lc_ready = extension_bridge.can_fetch_lc_images()
        dues: list[float] = []
        for url, (_count, due) in self._failed.items():
            if not lewdcorner.hosts_url(url):
                dues.append(due)
            elif lc_ready:
                dues.append(max(due, self._lc_resume_at))
        if lc_ready and self._lc_resume_at > time.monotonic():
            dues.append(self._lc_resume_at)
        if not dues:
            return None
        return max(1.0, min(dues) - time.monotonic())

    def _run(self) -> None:
        log = logging.getLogger(__name__)
        try:
            self._sweep()
        except Exception:
            log.exception("Cover cache sweep failed")
        timeout: float | None = None
        while not self._stop.is_set():
            _ = self._wake.wait(timeout)
            self._wake.clear()
            if self.disabled or self._stop.is_set():
                timeout = None
                continue
            try:
                self._fill()
                timeout = self._next_retry_in()
            except Exception:
                # A database error must not end caching for the session.
                log.exception("Cover cache pass failed")
                timeout = ERROR_RETRY_SECONDS
