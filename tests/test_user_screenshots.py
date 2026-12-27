# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's own screenshot files (core/user_screenshots.py) and their bridge."""

from __future__ import annotations

import base64
import os
import sqlite3
import sys
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from core import database, game_covers, user_screenshots
from core.api import Api
from core.game_attachments import attachments_dir, list_attachments
from core.manual_details import decode_user_screenshots
from core.user_screenshots import (
    LIMIT_MESSAGE,
    OwnItem,
    OwnScreenshotError,
    Place,
    add_images,
    decode_places,
    encode_places,
    list_files,
    merge_own_items,
    reorder_visible,
    screenshots_folder,
    split_own_items,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 64
IMAGES = {
    "jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 64,
    "png": PNG,
    "webp": b"RIFF\x40\x00\x00\x00WEBPVP8 " + b"\x00" * 64,
    "gif": b"GIF89a" + b"\x00" * 64,
    "avif": b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00avifmif1" + b"\x00" * 64,
}
LINKS = [f"https://img.example/{letter}.png" for letter in "abc"]
LIMIT = 20 * 1024 * 1024


def _name(number: int, extension: str = "png") -> str:
    return f"{number:032x}.{extension}"


@pytest.fixture
def game() -> int:
    database.init_db()
    game_id = database.add_game("Own", "")
    assert game_id is not None
    return game_id


@pytest.fixture
def api(game: int) -> Api:
    inst = Api()
    inst.library_sync.server_available = True
    return inst


def _items(api: Api, game: int) -> list[str]:
    result = api.get_game_screenshots(game)
    shots = result["screenshots"]
    assert isinstance(shots, list)
    return [shot["item"] for shot in shots if "item" in shot]


def _links(game: int) -> list[str]:
    stored = database.get_own_screenshots(game)
    assert stored is not None
    return decode_user_screenshots(stored[0])


def _set_links(game: int, links: list[str]) -> None:
    _ = database.update_game(game, {"user_screenshots": links})


def _order(items: list[OwnItem]) -> list[str]:
    return [item.value for item in items]


# ---------------------------------------------------------------------------
# The order of files and links (design D2)


def test_files_stand_between_links_and_survive_a_change_of_the_links() -> None:
    first, second, third = _name(1), _name(2), _name(3)
    places = [Place(first, 0), Place(second, 1), Place(third, 3)]
    files = [first, second, third]
    a, b, c = LINKS
    assert _order(merge_own_items(LINKS, places, files)) == [
        first,
        a,
        second,
        b,
        c,
        third,
    ]
    # Fewer links than before: a place behind a missing link is cut to the end.
    assert _order(merge_own_items([b], places, files)) == [first, b, second, third]
    assert _order(merge_own_items([], places, files)) == files
    # More links, or another order: the links decide, the files stay.
    assert _order(merge_own_items([c, b, a, "https://x/d"], places, files)) == [
        first,
        c,
        second,
        b,
        a,
        third,
        "https://x/d",
    ]


def test_a_missing_file_is_skipped_and_an_unplaced_one_goes_to_the_end() -> None:
    known, gone, older, newer = _name(1), _name(2), _name(3), _name(4)
    places = [Place(gone, 0), Place(known, 0)]
    merged = merge_own_items(LINKS[:1], places, [older, known, newer])
    assert _order(merged) == [known, LINKS[0], older, newer]


def test_splitting_and_merging_give_the_same_list() -> None:
    items = [
        OwnItem(True, _name(1)),
        OwnItem(False, LINKS[0]),
        OwnItem(True, _name(2)),
        OwnItem(True, _name(3)),
        OwnItem(False, LINKS[1]),
    ]
    links, places = split_own_items(items)
    assert links == LINKS[:2]
    assert places == [Place(_name(1), 0), Place(_name(2), 1), Place(_name(3), 1)]
    files = [_name(3), _name(2), _name(1)]
    assert merge_own_items(links, decode_places(encode_places(places)), files) == items


@pytest.mark.parametrize(
    "raw",
    [None, "", "[]", "{", "{}", "[1, null]", '[{"name": "../x.png", "after": 0}]', 7],
)
def test_broken_places_are_left_out(raw: object) -> None:
    assert decode_places(raw) == []


def test_a_broken_position_counts_as_the_start() -> None:
    raw = [
        {"name": _name(1), "after": -4},
        {"name": _name(2), "after": True},
        {"name": _name(3)},
        {"name": _name(3), "after": 2},
    ]
    assert decode_places(raw) == [
        Place(_name(1), 0),
        Place(_name(2), 0),
        Place(_name(3), 0),
    ]


def test_a_hidden_item_keeps_its_slot() -> None:
    items = [OwnItem(False, link) for link in LINKS]
    a, b, c = LINKS
    arranged = reorder_visible(items, {b}, [c, a])
    assert arranged is not None and _order(arranged) == [c, b, a]
    for wrong in ([a], [a, a], [a, b, c], [a, "https://img.example/x.png"]):
        assert reorder_visible(items, {b}, wrong) is None


# ---------------------------------------------------------------------------
# Adding files


@pytest.mark.parametrize("extension", list(IMAGES))
def test_each_image_type_is_copied_by_its_content(
    game: int, tmp_path: Path, extension: str
) -> None:
    source = tmp_path / "shot.dat"
    _ = source.write_bytes(IMAGES[extension])
    result = add_images(game, [("shot.dat", str(source))])
    assert result.refused == []
    [name] = list_files(game)
    assert name.endswith("." + extension)
    assert result.added == [f"file:{name}"]
    source.unlink()
    assert (screenshots_folder(game) / name).read_bytes() == IMAGES[extension]


def test_a_refused_image_is_named_and_the_others_are_added(
    game: int, tmp_path: Path
) -> None:
    paths = []
    for index, data in enumerate((PNG, b"just text", PNG, PNG)):
        path = tmp_path / f"shot{index}.png"
        _ = path.write_bytes(data)
        paths.append((path.name, str(path)))
    paths.append(("gone.png", str(tmp_path / "gone.png")))
    result = add_images(game, paths)
    assert len(result.added) == len(list_files(game)) == 3
    assert [item["name"] for item in result.refused] == ["shot1.png", "gone.png"]
    assert "not a supported image" in result.refused[0]["reason"]
    assert not list(screenshots_folder(game).glob(".cover-*"))


def test_twenty_mib_is_the_largest_image(game: int, tmp_path: Path) -> None:
    exact, larger = tmp_path / "exact.png", tmp_path / "larger.png"
    _ = exact.write_bytes(PNG + b"\x00" * (LIMIT - len(PNG)))
    _ = larger.write_bytes(PNG + b"\x00" * (LIMIT - len(PNG) + 1))
    result = add_images(game, [("exact.png", str(exact)), ("larger.png", str(larger))])
    assert len(result.added) == 1
    assert result.refused == [
        {
            "name": "larger.png",
            "reason": "The image is larger than 20 MiB.",
            "code": "failed",
        }
    ]


def test_a_full_disk_leaves_no_part_and_keeps_the_earlier_image(
    game: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = game_covers.os.replace
    calls = [0]

    def full(source: str, target: str) -> None:
        calls[0] += 1
        if calls[0] == 2:
            raise OSError(28, "No space left on device")
        real(source, target)

    monkeypatch.setattr(game_covers.os, "replace", full)
    result = add_images(game, [("one", PNG), ("two", PNG)])
    assert len(result.added) == 1
    assert result.refused[0]["reason"] == "No space left on device"
    assert [entry.name for entry in screenshots_folder(game).iterdir()] == list_files(
        game
    )


def test_a_database_failure_deletes_the_new_file(
    game: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_args: object) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "change_own_screenshots", locked)
    result = add_images(game, [("one", PNG)])
    assert result.added == [] and list_files(game) == []
    assert result.refused[0]["reason"] == "database is locked"


def test_the_limit_counts_files_and_links_together(game: int) -> None:
    _set_links(game, [f"https://img.example/{i}.png" for i in range(46)])
    assert len(add_images(game, [("a", PNG), ("b", PNG)]).added) == 2
    result = add_images(game, [(str(i), PNG) for i in range(5)])
    assert len(result.added) == 2
    assert result.refused == [
        {"name": name, "reason": LIMIT_MESSAGE, "code": "limit"} for name in "234"
    ]
    assert len(list_files(game)) == 4


def test_two_adds_at_the_same_time_stay_within_the_limit(game: int) -> None:
    _set_links(game, [f"https://img.example/{i}.png" for i in range(47)])
    start = threading.Barrier(2)

    def add() -> None:
        _ = start.wait()
        _ = add_images(game, [(str(i), PNG) for i in range(3)])

    threads = [threading.Thread(target=add) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(list_files(game)) == 3


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_a_linked_folder_or_file_is_never_used(game: int, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / _name(1)).write_bytes(PNG)
    folder = screenshots_folder(game)
    folder.parent.mkdir(parents=True)
    folder.symlink_to(outside, target_is_directory=True)
    assert list_files(game) == []
    assert user_screenshots.file_path(game, _name(1)) is None
    result = add_images(game, [("one", PNG)])
    assert result.refused and [p.name for p in outside.iterdir()] == [_name(1)]
    folder.unlink()
    folder.mkdir()
    (folder / _name(1)).symlink_to(outside / _name(1))
    assert list_files(game) == []
    # A device is refused, never read.
    assert add_images(game, [("zero", "/dev/zero")]).refused


def test_added_files_are_not_attachments(game: int) -> None:
    _ = add_images(game, [("one", PNG)])
    assert os.path.isdir(attachments_dir(game))
    assert list_attachments(game) == []


# ---------------------------------------------------------------------------
# Small copies (design D7)


@pytest.fixture
def picture(widgets_app: object, tmp_path: Path) -> Callable[[int, int, str], Path]:
    from PyQt6.QtGui import QColor, QImage

    def make(width: int, height: int, extension: str) -> Path:
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        path = tmp_path / f"{width}x{height}.{extension}"
        assert image.save(str(path))
        return path

    return make


def _thumb_size(game: int) -> tuple[int, int] | None:
    from PyQt6.QtGui import QImage

    [name] = list_files(game)
    path = user_screenshots.file_path(game, name[:32] + ".thumb.webp")
    if path is None:
        return None
    image = QImage(str(path))
    return image.width(), image.height()


def test_a_large_image_gets_a_small_copy(
    game: int, picture: Callable[[int, int, str], Path]
) -> None:
    source = picture(3840, 2160, "png")
    _ = add_images(game, [("large", str(source))])
    assert _thumb_size(game) == (640, 360)
    [name] = list_files(game)
    addresses = user_screenshots.file_addresses(game, name)
    base = f"http://127.0.0.1:8183/user-screenshots/{game}/"
    assert addresses == {"thumb": f"{base}{name[:32]}.thumb.webp", "full": base + name}


def test_a_small_image_gets_no_copy(
    game: int, picture: Callable[[int, int, str], Path]
) -> None:
    _ = add_images(game, [("small", str(picture(640, 400, "png")))])
    assert _thumb_size(game) is None
    [name] = list_files(game)
    addresses = user_screenshots.file_addresses(game, name)
    assert addresses["thumb"] == addresses["full"]


def test_an_animated_image_gets_a_still_copy(
    game: int, picture: Callable[[int, int, str], Path]
) -> None:
    from core.cover_cards import is_animated
    from core.webp_anim import mux_animated_webp

    frame = picture(800, 400, "webp").read_bytes()
    animation = mux_animated_webp([frame, frame], [100, 100], 800, 400, 0)
    _ = add_images(game, [("moving", animation)])
    [name] = list_files(game)
    assert is_animated(screenshots_folder(game) / name)
    assert _thumb_size(game) == (640, 320)
    copy = user_screenshots.file_path(game, name[:32] + ".thumb.webp")
    assert copy is not None and not is_animated(copy)


def test_a_turned_photo_is_upright(
    game: int, picture: Callable[[int, int, str], Path]
) -> None:
    data = picture(1600, 800, "jpg").read_bytes()
    # An Exif block that says "turn by 90 degrees" (orientation 6).
    tiff = b"MM\x00\x2a\x00\x00\x00\x08\x00\x01\x01\x12\x00\x03\x00\x00\x00\x01"
    exif = b"Exif\x00\x00" + tiff + b"\x00\x06\x00\x00" + b"\x00" * 4
    block = b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif
    _ = add_images(game, [("photo", data[:2] + block + data[2:])])
    assert _thumb_size(game) == (640, 1280)


def test_an_image_that_qt_cannot_read_is_still_added(
    game: int, widgets_app: object
) -> None:
    assert len(add_images(game, [("broken", IMAGES["avif"])]).added) == 1
    assert _thumb_size(game) is None


# ---------------------------------------------------------------------------
# The column (design D2)


def test_the_column_is_added_to_an_old_library_and_a_second_run_is_safe() -> None:
    database.init_db()
    game_id = database.add_game("Old", "")
    assert game_id is not None
    with closing(database.get_connection()) as conn:
        _ = conn.execute("DROP TRIGGER sync_games_update")
        _ = conn.execute("ALTER TABLE games DROP COLUMN user_screenshot_files")
        conn.commit()
    for _run in range(2):
        with closing(database.get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
            conn.commit()
        assert database.get_own_screenshots(game_id) == ("[]", "[]")


def _sync_changed_at() -> str:
    return database.get_setting("sync_local_modified_at") or ""


def test_changing_only_files_is_no_library_change_for_sync(game: int, api: Api) -> None:
    _set_links(game, LINKS)
    database.update_setting("sync_local_modified_at", "before")
    _ = add_images(game, [("one", PNG), ("two", PNG)])
    first, second = (f"file:{name}" for name in list_files(game))
    assert api.arrange_game_screenshots(game, [second, *LINKS, first])["success"]
    assert api.remove_game_screenshot(game, first)["success"]
    assert _sync_changed_at() == "before"
    # Moving a link is a change of the synced links.
    a, b, c = LINKS
    assert api.arrange_game_screenshots(game, [second, b, a, c])["success"]
    assert _sync_changed_at() != "before"


def test_the_page_and_other_writers_never_see_or_set_the_places(
    game: int, api: Api
) -> None:
    _ = add_images(game, [("one", PNG)])
    before = database.get_own_screenshots(game)
    _ = api.update_game(game, {"user_screenshot_files": "[]"})
    assert database.get_own_screenshots(game) == before
    games = api.get_games()
    assert isinstance(games, list)
    assert "user_screenshot_files" not in games[0]


# ---------------------------------------------------------------------------
# The bridge


def test_files_and_links_move_together_and_keep_the_order(game: int, api: Api) -> None:
    _set_links(game, LINKS[:2])
    _ = add_images(game, [("one", PNG)])
    [name] = list_files(game)
    a, b = LINKS[:2]
    assert _items(api, game) == [a, b, f"file:{name}"]
    result = api.arrange_game_screenshots(game, [a, f"file:{name}", b])
    assert result["success"] and result["changed_game_ids"] == [game]
    # The next start reads the same order.
    restarted = Api()
    restarted.library_sync.server_available = True
    assert _items(restarted, game) == [a, f"file:{name}", b]


def test_a_hidden_link_keeps_its_place_when_the_others_move(
    game: int, api: Api
) -> None:
    hidden = "https://attachments.f95zone.to/2026/1/mine.png"
    a, b = LINKS[:2]
    _set_links(game, [a, hidden, b])
    database.update_setting("sources_off", '["f95"]')
    assert _items(api, game) == [a, b]
    assert api.arrange_game_screenshots(game, [b, a])["success"]
    assert _links(game) == [b, hidden, a]
    # The hidden link is unknown to the page: naming it is refused.
    refused = api.arrange_game_screenshots(game, [a, hidden, b])
    assert refused["error_code"] == "screenshots_changed"
    database.update_setting("sources_off", "[]")
    assert _items(api, game) == [b, hidden, a]


@pytest.mark.parametrize("items", [None, "x", [1], {}, ["file:nope"], []])
def test_a_wrong_order_changes_nothing(game: int, api: Api, items: object) -> None:
    _set_links(game, LINKS)
    result = api.arrange_game_screenshots(game, items)
    assert result["success"] is False and result["error"]
    assert _links(game) == LINKS


@pytest.mark.parametrize("bad", [None, "x", -1, 0, 9999, True, [1]])
def test_bad_game_ids_are_refused(api: Api, bad: object) -> None:
    for result in (
        api.choose_game_screenshots(bad),
        api.add_game_screenshot(bad, ""),
        api.arrange_game_screenshots(bad, []),
        api.remove_game_screenshot(bad, "x"),
        api.restore_game_screenshot(bad, LINKS[0], 0),
        api.add_dropped_screenshot("x", bad),
    ):
        assert result["success"] is False
        if bad is not True:
            assert result["error_code"] in ("game_not_found", "drop_expired")


def test_a_pasted_image_is_added(game: int, api: Api) -> None:
    result = api.add_game_screenshot(game, base64.b64encode(PNG).decode())
    assert result["success"] and result["refused"] == []
    [name] = list_files(game)
    assert result["added"] == [f"file:{name}"]
    assert result["changed_game_ids"] == [game]


def test_bad_pasted_data_is_refused_before_it_is_decoded(
    game: int, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    for data in (None, "", 7, "not base64!", base64.b64encode(b"text").decode()):
        result = api.add_game_screenshot(game, data)
        assert result["success"] is True and result["added"] == []
        refused = result["refused"]
        assert isinstance(refused, list) and refused[0]["reason"]

    def never(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("decoded")

    monkeypatch.setattr(user_screenshots.base64, "b64decode", never)
    result = api.add_game_screenshot(game, "A" * ((LIMIT + 2) // 3 * 4 + 4))
    assert result["refused"] == [
        {
            "name": "Pasted image",
            "reason": "The image is larger than 20 MiB.",
            "code": "failed",
        }
    ]
    assert list_files(game) == []


def test_the_picker_adds_several_and_cancel_changes_nothing(
    game: int, api: Api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = []
    for index, data in enumerate((PNG, b"text", IMAGES["gif"])):
        path = tmp_path / f"{index}.png"
        _ = path.write_bytes(data)
        files.append(str(path))
    monkeypatch.setattr(api, "_pick_image_paths", lambda: files)
    result = api.choose_game_screenshots(game)
    assert result["success"]
    added, refused = result["added"], result["refused"]
    assert isinstance(added, list) and isinstance(refused, list)
    assert [str(item).rpartition(".")[2] for item in added] == ["png", "gif"]
    assert _items(api, game) == added
    assert [item["name"] for item in refused] == ["1.png"]
    monkeypatch.setattr(api, "_pick_image_paths", lambda: [])
    assert api.choose_game_screenshots(game) == {
        "success": True,
        "cancelled": True,
        "changed_game_ids": [],
    }


def test_removing_a_file_deletes_only_the_copy(
    game: int, api: Api, picture: Callable[[int, int, str], Path]
) -> None:
    source = picture(800, 600, "png")
    _ = add_images(game, [("a", str(source)), ("b", PNG)])
    first, second = list_files(game)
    assert len(list(screenshots_folder(game).iterdir())) == 3
    result = api.remove_game_screenshot(game, f"file:{first}")
    assert result["success"]
    assert source.is_file()
    assert [entry.name for entry in screenshots_folder(game).iterdir()] == [second]
    assert _items(api, game) == [f"file:{second}"]
    again = api.remove_game_screenshot(game, f"file:{first}")
    assert again["error_code"] == "screenshot_not_found"


def test_a_failed_delete_keeps_the_screenshot(
    game: int, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = add_images(game, [("a", PNG)])
    before = _items(api, game)

    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Access is denied")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", refuse)
        result = api.remove_game_screenshot(game, before[0])
    assert result == {"success": False, "error": "Access is denied"}
    assert len(list_files(game)) == 1


@pytest.mark.parametrize(
    "item", ["file:../../wlib.db", "file:", "file:x.png", "https://not/mine.png", "", 3]
)
def test_removing_something_unknown_touches_nothing(
    game: int, api: Api, item: object
) -> None:
    _set_links(game, LINKS)
    assert api.remove_game_screenshot(game, item)["success"] is False
    assert _links(game) == LINKS
    assert os.path.isfile(database.DB_PATH)


def test_a_removed_link_comes_back_to_its_place(game: int, api: Api) -> None:
    _set_links(game, LINKS)
    _ = add_images(game, [("a", PNG)])
    a, b, c = LINKS
    [name] = list_files(game)
    file = f"file:{name}"
    assert api.arrange_game_screenshots(game, [a, file, b, c])["success"]
    removed = api.remove_game_screenshot(game, b)
    assert removed["position"] == 2 and _links(game) == [a, c]
    # Another link arrives before Undo; Undo must not drop it.
    late = "https://img.example/late.png"
    _set_links(game, [a, c, late])
    restored = api.restore_game_screenshot(game, b, removed["position"])
    assert restored["success"] and _links(game) == [a, b, c, late]
    assert _items(api, game) == [a, file, b, c, late]
    # A second Undo of the same link changes nothing.
    assert api.restore_game_screenshot(game, b, 0)["success"]
    assert _links(game) == [a, b, c, late]


def test_undo_skips_the_total_limit_but_not_the_limit_of_links(
    game: int, api: Api
) -> None:
    links = [f"https://img.example/{i}.png" for i in range(40)]
    _set_links(game, links)
    for _index in range(30):
        folder = screenshots_folder(game)
        folder.mkdir(parents=True, exist_ok=True)
        _ = (folder / _name(_index)).write_bytes(PNG)
    assert len(_items(api, game)) == 70
    assert add_images(game, [("x", PNG)]).refused[0]["code"] == "limit"
    removed = api.remove_game_screenshot(game, links[3])
    restored = api.restore_game_screenshot(game, links[3], removed["position"])
    assert restored["success"] and _links(game) == links
    _set_links(game, [f"https://img.example/n{i}.png" for i in range(50)])
    full = api.restore_game_screenshot(game, links[3], 0)
    assert full["error_code"] == "invalid_user_screenshots"


@pytest.mark.parametrize(
    ("url", "position"),
    [("file:///etc/passwd", 0), ("", 0), (7, 0), (LINKS[0], "1"), (LINKS[0], None)],
)
def test_a_bad_restore_is_refused(
    game: int, api: Api, url: object, position: object
) -> None:
    assert api.restore_game_screenshot(game, url, position)["success"] is False
    assert _links(game) == []


def test_an_edit_in_info_respects_the_total_and_a_full_game_stays_editable(
    game: int, api: Api
) -> None:
    folder = screenshots_folder(game)
    folder.mkdir(parents=True)
    for index in range(30):
        _ = (folder / _name(index)).write_bytes(PNG)
    links = [f"https://img.example/{i}.png" for i in range(40)]
    assert api.update_game(game, {"user_screenshots": links[:20]})["success"]
    refused = api.update_game(game, {"user_screenshots": links[:21]})
    assert refused["error_code"] == "invalid_user_screenshots"
    # A sync can bring more; then the same number or fewer can still be saved.
    _set_links(game, links)
    assert api.update_game(game, {"user_screenshots": links[::-1]})["success"]
    assert api.update_game(game, {"user_screenshots": links[:39]})["success"]
    assert not api.update_game(game, {"user_screenshots": links})["success"]


def test_a_removed_game_during_an_add_leaves_no_file(game: int) -> None:
    with pytest.raises(OwnScreenshotError):
        _ = add_images(game + 1, [("a", PNG)])
    assert not os.path.exists(attachments_dir(game + 1))
