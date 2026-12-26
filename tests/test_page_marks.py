# SPDX-License-Identifier: GPL-3.0-or-later
"""The icons and tag colors of a forum page (core/page_marks.py)."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from core import database, page_marks
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import add_game, init_db, update_game, update_setting
from discover_catalog import make_catalog


def _f95(thread: int) -> str:
    return f"https://f95zone.to/threads/{thread}/"


def _lc(thread: int) -> str:
    return f"https://lewdcorner.com/threads/{thread}/"


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    catalog = make_catalog(tmp_path)
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    assert api.discover_index.ensure(catalog, "sha") is True
    return api


def _ask(api: Api, *threads: str) -> dict[str, dict[str, object]]:
    wanted = [cast(page_marks.Thread, tuple(thread.split(":"))) for thread in threads]
    return cast(dict[str, dict[str, object]], api.get_page_marks(wanted)["marks"])


def _tags(api: Api) -> dict[str, object]:
    return cast(dict[str, object], api.get_page_marks([])["tags"])


def _game(thread: int, exe: str = "/games/a/a.exe", **fields: object) -> int:
    game_id = add_game(f"Game {thread}", exe, f95_url=_f95(thread))
    assert isinstance(game_id, int)
    if fields:
        _ = update_game(game_id, fields)
    return game_id


def _hide(**lists: object) -> None:
    update_setting("discover_hidden", json.dumps(lists))


@pytest.mark.parametrize(
    ("stored", "label"),
    [
        ("Not Started", "Not started"),
        ("Plan to Play", "Plan to play"),
        ("Playing", "Playing"),
        ("Waiting For Update", "Waiting for update"),
        ("On Hold", "On hold"),
        ("Completed", "Finished"),
        ("Archived", "Archived"),
    ],
)
def test_status_with_the_name_the_app_shows(api: Api, stored: str, label: str) -> None:
    game_id = _game(200, play_status=stored)
    assert _ask(api, "f95:200") == {
        "f95:200": {
            "library": {
                "game_id": game_id,
                "wishlisted": False,
                "status": stored,
                "label": label,
            }
        }
    }


def test_custom_status_and_wishlist(api: Api) -> None:
    update_setting("custom_play_statuses", json.dumps(["Replay later"]))
    _ = _game(200, play_status="Replay later")
    _ = _game(100, "", play_status="Plan to Play")
    marks = _ask(api, "f95:200", "f95:100")
    custom = cast(dict[str, object], marks["f95:200"]["library"])
    assert (custom["status"], custom["label"]) == ("Replay later", "Replay later")
    wish = cast(dict[str, object], marks["f95:100"]["library"])
    assert (wish["wishlisted"], wish["status"]) == (True, "Plan to Play")


def test_a_partner_thread_finds_the_game(api: Api) -> None:
    game_id = add_game("LC only", "/x.exe", lc_url=_lc(300))
    marks = _ask(api, "f95:100", "lc:300", "f95:200")
    assert {
        thread: cast(dict[str, object], mark["library"])["game_id"]
        for thread, mark in marks.items()
    } == {"f95:100": game_id, "lc:300": game_id}


def test_two_games_with_one_thread(api: Api) -> None:
    # The same thread with other slugs: installed wins, then the older game.
    with closing(database.get_connection()) as conn, conn:
        for title, exe in (("Wish", ""), ("Installed", "/x.exe"), ("Later", "/y.exe")):
            _ = conn.execute(
                "INSERT INTO games (title, exe_path, f95_url) VALUES (?, ?, ?)",
                (title, exe, f"https://f95zone.to/threads/{title.lower()}.777/"),
            )
    library = cast(dict[str, object], _ask(api, "f95:777")["f95:777"]["library"])
    assert library["game_id"] == 2


def test_library_and_hidden_together(api: Api) -> None:
    _ = _game(100)
    _hide(games=[], developers=["EchoDev"], tags=["sandbox"])
    mark = _ask(api, "f95:100")["f95:100"]
    assert mark["hidden"] == [
        {"kind": "developer", "label": "EchoDev"},
        {"kind": "tag", "label": "sandbox"},
    ]
    assert "library" in mark


def test_tags(api: Api) -> None:
    assert _tags(api) == {"colors": {}, "hidden": [], "hidden_f95_ids": {}}
    _ = api.set_tag_color("Sandbox", "green")
    _hide(tags=["big-tits", "not in the catalog"])
    assert _tags(api) == {
        "colors": {"sandbox": "green"},
        "hidden": ["big-tits", "not in the catalog"],
        # F95 calls it "big tits".
        "hidden_f95_ids": {"10": "big-tits"},
    }


def _break_index(api: Api) -> None:
    _ = api.discover_index.path.write_bytes(b"not a database" * 100)


@pytest.mark.parametrize("state", ["off", "missing", "building", "unreadable"])
def test_without_a_catalog_index(
    api: Api, state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_id = _game(100, play_status="Playing")
    _ = api.set_tag_color("Sandbox", "green")
    _hide(tags=["sandbox"])
    assert "hidden" in _ask(api, "f95:100")["f95:100"]
    if state == "off":
        update_setting("catalog_enabled", "0")
    elif state == "missing":
        api.discover_index.path.unlink()
    elif state == "building":
        monkeypatch.setattr(api.discover_index, "_building", True)
    else:
        assert api.discover_index.ready()
        _break_index(api)
    # The stored thread still counts; its partner and the reasons need the index.
    marks = _ask(api, "f95:100", "lc:300")
    assert marks == {
        "f95:100": {
            "library": {
                "game_id": game_id,
                "wishlisted": False,
                "status": "Playing",
                "label": "Playing",
            }
        }
    }
    expected = {
        "colors": {"sandbox": "green"},
        "hidden": ["sandbox"],
        "hidden_f95_ids": {},
    }
    asked = api.get_page_marks([("f95", "100")])
    assert asked["tags"] == expected


def test_an_unreadable_catalog_has_no_tag_numbers(api: Api, tmp_path: Path) -> None:
    _hide(tags=["sandbox"])
    _ = (tmp_path / "catalog.db").write_bytes(b"broken" * 50)
    assert _tags(api)["hidden_f95_ids"] == {}


def test_parse_threads() -> None:
    parse = page_marks.parse_threads
    assert parse({"threads": {}}) == []
    assert parse({"threads": {"f95": ["1", "2", "1"], "lc": ["1"], "x": 5}}) == [
        ("f95", "1"),
        ("f95", "2"),
        ("lc", "1"),
    ]
    half = [str(number) for number in range(1, 126)]
    assert len(parse({"threads": {"f95": half, "lc": half}})) == 250
    for body in (
        None,
        [],
        {},
        {"threads": []},
        {"threads": {"f95": "1"}},
        {"threads": {"f95": [1]}},
        {"threads": {"f95": ["0"]}},
        {"threads": {"f95": ["1a"]}},
        {"threads": {"f95": ["1\n"]}},
        {"threads": {"f95": ["9" * 30]}},
        {"threads": {"f95": half, "lc": [*half, "999"]}},
    ):
        with pytest.raises(ValueError, match=r"."):
            _ = parse(body)


def test_a_library_error_is_not_an_empty_answer(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> sqlite3.Connection:
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(database, "get_connection", broken)
    with pytest.raises(sqlite3.OperationalError):
        _ = api.get_page_marks([("f95", "100")])
