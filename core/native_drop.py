# SPDX-License-Identifier: GPL-3.0-or-later
"""Files and folders dropped on the wLib window from the desktop.

The page never learns a host path from a browser drop: a browser gives only a
file name. Instead a Qt event filter on the library WebView takes the drop
before QtWebEngine sees it (so the page never navigates to a dropped file),
keeps only local file URLs and stores their paths under a short-lived,
single-use token. The page gets the token and name-only hints through the
nonblocking UI event dispatcher (`core/ui_events.py`) as `wlib-native-drop`.

The page then asks the bridge to use the token for one target (Library, Add
game, Import folder, Install from archive or an open game's images). The bridge
takes the token (a second use fails), checks the paths again and returns the one
path the target may open, or stages an image that only an explicit apply writes,
as the cover or as a screenshot. Several images dropped on an open game are
copied to its screenshots at once (core/user_screenshots.py). Nothing here
launches, extracts, imports, moves or writes game files.

Only the main window gets the filter; the web game player is its own process
and never imports this module. Qt is imported only inside the receiver class,
so the pure helpers import and test without a display.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
import os
import secrets
import stat
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol, cast, final, override
from urllib.parse import urlsplit

DROP_EVENT = "wlib-native-drop"
# A drop the page does not use in this time is gone.
DROP_TOKEN_TTL_SECONDS = 120.0
MAX_PENDING_DROPS = 16
# More items than this in one drop are refused at once.
MAX_DROP_ITEMS = 64
# A staged cover waits this long for the user to apply it.
STAGED_COVER_TTL_SECONDS = 30 * 60.0
MAX_STAGED_COVERS = 8

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")

# Item kinds, from the file system.
KIND_GAME = "game"
KIND_FOLDER = "folder"
KIND_ARCHIVE = "archive"
KIND_IMAGE = "image"
KIND_MISSING = "missing"
KIND_UNSUPPORTED = "unsupported"

# What each page target accepts.
TARGET_KINDS: dict[str, frozenset[str]] = {
    "library": frozenset({KIND_GAME, KIND_FOLDER, KIND_ARCHIVE}),
    "add_game": frozenset({KIND_GAME, KIND_IMAGE}),
    "import_folder": frozenset({KIND_FOLDER}),
    # A game file only when it can be installed alone; see check_target().
    "install_archive": frozenset({KIND_ARCHIVE, KIND_GAME}),
    "cover": frozenset({KIND_IMAGE}),
}
_TARGET_WANTS = {
    "add_game": "a game file or a cover image",
    "import_folder": "a folder",
    "install_archive": "an archive or a single game file",
    "cover": "an image",
}

NOT_LOCAL_MESSAGE = "Only files and folders on this computer can be dropped."
EXPIRED_MESSAGE = "This drop is no longer valid. Drop the item again."
MIXED_MESSAGE = (
    "Drop one type of item at a time: a game file, a folder, an archive or an image."
)
MULTIPLE_MESSAGE = "Drop one item at a time."
MULTIPLE_FOLDERS_MESSAGE = (
    "Drop one folder at a time. Import folder finds every game inside it."
)
IMAGE_TARGET_MESSAGE = (
    "To use images, open the game and drop them there: one image as the cover "
    "or a screenshot, several as screenshots. You can also use Choose image file… "
    "in its Info tab, or Add beside Screenshots."
)
EDITOR_CHANGED_MESSAGE = (
    "The editor changed after the drop. Nothing was changed. Drop the image again."
)
IMAGE_CHANGED_MESSAGE = "The image changed after the drop. Drop it again."


def _unreadable_message(name: str) -> str:
    return (
        f"wLib cannot read “{name}”. Check that it still exists and that "
        + "wLib has access to its folder."
    )


def _unsupported_message(name: str) -> str:
    return f"“{name}” is not a game file, folder, archive or image that wLib can use."


class LocalUrl(Protocol):
    """The part of `QUrl` that a drop reads."""

    def isLocalFile(self) -> bool: ...  # noqa: N802

    def toLocalFile(self) -> str: ...  # noqa: N802


def paths_from_urls(urls: Iterable[LocalUrl]) -> tuple[list[str], int]:
    """The local paths of dropped URLs, and how many URLs were not local files.

    `QUrl.toLocalFile()` decodes percent escapes and keeps Unicode names; on
    Windows it gives `C:/...`, which `normpath` turns into `C:\\...`.
    """
    paths: list[str] = []
    rejected = 0
    seen: set[str] = set()
    for url in urls:
        try:
            local = url.isLocalFile()
            path = url.toLocalFile() if local else ""
        except Exception:
            local, path = False, ""
        # Qt considers file://server/share a local file. Never touch a
        # network share or resolve a relative path against the process cwd.
        if (
            not local
            or not os.path.isabs(path)
            or "\x00" in path
            or path.replace("\\", "/").startswith("//")
            or (os.name == "nt" and not os.path.splitdrive(path)[0])
        ):
            rejected += 1
            continue
        path = os.path.normpath(path)
        if path not in seen:
            seen.add(path)
            paths.append(path)
    return paths, rejected


def _can_read(path: str, *, folder: bool) -> bool:
    """Whether wLib can really read the item now.

    `os.access()` ignores Windows ACLs (a deny-read entry still reads as
    allowed), so open the file or list the folder instead. Only a regular
    file is opened, so a FIFO never blocks here.
    """
    try:
        if folder:
            with os.scandir(path) as entries:
                _ = next(entries, None)
        else:
            flags = (
                os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
            )
            os.close(os.open(path, flags))
    except (OSError, ValueError):
        return False
    return True


def classify_path(path: str) -> str:
    """What a dropped path is, read from the file system now."""
    from core.archive_formats import is_sfx_part
    from core.archive_install import archive_format
    from core.archive_volumes import volume_set
    from core.game_scan import LAUNCHER_EXTENSIONS

    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return KIND_MISSING
    if stat.S_ISDIR(info.st_mode):
        return KIND_FOLDER if _can_read(path, folder=True) else KIND_MISSING
    if not stat.S_ISREG(info.st_mode):
        return KIND_UNSUPPORTED
    if not _can_read(path, folder=False):
        return KIND_MISSING
    name = os.path.basename(path).lower()
    if is_sfx_part(name):
        # `Game.part1.exe` beside `.part2.rar` is an archive; alone it is a program.
        volumes = volume_set(path)
        return (
            KIND_ARCHIVE
            if volumes is not None and len(volumes.parts) > 1
            else KIND_GAME
        )
    if archive_format(path):
        return KIND_ARCHIVE
    if name.endswith(IMAGE_EXTENSIONS):
        return KIND_IMAGE
    if name.endswith(LAUNCHER_EXTENSIONS) or name.endswith(".appimage"):
        return KIND_GAME
    # A Linux game binary often has no extension; only its mode marks it.
    if os.name != "nt" and "." not in name and info.st_mode & 0o111:
        return KIND_GAME
    return KIND_UNSUPPORTED


@dataclass(frozen=True)
class DropPlan:
    """The one item a drop stands for, or why there is none.

    ``paths`` holds every image when several were dropped on an open game."""

    kind: str = ""
    path: str = ""
    paths: tuple[str, ...] = ()
    error_code: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error_code


def _same_file_key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _archive_set_first(paths: Sequence[str]) -> str:
    """The first part when every path is a part of one multi-part archive."""
    from core.archive_volumes import volume_set

    volumes = volume_set(paths[0])
    if volumes is None:
        return ""
    parts = {_same_file_key(part) for part in volumes.parts}
    if all(_same_file_key(path) in parts for path in paths):
        return volumes.first
    return ""


def plan_drop(paths: Sequence[str], target: str = "") -> DropPlan:
    """Check the dropped paths and pick the one item they stand for.

    Several items count as one only when they are parts of one multi-part
    archive, or images for an open game (the target `cover`). Anything else
    with more than one item is refused as a whole, so no part of a mixed drop
    is used.
    """
    if not paths:
        return DropPlan(error_code="drop_not_local", error=NOT_LOCAL_MESSAGE)
    if len(paths) > MAX_DROP_ITEMS:
        return DropPlan(error_code="drop_multiple", error=MULTIPLE_MESSAGE)
    kinds = [classify_path(path) for path in paths]
    for path, kind in zip(paths, kinds, strict=True):
        name = os.path.basename(path) or path
        if kind == KIND_MISSING:
            return DropPlan(
                error_code="drop_unreadable", error=_unreadable_message(name)
            )
        if kind == KIND_UNSUPPORTED:
            return DropPlan(
                error_code="drop_unsupported", error=_unsupported_message(name)
            )
    if len(paths) == 1:
        return DropPlan(kind=kinds[0], path=paths[0])
    if len(set(kinds)) > 1:
        return DropPlan(error_code="drop_mixed", error=MIXED_MESSAGE)
    if kinds[0] == KIND_ARCHIVE:
        first = _archive_set_first(paths)
        if first:
            return DropPlan(kind=KIND_ARCHIVE, path=first)
    if kinds[0] == KIND_IMAGE:
        if target == "cover":
            return DropPlan(kind=KIND_IMAGE, path=paths[0], paths=tuple(paths))
        return DropPlan(
            error_code="drop_needs_cover_target", error=IMAGE_TARGET_MESSAGE
        )
    message = MULTIPLE_FOLDERS_MESSAGE if kinds[0] == KIND_FOLDER else MULTIPLE_MESSAGE
    return DropPlan(error_code="drop_multiple", error=message)


def check_target(plan: DropPlan, target: str) -> DropPlan:
    """The plan when `target` accepts its item, else the refusal."""
    if not plan.ok:
        return plan
    allowed = TARGET_KINDS.get(target)
    if allowed is None:
        return DropPlan(
            error_code="drop_bad_target", error="This drop cannot be used here."
        )
    if target == "install_archive" and plan.kind == KIND_GAME:
        from core.archive_install import single_file_problem

        problem = single_file_problem(plan.path)
        if problem:
            return DropPlan(error_code="drop_wrong_target", error=problem)
    if plan.kind in allowed:
        return plan
    if plan.kind == KIND_IMAGE:
        return DropPlan(
            error_code="drop_needs_cover_target", error=IMAGE_TARGET_MESSAGE
        )
    wants = _TARGET_WANTS.get(target, "another item")
    return DropPlan(
        error_code="drop_wrong_target",
        error=f"This dialog takes {wants}. Close it first, or drop {wants}.",
    )


@dataclass(frozen=True)
class _PendingDrop:
    paths: tuple[str, ...]
    expires: float


@final
class DropRegistry:
    """Dropped paths behind single-use tokens that expire."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._clock: Callable[[], float] = clock
        self._drops: dict[str, _PendingDrop] = {}

    def register(self, paths: Sequence[str]) -> str:
        token = secrets.token_urlsafe(18)
        now = self._clock()
        with self._lock:
            self._expire_locked(now)
            while len(self._drops) >= MAX_PENDING_DROPS:
                del self._drops[next(iter(self._drops))]
            self._drops[token] = _PendingDrop(
                tuple(paths), now + DROP_TOKEN_TTL_SECONDS
            )
        return token

    def take(self, token: object) -> tuple[str, ...] | None:
        """The paths of an unexpired token, once; None for any other value."""
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            self._expire_locked(self._clock())
            drop = self._drops.pop(token, None)
        return drop.paths if drop is not None else None

    def discard(self, token: object) -> None:
        if isinstance(token, str):
            with self._lock:
                _ = self._drops.pop(token, None)

    def clear(self) -> None:
        with self._lock:
            self._drops.clear()

    def pending(self) -> int:
        with self._lock:
            self._expire_locked(self._clock())
            return len(self._drops)

    def _expire_locked(self, now: float) -> None:
        for token in [t for t, d in self._drops.items() if d.expires <= now]:
            del self._drops[token]


@dataclass(frozen=True)
class StagedCover:
    path: str
    # None for an Add game draft: the game does not exist yet.
    game_id: int | None
    digest: bytes
    mtime_ns: int
    expires: float


@final
class StagedCovers:
    """Validated cover images waiting for an explicit apply."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._clock: Callable[[], float] = clock
        self._covers: dict[str, StagedCover] = {}

    def stage(self, path: str, game_id: int | None, data: bytes, stamp: int) -> str:
        digest = hashlib.sha256(data).digest()
        stage_id = secrets.token_urlsafe(18)
        now = self._clock()
        with self._lock:
            self._expire_locked(now)
            # A new image for the same game replaces the waiting one.
            if game_id is not None:
                for key in [k for k, c in self._covers.items() if c.game_id == game_id]:
                    del self._covers[key]
            while len(self._covers) >= MAX_STAGED_COVERS:
                del self._covers[next(iter(self._covers))]
            self._covers[stage_id] = StagedCover(
                path,
                game_id,
                digest,
                stamp,
                now + STAGED_COVER_TTL_SECONDS,
            )
        return stage_id

    def take(self, stage_id: object) -> StagedCover | None:
        if not isinstance(stage_id, str) or not stage_id:
            return None
        with self._lock:
            self._expire_locked(self._clock())
            return self._covers.pop(stage_id, None)

    def discard(self, stage_id: object) -> None:
        if isinstance(stage_id, str):
            with self._lock:
                _ = self._covers.pop(stage_id, None)

    def clear(self) -> None:
        with self._lock:
            self._covers.clear()

    def _expire_locked(self, now: float) -> None:
        for key in [k for k, c in self._covers.items() if c.expires <= now]:
            del self._covers[key]


def checked_cover_bytes(cover: StagedCover) -> bytes | None:
    from core.game_covers import read_cover_preview

    try:
        data, stamp = read_cover_preview(cover.path)
    except (OSError, ValueError):
        return None
    if stamp != cover.mtime_ns or hashlib.sha256(data).digest() != cover.digest:
        return None
    return data


def stage_cover(path: str, game_id: int | None) -> dict[str, object]:
    from core.game_covers import COVER_TYPES, read_cover_preview, validate_image_bytes

    try:
        data, stamp = read_cover_preview(path)
        extension = validate_image_bytes(data)
        encoded = base64.b64encode(data).decode("ascii")
        stage_id = staged_covers.stage(path, game_id, data, stamp)
    except (OSError, ValueError) as exc:
        return {
            "success": False,
            "error_code": "drop_bad_image",
            "error": str(exc) or "The image cannot be read.",
        }
    return {
        "success": True,
        "kind": KIND_IMAGE,
        "stage_id": stage_id,
        "preview_url": f"data:{COVER_TYPES[extension]};base64,{encoded}",
        "name": os.path.basename(path),
        "game_id": game_id,
    }


def save_draft_cover(stage_id: object, game_id: int) -> str:
    """Only the successful creation path supplies a draft's destination ID."""
    from core.game_covers import set_cover

    cover = staged_covers.take(stage_id)
    if cover is None:
        return EXPIRED_MESSAGE
    if cover.game_id is not None:
        return EDITOR_CHANGED_MESSAGE
    data = checked_cover_bytes(cover)
    if data is None:
        return IMAGE_CHANGED_MESSAGE
    try:
        _ = set_cover(game_id, data)
    except (OSError, ValueError, sqlite3.Error) as exc:
        return str(exc) or "Could not save the cover."
    return ""


drops = DropRegistry()
staged_covers = StagedCovers()


def reset_for_tests() -> None:
    drops.clear()
    staged_covers.clear()


# ---------------------------------------------------------------------------
# Native side: the Qt event filter on the main WebView.

PostEvent = Callable[[str, object], None]


def announce_drop(
    paths: Sequence[str],
    rejected: int,
    *,
    registry: DropRegistry,
    post: PostEvent,
) -> None:
    """Register the drop and notify the page before any file checks."""
    if not paths or rejected or len(paths) > MAX_DROP_ITEMS:
        too_many = len(paths) > MAX_DROP_ITEMS
        post(
            DROP_EVENT,
            {
                "token": "",
                "items": [],
                "rejected": rejected,
                "error_code": "drop_multiple" if too_many else "drop_not_local",
                "error": MULTIPLE_MESSAGE if too_many else NOT_LOCAL_MESSAGE,
            },
        )
        return
    # Send immediately. Filesystem probes before dispatch can delay a cover
    # until the user has already changed editors. The bridge checks every
    # item on its worker thread when the UI spends the token.
    post(
        DROP_EVENT,
        {
            "token": registry.register(paths),
            "dropped_at": time.time_ns() // 1_000_000,
            "items": [{"name": os.path.basename(path), "kind": ""} for path in paths],
            "count": len(paths),
            "rejected": 0,
            "error_code": "",
            "error": "",
        },
    )


class DragEventLike(Protocol):
    def source(self) -> object | None: ...

    def mimeData(self) -> object | None: ...  # noqa: N802

    def possibleActions(self) -> object: ...  # noqa: N802

    def setDropAction(self, action: object) -> None: ...  # noqa: N802

    def accept(self) -> None: ...

    def ignore(self) -> None: ...


class _MimeLike(Protocol):
    def hasUrls(self) -> bool: ...  # noqa: N802

    def urls(self) -> list[LocalUrl]: ...


def _flag_value(flag: object) -> int:
    """The int of a Qt flag (PyQt6 flags are `enum.Flag`) or of a plain int."""
    value = getattr(flag, "value", flag)
    return value if isinstance(value, int) else 0


def handle_drag_event(
    event: DragEventLike,
    *,
    is_drop: bool,
    enabled: bool,
    copy_action: object,
    on_drop: Callable[[list[str], int], None],
) -> bool:
    """Whether the filter took this drag event (True stops QtWebEngine seeing it).

    A drag from inside the page, or one without URLs (text into a field),
    goes on to the page. A URL drag from outside never reaches QtWebEngine, so
    the page cannot navigate to a dropped file; it is refused while `enabled`
    is False. The drop is accepted as a copy only, so a file manager never
    removes the source after a "move".
    """
    if event.source() is not None:
        return False
    mime = cast("_MimeLike | None", event.mimeData())
    if mime is None or not mime.hasUrls():
        return False
    can_copy = _flag_value(event.possibleActions()) & _flag_value(copy_action)
    if not enabled or not can_copy:
        event.ignore()
        return True
    event.setDropAction(copy_action)
    event.accept()
    if is_drop:
        paths, rejected = paths_from_urls(mime.urls())
        on_drop(paths, rejected)
    return True


_receiver_type: type | None = None


def _receiver_class() -> type:
    """The QObject class, made on first use so this module imports without Qt."""
    global _receiver_type
    if _receiver_type is not None:
        return _receiver_type
    from PyQt6.QtCore import QEvent, QObject, Qt, pyqtSignal

    copy = Qt.DropAction.CopyAction
    drag_types = (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)

    @final
    class NativeDropReceiver(QObject):
        install_ready = pyqtSignal()
        remove_ready = pyqtSignal()

        def __init__(
            self,
            view: Callable[[], object | None],
            on_drop: Callable[[list[str], int], None],
            app_url: str,
        ) -> None:
            super().__init__()
            self._view: Callable[[], object | None] = view
            self._on_drop: Callable[[list[str], int], None] = on_drop
            self._targets: list[QObject] = []
            self._enabled: bool = False
            url = urlsplit(app_url)
            self._origin: tuple[str, str, int] | None = (
                (url.scheme, url.hostname or "", url.port or -1) if app_url else None
            )
            self._last_drop: QEvent | None = None

        def install(self) -> None:
            """Filter the main view's drags (runs on the GUI thread)."""
            try:
                self._remove_filters()
                view = self._view()
                if view is None:
                    return
                targets = [cast(QObject, view)]
                get_proxy = getattr(view, "focusProxy", None)
                proxy = get_proxy() if callable(get_proxy) else None
                if proxy is not None and proxy is not view:
                    targets.append(cast(QObject, proxy))
                for target in targets:
                    target.installEventFilter(self)
                    self._targets.append(target)
                if self._origin is None:
                    self._origin = self._page_origin()
                self._enabled = True
            except Exception as exc:
                print(f"[wLib] Could not watch for dropped files: {exc}")

        def remove(self) -> None:
            self._enabled = False
            self._remove_filters()

        def _remove_filters(self) -> None:
            for target in self._targets:
                try:
                    target.removeEventFilter(self)
                except Exception:
                    pass
            self._targets = []

        def _page(self) -> object | None:
            view = self._view()
            get_page = getattr(view, "page", None)
            return cast(object | None, get_page()) if callable(get_page) else None

        def _page_origin(self) -> tuple[str, str, int] | None:
            page = self._page()
            get_url = getattr(page, "url", None)
            if not callable(get_url):
                return None
            url = cast("_UrlLike", get_url())
            return (url.scheme(), url.host(), url.port())

        def _page_is_app(self) -> bool:
            current = self._page_origin()
            return (
                current is not None
                and current == self._origin
                and current[0] == "http"
                and current[1] in {"127.0.0.1", "localhost", "::1"}
            )

        @override
        def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:  # noqa: N802
            if a1 is None or a1.type() not in drag_types:
                return False
            is_drop = a1.type() == QEvent.Type.Drop
            if is_drop and a1 is self._last_drop:
                return True
            if a1.type() == QEvent.Type.DragEnter:
                self._last_drop = None
            try:
                handled = handle_drag_event(
                    cast(DragEventLike, cast(object, a1)),
                    is_drop=is_drop,
                    enabled=self._enabled and self._page_is_app(),
                    copy_action=copy,
                    on_drop=self._on_drop,
                )
                if is_drop and handled:
                    self._last_drop = a1
                return handled
            except Exception as exc:
                print(f"[wLib] Could not read a dropped item: {exc}")
                return True

    _receiver_type = NativeDropReceiver
    return NativeDropReceiver


class _Signal(Protocol):
    def connect(self, slot: object) -> object: ...


class _Emitter(Protocol):
    def emit(self) -> None: ...


class _UrlLike(Protocol):
    def scheme(self) -> str: ...

    def host(self) -> str: ...

    def port(self) -> int: ...


class _QObjectLike(Protocol):
    def moveToThread(self, thread: object) -> bool: ...  # noqa: N802


class _WindowEvents(Protocol):
    shown: object
    closed: object


@final
class NativeDropHook:
    """The receiver of one window: made when it shows, removed when it closes."""

    def __init__(
        self,
        view: Callable[[], object | None],
        *,
        registry: DropRegistry,
        post: PostEvent,
        app_url: Callable[[], str] = lambda: "",
    ) -> None:
        self._app_url: Callable[[], str] = app_url
        self._view: Callable[[], object | None] = view
        self._registry: DropRegistry = registry
        self._post: PostEvent = post
        self._lock: threading.Lock = threading.Lock()
        self._receiver: object | None = None
        self._closed: bool = False

    def on_drop(self, paths: list[str], rejected: int) -> None:
        if self._closed:
            return
        announce_drop(paths, rejected, registry=self._registry, post=self._post)

    def attach(self) -> None:
        """Make the receiver on the GUI thread and filter the view; call once shown."""
        from PyQt6.QtCore import QCoreApplication

        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError("The Qt application does not run")
        receiver = cast(
            object, _receiver_class()(self._view, self.on_drop, self._app_url())
        )
        _ = cast(_QObjectLike, receiver).moveToThread(app.thread())
        install = cast(_Signal, getattr(receiver, "install_ready"))
        _ = install.connect(cast(object, getattr(receiver, "install")))
        remove = cast(_Signal, getattr(receiver, "remove_ready"))
        _ = remove.connect(cast(object, getattr(receiver, "remove")))
        with self._lock:
            if self._closed:
                return
            old, self._receiver = self._receiver, receiver
        if old is not None:
            self._registry.clear()
            staged_covers.clear()
            # A replaced view: the old receiver lets go of it.
            cast(_Emitter, getattr(old, "remove_ready")).emit()
        cast(_Emitter, getattr(receiver, "install_ready")).emit()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            receiver, self._receiver = self._receiver, None
        self._registry.clear()
        staged_covers.clear()
        if receiver is not None:
            cast(_Emitter, getattr(receiver, "remove_ready")).emit()


def install(window: object, post: PostEvent | None = None) -> NativeDropHook | None:
    """Take desktop drops on a PyWebView window's WebView (the main window only)."""
    events = cast(_WindowEvents | None, getattr(window, "events", None))
    if events is None:
        return None
    if post is None:
        from core import ui_events

        post = ui_events.post_event

    def view() -> object | None:
        return cast(
            object | None, getattr(getattr(window, "native", None), "webview", None)
        )

    hook = NativeDropHook(
        view,
        registry=drops,
        post=post,
        app_url=lambda: str(getattr(window, "real_url", "") or ""),
    )

    def on_shown() -> None:
        try:
            hook.attach()
        except Exception as exc:
            print(f"[wLib] Could not start the drop receiver: {exc}")

    def subscribe(event: object, handler: Callable[[], None]) -> None:
        with_add = getattr(event, "__iadd__", None)
        if callable(with_add):
            _ = with_add(handler)

    subscribe(events.shown, on_shown)
    subscribe(events.closed, hook.close)
    return hook
