# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop drops on the main window (core/native_drop.py and its bridge)."""

from __future__ import annotations

import ast
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from core import native_drop
from core.api import Api
from core.database import add_game, get_game, init_db

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 64


@pytest.fixture(autouse=True)
def fresh_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "drop.db"))
    init_db()
    native_drop.reset_for_tests()
    yield
    native_drop.reset_for_tests()


@pytest.fixture
def api() -> Api:
    inst = Api()
    inst._fetch_added_game_metadata = lambda *a, **k: None  # pyright: ignore[reportAttributeAccessIssue]
    return inst


@pytest.fixture
def qt_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtWidgets import QApplication

    yield QCoreApplication.instance() or QApplication([])


def _write(path: Path, data: bytes = b"x") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_bytes(data)
    return str(path)


def _game_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "ゲーム フォルダ" / "Game 1.0"
    _ = _write(folder / "Game.exe")
    return folder


def _token(*paths: str) -> str:
    return native_drop.drops.register(list(paths))


# ---------------------------------------------------------------------------
# 1.1 Native receiver


class _Url:
    def __init__(self, local: bool, path: str) -> None:
        self.local: bool = local
        self.path: str = path

    def isLocalFile(self) -> bool:  # noqa: N802
        return self.local

    def toLocalFile(self) -> str:  # noqa: N802
        return self.path


def test_only_local_file_urls_give_paths(qt_app: object, tmp_path: Path) -> None:
    from PyQt6.QtCore import QUrl

    unicode_path = str(tmp_path / "ゲーム 1" / "mañana game.exe")
    urls = [
        QUrl.fromLocalFile(unicode_path),
        QUrl("https://f95zone.to/threads/1/"),
        QUrl("data:text/plain,hello"),
        QUrl.fromLocalFile(unicode_path),  # the same item twice counts once
    ]
    paths, rejected = native_drop.paths_from_urls(urls)
    assert paths == [os.path.normpath(unicode_path)]
    assert rejected == 2


def test_a_path_with_a_nul_or_a_broken_url_is_refused() -> None:
    class Broken(_Url):
        def toLocalFile(self) -> str:  # noqa: N802
            raise RuntimeError("bad")

    paths, rejected = native_drop.paths_from_urls(
        [_Url(True, "/tmp/a\x00b"), Broken(True, "/x"), _Url(True, "")]
    )
    assert (paths, rejected) == ([], 3)


def test_tokens_are_single_use_and_expire() -> None:
    now = [100.0]
    registry = native_drop.DropRegistry(clock=lambda: now[0])
    token = registry.register(["/a"])
    assert registry.take(token) == ("/a",)
    assert registry.take(token) is None  # replayed
    stale = registry.register(["/b"])
    now[0] += native_drop.DROP_TOKEN_TTL_SECONDS + 1
    assert registry.take(stale) is None
    assert registry.pending() == 0
    for bad in ("", None, 5, ["/a"], {"path": "/a"}):
        assert registry.take(bad) is None


def test_old_drops_make_room_for_new_ones() -> None:
    registry = native_drop.DropRegistry()
    tokens = [
        registry.register([f"/{i}"]) for i in range(native_drop.MAX_PENDING_DROPS + 2)
    ]
    assert registry.take(tokens[0]) is None
    assert registry.take(tokens[-1]) == (f"/{len(tokens) - 1}",)


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []
        self.done: threading.Event = threading.Event()

    def __call__(self, name: str, detail: object) -> None:
        self.events.append((name, detail))
        self.done.set()


def test_announce_posts_name_only_hints_and_a_token(tmp_path: Path) -> None:
    folder = _game_dir(tmp_path)
    post = _Recorder()
    registry = native_drop.DropRegistry()
    native_drop.announce_drop([str(folder)], 0, registry=registry, post=post)
    assert post.done.wait(5)
    name, detail = post.events[0]
    assert name == native_drop.DROP_EVENT
    assert isinstance(detail, dict)
    assert detail["items"] == [{"name": "Game 1.0", "kind": ""}]
    assert detail["rejected"] == 0
    assert str(folder) not in repr(detail)  # the page gets no path
    assert registry.take(detail["token"]) == (str(folder),)


def test_only_remote_urls_post_a_refusal_without_a_token() -> None:
    post = _Recorder()
    registry = native_drop.DropRegistry()
    native_drop.announce_drop([], 2, registry=registry, post=post)
    detail = post.events[0][1]
    assert isinstance(detail, dict)
    assert detail["token"] == "" and detail["error_code"] == "drop_not_local"
    assert registry.pending() == 0


def _qt_view(qt_app: object, url: str = "http://127.0.0.1:41234/index.html") -> object:
    from PyQt6.QtCore import QObject, QUrl

    class Page:
        def __init__(self) -> None:
            self.address: QUrl = QUrl(url)

        def url(self) -> QUrl:
            return self.address

    class View(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.the_page: Page = Page()

        def page(self) -> Page:
            return self.the_page

    return View()


def _send_drop(
    target: object,
    paths: list[str],
    *,
    move_only: bool = False,
    urls: list[str] | None = None,
) -> tuple[bool, bool]:
    """(enter accepted, drop accepted) for a drag from outside the app."""
    from PyQt6.QtCore import (
        QCoreApplication,
        QMimeData,
        QObject,
        QPoint,
        QPointF,
        Qt,
        QUrl,
    )
    from PyQt6.QtGui import QDragEnterEvent, QDropEvent

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths] + [QUrl(u) for u in urls or []])
    actions = (
        Qt.DropAction.MoveAction
        if move_only
        else Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
    )
    buttons = Qt.MouseButton.LeftButton
    mods = Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(QPoint(5, 5), actions, mime, buttons, mods)
    enter.ignore()
    _ = QCoreApplication.sendEvent(
        target if isinstance(target, QObject) else None, enter
    )
    drop = QDropEvent(QPointF(5, 5), actions, mime, buttons, mods)
    drop.ignore()
    _ = QCoreApplication.sendEvent(
        target if isinstance(target, QObject) else None, drop
    )
    accepted = drop.isAccepted() and drop.dropAction() == Qt.DropAction.CopyAction
    return enter.isAccepted(), accepted


def _hook(
    view: object, post: _Recorder, registry: native_drop.DropRegistry
) -> native_drop.NativeDropHook:
    hook = native_drop.NativeDropHook(lambda: view, registry=registry, post=post)
    hook.attach()
    return hook


def test_a_desktop_drop_on_the_view_reaches_the_page_as_a_token(
    qt_app: object, tmp_path: Path
) -> None:
    exe = _write(tmp_path / "ドロップ" / "My Game.exe")
    view = _qt_view(qt_app)
    post = _Recorder()
    registry = native_drop.DropRegistry()
    hook = _hook(view, post, registry)
    try:
        entered, dropped = _send_drop(view, [exe])
        assert entered and dropped
        assert post.done.wait(5)
        detail = post.events[0][1]
        assert isinstance(detail, dict)
        assert detail["items"] == [{"name": "My Game.exe", "kind": ""}]
        assert detail["rejected"] == 0
        assert registry.take(detail["token"]) == (os.path.normpath(exe),)
    finally:
        hook.close()


def test_a_move_only_drag_is_refused_so_the_source_is_never_moved(
    qt_app: object, tmp_path: Path
) -> None:
    exe = _write(tmp_path / "Game.exe")
    view = _qt_view(qt_app)
    post = _Recorder()
    registry = native_drop.DropRegistry()
    hook = _hook(view, post, registry)
    try:
        entered, dropped = _send_drop(view, [exe], move_only=True)
        assert not entered and not dropped
        assert registry.pending() == 0 and not post.events
    finally:
        hook.close()


def test_a_drop_after_the_page_left_the_app_is_refused(
    qt_app: object, tmp_path: Path
) -> None:
    from PyQt6.QtCore import QUrl

    exe = _write(tmp_path / "Game.exe")
    view = _qt_view(qt_app)
    post = _Recorder()
    registry = native_drop.DropRegistry()
    hook = _hook(view, post, registry)
    try:
        _ = _send_drop(view, [exe])  # records the app origin
        assert post.done.wait(5)
        post.events.clear()
        page = getattr(view, "the_page")
        page.address = QUrl("https://f95zone.to/threads/1/")
        assert _send_drop(view, [exe]) == (False, False)
        time.sleep(0.2)
        assert post.events == []
    finally:
        hook.close()


def test_other_objects_and_teardown_take_no_drops(
    qt_app: object, tmp_path: Path
) -> None:
    exe = _write(tmp_path / "Game.exe")
    view = _qt_view(qt_app)
    other = _qt_view(qt_app)  # another window, e.g. a player view
    post = _Recorder()
    registry = native_drop.DropRegistry()
    hook = _hook(view, post, registry)
    assert _send_drop(other, [exe]) == (False, False)
    stale = registry.register(["/x"])
    hook.close()
    assert registry.take(stale) is None  # close forgets waiting drops
    assert _send_drop(view, [exe]) == (False, False)
    hook.on_drop([exe], 0)  # a late call after close does nothing
    time.sleep(0.2)
    assert post.events == [] and registry.pending() == 0


def test_a_replaced_view_lets_go_of_the_old_one(qt_app: object, tmp_path: Path) -> None:
    exe = _write(tmp_path / "Game.exe")
    first = _qt_view(qt_app)
    second = _qt_view(qt_app)
    current = [first]
    post = _Recorder()
    registry = native_drop.DropRegistry()
    hook = native_drop.NativeDropHook(lambda: current[0], registry=registry, post=post)
    hook.attach()
    current[0] = second
    hook.attach()
    try:
        assert _send_drop(first, [exe]) == (False, False)
        assert _send_drop(second, [exe]) == (True, True)
    finally:
        hook.close()


def test_drags_without_urls_or_from_the_page_go_on_to_the_page() -> None:
    class Event:
        def __init__(self, source: object | None, mime: object | None) -> None:
            self._source: object | None = source
            self._mime: object | None = mime
            self.calls: list[str] = []

        def source(self) -> object | None:
            return self._source

        def mimeData(self) -> object | None:  # noqa: N802
            return self._mime

        def possibleActions(self) -> object:  # noqa: N802
            return 1

        def setDropAction(self, action: object) -> None:  # noqa: N802
            self.calls.append("action")

        def accept(self) -> None:
            self.calls.append("accept")

        def ignore(self) -> None:
            self.calls.append("ignore")

    class TextOnly:
        def hasUrls(self) -> bool:  # noqa: N802
            return False

        def urls(self) -> list[native_drop.LocalUrl]:
            return []

    drops: list[object] = []
    for event in (
        Event(object(), TextOnly()),
        Event(None, TextOnly()),
        Event(None, None),
    ):
        assert not native_drop.handle_drag_event(
            event,
            is_drop=True,
            enabled=True,
            copy_action=1,
            on_drop=lambda p, r: drops.append(p),
        )
        assert event.calls == []
    assert drops == []


def test_the_web_player_never_imports_the_drop_receiver() -> None:
    source = Path("core/web_player.py").read_text(encoding="utf-8")
    imported = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not any("native_drop" in name for name in imported)


def test_install_subscribes_to_the_window_events() -> None:
    class Event:
        def __init__(self) -> None:
            self.handlers: list[Callable[[], None]] = []

        def __iadd__(self, handler: Callable[[], None]) -> Event:
            self.handlers.append(handler)
            return self

    class Events:
        def __init__(self) -> None:
            self.shown: Event = Event()
            self.closed: Event = Event()

    class Window:
        def __init__(self) -> None:
            self.events: Events = Events()
            self.native: object | None = None

    window = Window()
    hook = native_drop.install(window, post=lambda name, detail: None)
    assert hook is not None
    assert len(window.events.shown.handlers) == 1
    assert len(window.events.closed.handlers) == 1
    assert native_drop.install(object()) is None


# ---------------------------------------------------------------------------
# 1.2 Target and validation at use


def test_classify_reads_the_file_system(tmp_path: Path) -> None:
    folder = _game_dir(tmp_path)
    assert native_drop.classify_path(str(folder)) == "folder"
    assert native_drop.classify_path(str(folder / "Game.exe")) == "game"
    assert native_drop.classify_path(_write(tmp_path / "index.HTML")) == "game"
    assert native_drop.classify_path(_write(tmp_path / "Game.zip")) == "archive"
    assert native_drop.classify_path(_write(tmp_path / "cover.webp")) == "image"
    assert native_drop.classify_path(_write(tmp_path / "notes.txt")) == "unsupported"
    assert native_drop.classify_path(str(tmp_path / "gone.exe")) == "missing"
    # A self-extracting first part is an archive only with its other parts.
    sfx = _write(tmp_path / "sfx" / "Game.part1.exe")
    assert native_drop.classify_path(sfx) == "game"
    _ = _write(tmp_path / "sfx" / "Game.part2.rar")
    assert native_drop.classify_path(sfx) == "archive"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_a_linux_binary_without_an_extension_is_a_game(tmp_path: Path) -> None:
    binary = _write(tmp_path / "Game")
    assert native_drop.classify_path(binary) == "unsupported"
    os.chmod(binary, 0o755)
    assert native_drop.classify_path(binary) == "game"


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX permissions",
)
def test_an_inaccessible_file_is_refused(api: Api, tmp_path: Path) -> None:
    exe = _write(tmp_path / "locked" / "Game.exe")
    os.chmod(exe, 0)
    try:
        result = api.use_native_drop(_token(exe), "library")
    finally:
        os.chmod(exe, 0o644)
    assert result["error_code"] == "drop_unreadable"
    assert "Game.exe" in str(result["error"])


def test_a_file_or_folder_that_will_not_open_is_refused(
    api: Api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Windows deny-read ACL: os.access() still says yes, opening fails.
    exe = _write(tmp_path / "denied" / "Game.exe")
    folder = _game_dir(tmp_path / "other")
    real_open, real_scandir = os.open, os.scandir

    def deny_open(path: str, flags: int, *args: object) -> int:
        if os.fspath(path) == exe:
            raise PermissionError(13, "Access is denied")
        return real_open(path, flags, *args)  # pyright: ignore[reportArgumentType]

    def deny_scandir(path: str) -> object:
        if os.fspath(path) == str(folder):
            raise PermissionError(13, "Access is denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "open", deny_open)
    monkeypatch.setattr(os, "scandir", deny_scandir)
    assert os.access(exe, os.R_OK)
    assert native_drop.classify_path(exe) == "missing"
    assert native_drop.classify_path(str(folder)) == "missing"
    assert (
        api.use_native_drop(_token(exe), "library")["error_code"] == "drop_unreadable"
    )


def test_a_file_removed_after_the_drop_is_refused(api: Api, tmp_path: Path) -> None:
    exe = _write(tmp_path / "Game.exe")
    token = _token(exe)
    os.remove(exe)
    assert api.use_native_drop(token, "library")["error_code"] == "drop_unreadable"


def test_each_target_takes_only_its_kind(api: Api, tmp_path: Path) -> None:
    folder = _game_dir(tmp_path)
    exe = str(folder / "Game.exe")
    archive = _write(tmp_path / "Game.7z")
    library = api.use_native_drop(_token(exe), "library")
    assert library == {"success": True, "kind": "game", "path": exe, "name": "Game.exe"}
    assert api.use_native_drop(_token(str(folder)), "library")["kind"] == "folder"
    assert api.use_native_drop(_token(archive), "install_archive")["path"] == archive
    assert api.use_native_drop(_token(str(folder)), "import_folder")["kind"] == "folder"
    for path, target in (
        (exe, "import_folder"),
        (archive, "import_folder"),
        (str(folder), "install_archive"),
        (archive, "add_game"),
    ):
        refused = api.use_native_drop(_token(path), target)
        assert refused["success"] is False
        assert refused["error_code"] == "drop_wrong_target"
    assert (
        api.use_native_drop(_token(exe), "nowhere")["error_code"] == "drop_bad_target"
    )
    assert api.use_native_drop(_token(exe), 5)["error_code"] == "drop_bad_target"


def test_the_install_dialog_takes_a_single_game_file(
    api: Api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("Game.exe", "Game.swf", "Game.jar", "Story.html"):
        path = _write(tmp_path / name)
        assert api.use_native_drop(_token(path), "install_archive")["path"] == path
        assert api.use_native_drop(_token(path), "library")["kind"] == "game"
    script = _write(tmp_path / "Game.sh")
    refused = api.use_native_drop(_token(script), "install_archive")
    assert refused["error_code"] == "drop_wrong_target"
    assert ".zip" in str(refused["error"]) and ".exe" in str(refused["error"])
    assert api.use_native_drop(_token(script), "library")["kind"] == "game"
    monkeypatch.setattr(
        "core.archive_formats._runs_appimages", lambda _platform=None: False
    )
    image = _write(tmp_path / "Game.AppImage")
    refused = api.use_native_drop(_token(image), "install_archive")
    assert refused["success"] is False and "only on Linux" in str(refused["error"])


def test_an_image_on_the_library_points_to_the_cover_picker(
    api: Api, tmp_path: Path
) -> None:
    image = _write(tmp_path / "cover.png", PNG)
    result = api.use_native_drop(_token(image), "library")
    assert result["error_code"] == "drop_needs_cover_target"
    assert "Choose image file" in str(result["error"])


def test_mixed_and_multiple_drops_use_nothing(api: Api, tmp_path: Path) -> None:
    folder = _game_dir(tmp_path)
    archive = _write(tmp_path / "Other.zip")
    second = _game_dir(tmp_path / "b")
    mixed = api.use_native_drop(_token(str(folder), archive), "library")
    assert mixed["error_code"] == "drop_mixed"
    multiple = api.use_native_drop(_token(str(folder), str(second)), "library")
    assert multiple["error_code"] == "drop_multiple"
    assert "Import folder" in str(multiple["error"])
    too_many = [
        str(tmp_path / f"{i}.exe") for i in range(native_drop.MAX_DROP_ITEMS + 1)
    ]
    assert (
        api.use_native_drop(_token(*too_many), "library")["error_code"]
        == "drop_multiple"
    )
    assert api.use_native_drop(_token(), "library")["error_code"] == "drop_not_local"


def test_the_parts_of_one_archive_count_as_one_item(api: Api, tmp_path: Path) -> None:
    parts = [_write(tmp_path / "set" / f"Game.part{n}.rar") for n in (2, 1, 3)]
    result = api.use_native_drop(_token(*parts), "library")
    assert result["kind"] == "archive"
    assert os.path.basename(str(result["path"])) == "Game.part1.rar"
    other = _write(tmp_path / "set" / "Other.part1.rar")
    refused = api.use_native_drop(_token(parts[0], other), "library")
    assert refused["error_code"] == "drop_multiple"


def test_a_disguised_or_oversized_image_is_refused(api: Api, tmp_path: Path) -> None:
    game_id = add_game("Cover game", "")
    fake = _write(tmp_path / "cover.png", b"MZ\x90\x00" + b"\x00" * 64)
    refused = api.use_native_drop(_token(fake), "cover", game_id)
    assert refused["error_code"] == "drop_bad_image"
    big = tmp_path / "big.png"
    with open(big, "wb") as stream:
        _ = stream.write(PNG)
        _ = stream.truncate(20 * 1024 * 1024 + 1)
    refused = api.use_native_drop(_token(str(big)), "cover", game_id)
    assert refused["error_code"] == "drop_bad_image"
    assert "20 MiB" in str(refused["error"])
    assert (get_game(game_id) or {}).get("cover_local") in (None, "")


def test_a_cover_is_staged_and_written_only_on_apply(api: Api, tmp_path: Path) -> None:
    game_id = add_game("Cover game", "")
    image = _write(tmp_path / "表紙.png", PNG)
    staged = api.use_native_drop(_token(image), "cover", game_id)
    assert staged["success"] is True and staged["kind"] == "image"
    assert str(staged["preview_url"]).startswith("data:image/png;base64,")
    assert staged["game_id"] == game_id
    assert (get_game(game_id) or {}).get("cover_local") in (None, "")
    applied = api.apply_dropped_cover(staged["stage_id"], game_id)
    assert applied["success"] is True, applied
    assert (get_game(game_id) or {}).get("cover_local")
    # The stage is spent.
    again = api.apply_dropped_cover(staged["stage_id"], game_id)
    assert again["error_code"] == "drop_expired"


def test_a_cover_needs_a_known_game(api: Api, tmp_path: Path) -> None:
    image = _write(tmp_path / "cover.png", PNG)
    assert (
        api.use_native_drop(_token(image), "cover", 999)["error_code"]
        == "game_not_found"
    )
    assert (
        api.use_native_drop(_token(image), "cover", "1; DROP")["error_code"]
        == "game_not_found"
    )


def test_a_draft_cover_applies_to_the_new_game(api: Api, tmp_path: Path) -> None:
    image = _write(tmp_path / "cover.gif", b"GIF89a" + b"\x00" * 64)
    staged = api.use_native_drop(_token(image), "add_game")
    assert staged["kind"] == "image" and staged["game_id"] is None
    result = api.add_game(
        "New game", "", dropped_cover_stage=staged["stage_id"], fetch_metadata=False
    )
    game_id = result["id"]
    assert isinstance(game_id, int) and (get_game(game_id) or {}).get("cover_local")
    assert (
        api.apply_dropped_cover(staged["stage_id"], game_id)["error_code"]
        == "drop_expired"
    )


def test_an_image_changed_after_the_drop_is_refused(api: Api, tmp_path: Path) -> None:
    game_id = add_game("Cover game", "")
    image = tmp_path / "cover.png"
    _ = _write(image, PNG)
    staged = api.use_native_drop(_token(str(image)), "cover", game_id)
    _ = image.write_bytes(PNG + b"more")
    result = api.apply_dropped_cover(staged["stage_id"], game_id)
    assert result["error_code"] == "drop_changed"
    assert (get_game(game_id) or {}).get("cover_local") in (None, "")


def test_a_discarded_cover_or_drop_cannot_be_used(api: Api, tmp_path: Path) -> None:
    game_id = add_game("Cover game", "")
    image = _write(tmp_path / "cover.png", PNG)
    staged = api.use_native_drop(_token(image), "cover", game_id)
    assert api.discard_dropped_cover(staged["stage_id"]) == {"success": True}
    assert (
        api.apply_dropped_cover(staged["stage_id"], game_id)["error_code"]
        == "drop_expired"
    )
    token = _token(image)
    assert api.discard_native_drop(token) == {"success": True}
    assert api.use_native_drop(token, "cover", game_id)["error_code"] == "drop_expired"


def test_a_second_image_for_the_same_game_replaces_the_first(
    api: Api, tmp_path: Path
) -> None:
    game_id = add_game("Cover game", "")
    image = _write(tmp_path / "cover.png", PNG)
    first = api.use_native_drop(_token(image), "cover", game_id)
    second = api.use_native_drop(_token(image), "cover", game_id)
    assert (
        api.apply_dropped_cover(first["stage_id"], game_id)["error_code"]
        == "drop_expired"
    )
    assert api.apply_dropped_cover(second["stage_id"], game_id)["success"] is True


def test_duplicate_delivery_of_one_drop_is_used_once(api: Api, tmp_path: Path) -> None:
    exe = _write(tmp_path / "Game.exe")
    token = _token(exe)
    results: list[dict[str, object]] = []
    threads = [
        threading.Thread(
            target=lambda: results.append(api.use_native_drop(token, "library"))
        )
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(1 for r in results if r["success"] is True) == 1
    assert {r.get("error_code") for r in results if r["success"] is False} == {
        "drop_expired"
    }


# ---------------------------------------------------------------------------
# 1.3 The production bridge never takes a path from the page


def test_a_page_path_presented_as_a_drop_is_refused(api: Api, tmp_path: Path) -> None:
    exe = _write(tmp_path / "Game.exe")
    _ = _token(exe)  # a real drop is waiting; the page still cannot name the path
    for forged in (exe, Path(exe).as_uri(), {"path": exe}, [exe], "Game.exe"):
        result = api.use_native_drop(forged, "library")
        assert result == {
            "success": False,
            "error": native_drop.EXPIRED_MESSAGE,
            "error_code": "drop_expired",
        }
    assert native_drop.drops.pending() == 1


def test_a_replayed_reference_is_refused(api: Api, tmp_path: Path) -> None:
    exe = _write(tmp_path / "Game.exe")
    token = _token(exe)
    assert api.use_native_drop(token, "library")["success"] is True
    assert api.use_native_drop(token, "library")["error_code"] == "drop_expired"
    # A refused use spends the token too.
    other = _token(exe)
    assert api.use_native_drop(other, "import_folder")["success"] is False
    assert api.use_native_drop(other, "library")["error_code"] == "drop_expired"


def test_an_editor_change_between_drop_and_apply_changes_no_game(
    api: Api, tmp_path: Path
) -> None:
    first = add_game("First", "")
    second = add_game("Second", "")
    image = _write(tmp_path / "cover.png", PNG)
    staged = api.use_native_drop(_token(image), "cover", first)
    result = api.apply_dropped_cover(staged["stage_id"], second)
    assert result["error_code"] == "drop_wrong_target"
    assert (get_game(first) or {}).get("cover_local") in (None, "")
    assert (get_game(second) or {}).get("cover_local") in (None, "")
    # The stale reference cannot be used for the first game either.
    assert (
        api.apply_dropped_cover(staged["stage_id"], first)["error_code"]
        == "drop_expired"
    )


def test_a_refused_drop_leaves_the_library_unchanged(api: Api, tmp_path: Path) -> None:
    game_id = add_game("Draft target", "")
    before = get_game(game_id)
    folder = _game_dir(tmp_path)
    archive = _write(tmp_path / "Other.zip")
    _ = api.use_native_drop(_token(str(folder), archive), "library")
    _ = api.use_native_drop(_token(archive), "cover", game_id)
    assert get_game(game_id) == before


def test_remote_file_authorities_and_relative_file_urls_are_not_local(
    qt_app: object,
) -> None:
    from PyQt6.QtCore import QUrl

    paths, rejected = native_drop.paths_from_urls(
        [
            QUrl("file://server/share/Game.exe"),
            QUrl("file:Game.exe"),
            QUrl("file:////server/share/Game.exe"),
        ]
    )
    assert (paths, rejected) == ([], 3)


def test_mixed_local_remote_drop_gives_no_token(tmp_path: Path) -> None:
    registry = native_drop.DropRegistry()
    post = _Recorder()
    native_drop.announce_drop(
        [_write(tmp_path / "Game.exe")], 1, registry=registry, post=post
    )
    assert post.done.wait(5)
    detail = post.events[0][1]
    assert isinstance(detail, dict) and not detail["token"]
    assert registry.pending() == 0


def test_first_drop_on_an_external_page_is_refused(
    qt_app: object, tmp_path: Path
) -> None:
    view = _qt_view(qt_app, "https://example.com/")
    hook = _hook(view, _Recorder(), native_drop.DropRegistry())
    try:
        assert _send_drop(view, [_write(tmp_path / "Game.exe")]) == (False, False)
    finally:
        hook.close()


def test_draft_cannot_replace_an_existing_games_cover(api: Api, tmp_path: Path) -> None:
    existing = add_game("Existing game", "")
    stage = api.use_native_drop(_token(_write(tmp_path / "cover.png", PNG)), "add_game")
    result = api.apply_dropped_cover(stage["stage_id"], existing)
    assert result.get("error_code") == "drop_wrong_target"
    assert not (get_game(existing) or {}).get("cover_local")


def test_same_size_replacement_is_not_the_preview(api: Api, tmp_path: Path) -> None:
    game = add_game("Game", "")
    path = tmp_path / "cover.png"
    stage = api.use_native_drop(_token(_write(path, PNG)), "cover", game)
    stamp = path.stat()
    path.write_bytes(PNG[:-1] + b"X")
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    result = api.apply_dropped_cover(stage["stage_id"], game)
    assert result.get("error_code") == "drop_changed"
    assert not (get_game(game) or {}).get("cover_local")


def test_archive_add_keeps_draft_cover(api: Api, tmp_path: Path) -> None:
    import zipfile
    from core.database import update_setting

    stage = api.use_native_drop(_token(_write(tmp_path / "cover.png", PNG)), "add_game")
    library = tmp_path / "library"
    library.mkdir()
    update_setting("library_folder", str(library))
    archive = tmp_path / "Game-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"MZ")
    result = api.install_archive(
        {
            "title": "Game",
            "archive_path": str(archive),
            "dropped_cover_stage": stage["stage_id"],
        }
    )
    assert result["success"], result
    game_id = result["game_id"]
    assert isinstance(game_id, int) and (get_game(game_id) or {}).get("cover_local")


def test_draft_cover_picker_and_cancel(
    api: Api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = _write(tmp_path / "picker.png", PNG)
    monkeypatch.setattr(api, "_pick_cover_path", lambda: "")
    assert api.choose_draft_cover()["cancelled"]
    monkeypatch.setattr(api, "_pick_cover_path", lambda: image)
    answer = api.choose_draft_cover()
    assert answer["kind"] == "image" and str(answer["preview_url"]).startswith(
        "data:image/png;"
    )
    assert image not in repr(answer)
    assert api.discard_dropped_cover(answer["stage_id"])["success"]


# ---------------------------------------------------------------------------
# Images for the screenshots of an open game (add-custom-screenshots)


def _shots(game_id: int | None) -> list[str]:
    from core.user_screenshots import list_files

    assert game_id is not None
    return list_files(game_id)


def _images(tmp_path: Path, count: int) -> list[str]:
    return [_write(tmp_path / f"shot {i}.png", PNG) for i in range(count)]


def test_one_dropped_image_can_become_a_screenshot(api: Api, tmp_path: Path) -> None:
    game = add_game("Game", "")
    [image] = _images(tmp_path, 1)
    stage = api.use_native_drop(_token(image), "cover", game)
    assert stage["kind"] == "image" and _shots(game) == []
    result = api.add_dropped_screenshot(stage["stage_id"], game)
    assert result["success"], result
    [name] = _shots(game)
    assert result["added"] == [f"file:{name}"]
    assert not (get_game(game) or {}).get("cover_local")
    # The staged image works once, whatever it was used for.
    for use in (api.add_dropped_screenshot, api.apply_dropped_cover):
        assert use(stage["stage_id"], game)["error_code"] == "drop_expired"


def test_several_images_on_an_open_game_are_added_at_once(
    api: Api, tmp_path: Path
) -> None:
    game = add_game("Game", "")
    images = _images(tmp_path, 3)
    images.append(_write(tmp_path / "broken.png", b"text"))
    token = _token(*images)
    result = api.use_native_drop(token, "cover", game)
    assert result["success"] and result["kind"] == "screenshots"
    added, refused = result["added"], result["refused"]
    assert isinstance(added, list) and isinstance(refused, list)
    assert [f"file:{name}" for name in _shots(game)] == added and len(added) == 3
    assert [item["name"] for item in refused] == ["broken.png"]
    assert not (get_game(game) or {}).get("cover_local")
    assert api.use_native_drop(token, "cover", game)["error_code"] == "drop_expired"
    assert len(_shots(game)) == 3


def test_images_with_another_type_add_nothing(api: Api, tmp_path: Path) -> None:
    game = add_game("Game", "")
    archive = _write(tmp_path / "Other.zip")
    result = api.use_native_drop(_token(*_images(tmp_path, 2), archive), "cover", game)
    assert result["error_code"] == "drop_mixed"
    assert _shots(game) == []


@pytest.mark.parametrize("target", ["library", "add_game", "import_folder"])
def test_several_images_elsewhere_say_where_they_go(
    api: Api, tmp_path: Path, target: str
) -> None:
    game = add_game("Game", "")
    before = get_game(game)
    result = api.use_native_drop(_token(*_images(tmp_path, 2)), target)
    assert result == {
        "success": False,
        "error": native_drop.IMAGE_TARGET_MESSAGE,
        "error_code": "drop_needs_cover_target",
    }
    assert get_game(game) == before


def test_a_dropped_image_goes_only_to_its_own_game_and_unchanged(
    api: Api, tmp_path: Path
) -> None:
    first, second = add_game("First", ""), add_game("Second", "")
    [image] = _images(tmp_path, 1)
    stage = api.use_native_drop(_token(image), "cover", first)
    result = api.add_dropped_screenshot(stage["stage_id"], second)
    assert result["error_code"] == "drop_wrong_target"
    stage = api.use_native_drop(_token(image), "cover", first)
    _ = _write(Path(image), PNG[:-1] + b"X")
    result = api.add_dropped_screenshot(stage["stage_id"], first)
    assert result["error_code"] == "drop_changed"
    assert _shots(first) == _shots(second) == []
    gone = api.use_native_drop(_token(*_images(tmp_path, 2)), "cover", 999)
    assert gone["error_code"] == "game_not_found"
