# SPDX-License-Identifier: GPL-3.0-or-later
import base64
import json
import os

import pytest

from core import window_state
from core.database import init_db
from core.library_backup import (
    SUPPORTED_SECTIONS,
    build_library_backup,
    build_sync_backup,
)

GEOMETRY = b"\x01\xd9\xd0\xcb\x00\x03\x00\x00geometry-bytes"


def test_round_trip(tmp_path):
    window_state.save(GEOMETRY, data_dir=str(tmp_path))

    assert window_state.load(str(tmp_path)) == window_state.SavedWindowState(GEOMETRY)
    stored = json.loads((tmp_path / "window-state.json").read_text(encoding="utf-8"))
    assert stored == {
        "version": 1,
        "qt_geometry": base64.b64encode(GEOMETRY).decode("ascii"),
    }


def test_uses_data_dir_by_default():
    window_state.save(GEOMETRY)

    assert os.path.isfile(
        os.path.join(os.environ["WLIB_DATA_DIR"], "window-state.json")
    )
    assert window_state.load() == window_state.SavedWindowState(GEOMETRY)


def test_save_replaces_and_leaves_no_temporary_file(tmp_path):
    window_state.save(b"old", (800, 600), data_dir=str(tmp_path))
    window_state.save(GEOMETRY, data_dir=str(tmp_path))

    assert window_state.load(str(tmp_path)) == window_state.SavedWindowState(GEOMETRY)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["window-state.json"]


def test_normal_size_round_trip(tmp_path):
    window_state.save(GEOMETRY, (1500, 900), data_dir=str(tmp_path))

    saved = window_state.load(str(tmp_path))
    assert saved == window_state.SavedWindowState(GEOMETRY, (1500, 900))
    stored = json.loads((tmp_path / "window-state.json").read_text(encoding="utf-8"))
    assert stored["normal_size"] == [1500, 900]


@pytest.mark.parametrize(
    "normal_size",
    [
        None,
        "1500x900",
        [1500],
        [1500, 900, 1],
        [0, 900],
        [1500, -1],
        [1500.5, 900],
        [True, 900],
        [1500, 200_000],
    ],
)
def test_bad_normal_size_drops_only_that_field(tmp_path, normal_size):
    (tmp_path / "window-state.json").write_text(
        json.dumps(
            {
                "version": 1,
                "qt_geometry": base64.b64encode(GEOMETRY).decode("ascii"),
                "normal_size": normal_size,
            }
        ),
        encoding="utf-8",
    )

    assert window_state.load(str(tmp_path)) == window_state.SavedWindowState(GEOMETRY)


def test_missing_file_gives_none(tmp_path):
    assert window_state.load(str(tmp_path)) is None


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[1, 2]",
        '"text"',
        json.dumps({"version": 2, "qt_geometry": "AAAA"}),
        json.dumps({"qt_geometry": "AAAA"}),
        json.dumps({"version": 1}),
        json.dumps({"version": 1, "qt_geometry": 5}),
        json.dumps({"version": 1, "qt_geometry": "not base64!"}),
        json.dumps({"version": 1, "qt_geometry": ""}),
    ],
)
def test_invalid_file_gives_none(tmp_path, content):
    (tmp_path / "window-state.json").write_text(content, encoding="utf-8")

    assert window_state.load(str(tmp_path)) is None


def test_unreadable_bytes_give_none(tmp_path):
    (tmp_path / "window-state.json").write_bytes(b"\xff\xfe\x00bad")

    assert window_state.load(str(tmp_path)) is None


def test_export_and_sync_leave_out_window_state():
    init_db()
    window_state.save(GEOMETRY)
    encoded = base64.b64encode(GEOMETRY).decode("ascii")

    export = json.dumps(build_library_backup({"sections": list(SUPPORTED_SECTIONS)}))
    sync = json.dumps(build_sync_backup("2026-11-29T00:00:00Z", "test-device"))

    for text in (export, sync):
        assert encoded not in text
        assert "qt_geometry" not in text
        assert "window-state" not in text


@pytest.fixture
def real_window(widgets_app, monkeypatch):
    """A real offscreen window with wLib's state keeping."""
    from PyQt6.QtWidgets import QWidget

    import main
    from core import steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)

    class Hook(list):
        def __iadd__(self, handler):
            self.append(handler)
            return self

        def fire(self):
            for handler in self:
                handler()

    class Window:
        native = QWidget()

        class events:  # noqa: N801
            before_show = Hook()
            closing = Hook()

    Window.native.resize(1200, 800)
    hidden = main.track_window_state(Window)
    Window.events.before_show.fire()
    yield Window, hidden, widgets_app
    Window.native.deleteLater()
    widgets_app.processEvents()


def test_a_maximized_window_comes_back_maximized_with_its_normal_size(real_window):
    window, hidden, app = real_window
    native = window.native
    native.show()
    native.resize(700, 500)
    app.processEvents()
    native.showMaximized()
    app.processEvents()

    hidden.hide()
    assert not native.isVisible()
    assert window_state.load().normal_size == (700, 500)
    hidden.prepare()
    native.show()
    app.processEvents()
    # The window manager gives the maximized size; this platform has none.
    assert native.isMaximized()
    native.showNormal()
    app.processEvents()
    assert (native.width(), native.height()) == (700, 500)


def test_a_quit_while_hidden_keeps_the_state_from_the_hide(real_window):
    from PyQt6.QtWidgets import QWidget

    window, hidden, app = real_window
    window.native.show()
    window.native.resize(750, 550)
    app.processEvents()
    hidden.hide()
    before = window_state.load()
    # What a hidden widget can report on Wayland.
    window.native.resize(300, 200)
    window.events.closing.fire()
    assert window_state.load() == before
    fresh = QWidget()
    assert fresh.restoreGeometry(before.geometry)
    assert (fresh.width(), fresh.height()) == (750, 550)


def test_a_window_whose_screen_is_gone_opens_on_another_one(real_window):
    window, hidden, app = real_window
    native = window.native
    native.show()
    # The second screen was to the right; the offscreen platform has one.
    native.setGeometry(5000, 100, 600, 400)
    app.processEvents()
    hidden.hide()
    hidden.prepare()
    native.show()
    app.processEvents()
    assert app.primaryScreen().geometry().intersects(native.frameGeometry())
