# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of the Discover page's Hidden list."""

import json
import sqlite3
import threading
from pathlib import Path
from typing import cast

import pytest

from core import database, discover_hidden
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import init_db, update_setting
from discover_catalog import make_catalog

EMPTY = {"games": [], "developers": [], "tags": []}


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


def _stored() -> object:
    return json.loads(database.get_setting("discover_hidden") or "null")


def _keys(api: Api, **params: object) -> set[str]:
    result = api.search_discover(params)
    assert result["success"]
    return {str(game["key"]) for game in cast(list[dict[str, object]], result["games"])}


def test_hide_a_game_by_its_card_key(api: Api) -> None:
    assert api.get_discover_hidden() == {"success": True, "hidden": EMPTY}
    result = api.hide_in_discover("game", "f95:100")
    entry = {"title": "Echo Park", "ids": ["f95:100", "lc:300"]}
    assert result == {
        "success": True,
        "hidden": {**EMPTY, "games": [entry]},
        "entry": entry,
        "added": True,
        "matched": 1,
    }
    assert _stored() == result["hidden"]
    assert "f95:100" not in _keys(api)
    assert "f95:100" in _keys(api, show_hidden=True)
    # The preview names the reason, so it can offer to remove the entry.
    game = cast(dict[str, object], api.get_discover_game("f95:100")["game"])
    assert game["hidden"] == [
        {"kind": "game", "value": "f95:100", "label": "Echo Park"}
    ]
    undone = api.unhide_in_discover("game", "lc:300")
    assert undone["removed"] == entry and undone["hidden"] == EMPTY
    assert "f95:100" in _keys(api)


def test_hide_a_developer_and_a_tag(api: Api) -> None:
    result = api.hide_in_discover("developer", "EchoDev")
    assert (result["entry"], result["added"], result["matched"]) == ("EchoDev", True, 1)
    result = api.hide_in_discover("tag", "big tits")
    # The count is the entry's own, also when another entry hides the game.
    assert (result["entry"], result["added"], result["matched"]) == (
        "big tits",
        True,
        2,
    )
    assert _stored() == {"games": [], "developers": ["EchoDev"], "tags": ["big tits"]}
    assert not {"f95:100", "lc:400"} & _keys(api)
    # Undo of one entry keeps the other.
    result = api.unhide_in_discover("developer", "echodev")
    assert result["removed"] == "EchoDev"
    assert not {"f95:100", "lc:400"} & _keys(api)


def test_a_second_hide_adds_nothing(api: Api) -> None:
    assert api.hide_in_discover("tag", "big tits")["added"]
    again = api.hide_in_discover("tag", "Big-Tits")
    assert again["success"] and again["added"] is False
    assert (again["entry"], again["matched"]) == ("big tits", 2)
    assert cast(dict[str, object], again["hidden"])["tags"] == ["big tits"]


def test_the_page_cannot_send_its_own_list(api: Api) -> None:
    before = _keys(api)
    assert _keys(api, hidden={"games": [], "developers": ["EchoDev"], "tags": []}) == (
        before
    )


@pytest.mark.parametrize(
    ("kind", "value", "code"),
    [
        ("game", "f95:999999", "unknown_game"),
        ("game", None, "unknown_game"),
        ("game", {"ids": ["f95:100"]}, "unknown_game"),
        ("developer", "", "invalid_entry"),
        ("developer", ["EchoDev"], "invalid_entry"),
        ("developer", "x" * 301, "invalid_entry"),
        ("tag", 5, "invalid_entry"),
        ("engine", "Unity", "invalid_kind"),
        (None, "x", "invalid_kind"),
        (["tag"], "x", "invalid_kind"),
    ],
)
def test_hide_refuses_a_bad_request(
    api: Api, kind: object, value: object, code: str
) -> None:
    result = api.hide_in_discover(kind, value)
    assert result["success"] is False and result["error"]
    assert result["error_code"] == code
    assert database.get_setting("discover_hidden") is None


def test_remove_and_restore_need_no_index(tmp_path: Path) -> None:
    api = Api()
    hidden = {
        "games": [{"title": "A", "ids": ["f95:1", "dlsite:RJ1"]}],
        "developers": ["Studio X", "Studio Y"],
        "tags": ["netorare"],
    }
    update_setting("discover_hidden", json.dumps(hidden))
    assert api.hide_in_discover("tag", "sandbox")["error_code"] == "not_ready"
    assert api.search_discover_developers("x")["error_code"] == "not_ready"
    assert api.get_discover_hidden()["hidden"] == hidden
    removed = api.unhide_in_discover("game", "dlsite:RJ1")
    assert removed["removed"] == hidden["games"][0]
    back = api.restore_discover_hidden("game", removed["removed"])
    assert back["success"] and back["added"] and back["hidden"] == hidden
    # A restored entry goes last: the window shows it first.
    assert api.unhide_in_discover("developer", "studio x")["removed"] == "Studio X"
    back = api.restore_discover_hidden("developer", "Studio X")
    assert cast(dict[str, object], back["hidden"])["developers"] == [
        "Studio Y",
        "Studio X",
    ]
    missing = api.unhide_in_discover("tag", "not there")
    assert missing["success"] and missing["removed"] is None


def test_remove_and_restore_refuse_wrong_types(api: Api) -> None:
    assert api.unhide_in_discover("engine", "x")["error_code"] == "invalid_kind"
    assert api.unhide_in_discover("game", {"a": 1})["removed"] is None
    for kind, entry in (("game", "f95:1"), ("game", {"title": "A"}), ("tag", None)):
        assert api.restore_discover_hidden(kind, entry)["error_code"] == "invalid_entry"
    assert api.restore_discover_hidden("x", "y")["error_code"] == "invalid_kind"
    assert database.get_setting("discover_hidden") is None


def test_a_full_list_keeps_every_entry(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(discover_hidden, "TAGS_MAX", 1)
    assert api.hide_in_discover("tag", "sandbox")["success"]
    result = api.hide_in_discover("tag", "big tits")
    assert result["success"] is False and result["error_code"] == "list_full"
    assert cast(dict[str, object], _stored())["tags"] == ["sandbox"]


def test_a_failed_write_is_an_error(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> object:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "modify_setting", broken)
    for result in (
        api.hide_in_discover("tag", "sandbox"),
        api.unhide_in_discover("tag", "sandbox"),
        api.restore_discover_hidden("tag", "sandbox"),
    ):
        assert result == {"success": False, "error": "database is locked"}


def test_hides_at_the_same_time_all_stay(api: Api) -> None:
    names = [f"Studio {i}" for i in range(12)]
    ready = threading.Barrier(len(names))
    results: list[dict[str, object]] = []

    def hide(name: str) -> None:
        _ = ready.wait(10)
        results.append(api.hide_in_discover("developer", name))

    threads = [threading.Thread(target=hide, args=(name,)) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(results) == len(names) and all(item["added"] for item in results)
    stored = cast(dict[str, list[str]], _stored())
    assert sorted(stored["developers"]) == sorted(names)


def test_search_developers(api: Api) -> None:
    result = api.search_discover_developers("dev")
    assert result["success"]
    assert {"name": "EchoDev", "count": 1} in cast(list[object], result["developers"])
    for value in ("", None, 5, "\ud800"):
        assert api.search_discover_developers(value) == {
            "success": True,
            "developers": [],
        }
