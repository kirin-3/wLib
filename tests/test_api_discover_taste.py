# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of the "Your taste" window."""

import json
import sqlite3
import threading
from pathlib import Path
from typing import cast

import pytest
from discover_catalog import add_tagged_games, make_catalog

from core import database, discover_taste
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import init_db, update_setting

EMPTY = {"boost": [], "ignore": []}


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    catalog = make_catalog(tmp_path)
    add_tagged_games(catalog)
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    assert api.discover_index.ensure(catalog, "sha") is True
    return api


def _stored() -> object:
    return json.loads(database.get_setting("discover_taste") or "null")


def _tags(api: Api) -> list[dict[str, object]]:
    result = api.get_discover_taste()
    assert result["success"], result
    return cast(list[dict[str, object]], result["tags"])


def test_an_empty_library(api: Api) -> None:
    assert api.get_discover_taste() == {
        "success": True,
        "taste": EMPTY,
        "tags": [],
        "games": 0,
        "enough": False,
    }


def test_the_strongest_tags_come_first(api: Api) -> None:
    for number in range(5):
        _ = database.add_game(f"Game {number}", "", tags="rpg, animated")
    liked = database.add_game("Liked", "", tags="harem")
    database.update_game(liked, {"is_favorite": True})
    result = api.get_discover_taste()
    assert (result["games"], result["enough"]) == (6, True)
    strengths = {tag["name"]: cast(float, tag["strength"]) for tag in _tags(api)}
    assert list(strengths) == sorted(strengths, key=lambda name: -strengths[name])
    # "animated" is in more games of the catalog than "rpg".
    assert strengths["rpg"] == 1 > strengths["animated"]
    assert strengths["harem"] > 0


def test_boost_ignore_and_normal(api: Api) -> None:
    result = api.set_discover_taste("romance", "boost")
    assert result == {"success": True, "taste": {"boost": ["romance"], "ignore": []}}
    assert _stored() == result["taste"]
    assert [tag["name"] for tag in _tags(api)] == ["romance"]
    assert api.get_discover_taste()["enough"] is True
    result = api.set_discover_taste("Romance", "ignore")
    assert result["taste"] == {"boost": [], "ignore": ["Romance"]}
    # Still in the window, with the catalog's name.
    assert _tags(api) == [{"key": "romance", "name": "romance", "strength": 0.0}]
    assert api.set_discover_taste("romance", "normal")["taste"] == EMPTY
    assert _tags(api) == []


def test_reset_and_undo(api: Api) -> None:
    _ = api.set_discover_taste("romance", "boost")
    before = api.set_discover_taste("sandbox", "ignore")["taste"]
    reset = api.reset_discover_taste()
    assert reset == {"success": True, "taste": EMPTY, "removed": before}
    assert _stored() == EMPTY
    # A choice made before the Undo stays.
    _ = api.set_discover_taste("sandbox", "boost")
    undone = api.restore_discover_taste(reset["removed"])
    assert undone["taste"] == {"boost": ["sandbox", "romance"], "ignore": []}


@pytest.mark.parametrize(
    ("tag", "choice", "code"),
    [
        ("", "boost", "invalid_tag"),
        (None, "boost", "invalid_tag"),
        (5, "ignore", "invalid_tag"),
        (["romance"], "boost", "invalid_tag"),
        ("romance", "", "invalid_choice"),
        ("romance", None, "invalid_choice"),
        ("romance", ["boost"], "invalid_choice"),
        ("romance", "love", "invalid_choice"),
    ],
)
def test_wrong_arguments(api: Api, tag: object, choice: object, code: str) -> None:
    before = api.set_discover_taste("sandbox", "boost")["taste"]
    result = api.set_discover_taste(tag, choice)
    assert (result["success"], result["error_code"]) == (False, code)
    # The refused change says what is stored.
    assert result["taste"] == before == _stored()


@pytest.mark.parametrize("taste", [None, "", 5, [], {}, {"boost": [5]}])
def test_a_wrong_undo(api: Api, taste: object) -> None:
    result = api.restore_discover_taste(taste)
    assert (result["success"], result["error_code"]) == (False, "invalid_tag")


def test_a_full_list(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(discover_taste, "TAGS_MAX", 1)
    _ = api.set_discover_taste("sandbox", "boost")
    result = api.set_discover_taste("romance", "boost")
    assert result["error_code"] == "list_full" and "at most 1" in str(result["error"])
    assert _stored() == {"boost": ["sandbox"], "ignore": []}


def test_hidden_tags_are_left_out(api: Api) -> None:
    for number in range(5):
        _ = database.add_game(f"Game {number}", "", tags="rpg, animated, harem")
    _ = api.set_discover_taste("harem", "boost")
    assert api.hide_in_discover("tag", "harem")["success"]
    assert api.hide_in_discover("tag", "rpg")["success"]
    assert [tag["name"] for tag in _tags(api)] == ["animated"]


def test_two_changes_at_once_both_stay(api: Api) -> None:
    names = [f"tag {number}" for number in range(8)]
    threads = [
        threading.Thread(target=api.set_discover_taste, args=(name, "boost"))
        for name in names
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(cast(dict[str, list[str]], _stored())["boost"]) == names


def test_changes_need_no_catalog(api: Api) -> None:
    update_setting("catalog_enabled", "0")
    assert api.get_discover_taste()["error_code"] == "catalog_off"
    assert api.set_discover_taste("romance", "boost")["success"]
    assert api.reset_discover_taste()["success"]


def test_a_database_error_is_an_answer(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "modify_setting", fail)
    monkeypatch.setattr(database, "get_library_signals", fail)
    for result in (
        api.get_discover_taste(),
        api.set_discover_taste("romance", "boost"),
        api.reset_discover_taste(),
        api.restore_discover_taste({"boost": ["romance"]}),
    ):
        assert result == {"success": False, "error": "database is locked"}
