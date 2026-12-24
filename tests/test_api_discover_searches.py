# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of Discover's saved searches."""

import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from core import database, discover_searches
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import init_db, update_setting

EMPTY = {"searches": [], "default": ""}
KEY = "discover_saved_searches"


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
    return Api()


def _stored() -> object:
    return json.loads(database.get_setting(KEY) or "null")


def _names(reply: dict[str, object]) -> list[str]:
    saved = cast(discover_searches.SavedSearches, reply["saved"])
    return [item["name"] for item in saved["searches"]]


def test_save_rename_default_delete_and_undo(api: Api) -> None:
    # No catalog is installed: none of this needs one.
    assert api.get_discover_searches() == {"success": True, "saved": EMPTY}
    filters = {"includeSites": ["vndb"], "sort": "rating"}
    entry = {"name": "My VNs", "search": "academy", "filters": filters}
    reply = api.save_discover_search("My VNs", "academy", filters, "create")
    assert reply == {"success": True, "saved": {"searches": [entry], "default": ""}}
    assert _stored() == reply["saved"]
    assert api.save_discover_search("B", "", {"hideLibrary": True})["success"]

    assert api.set_default_discover_search("My VNs")["success"]
    reply = api.rename_discover_search("My VNs", "VNs")
    assert _names(reply) == ["VNs", "B"]
    assert cast(dict[str, object], reply["saved"])["default"] == "VNs"

    reply = api.delete_discover_search("VNs")
    assert _names(reply) == ["B"]
    assert reply["removed"] == {**entry, "name": "VNs"}
    assert (reply["index"], reply["was_default"]) == (0, True)
    reply = api.restore_discover_search(reply["removed"], 0, True)
    assert _names(reply) == ["VNs", "B"]
    assert cast(dict[str, object], _stored())["default"] == "VNs"

    assert api.set_default_discover_search("")["success"]
    assert api.get_discover_searches()["saved"] == _stored()
    assert cast(dict[str, object], _stored())["default"] == ""


def test_create_with_a_used_name_asks_first(api: Api) -> None:
    assert api.save_discover_search("My VNs", "a", {})["success"]
    before = _stored()
    reply = api.save_discover_search("my vns", "b", {})
    assert reply["error_code"] == "name_in_use"
    assert reply["saved"] == before == _stored()
    reply = api.save_discover_search("my vns", "b", {}, "replace")
    assert reply["success"] and _names(reply) == ["my vns"]


def test_every_error_code(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    assert api.save_discover_search("A", "a", {})["success"]
    before = _stored()
    monkeypatch.setattr(discover_searches, "SEARCHES_MAX", 1)
    calls: list[tuple[dict[str, object], str]] = [
        (api.save_discover_search(" ", "a", {}), "invalid_name"),
        (api.save_discover_search("B", "a", {}), "list_full"),
        (api.save_discover_search("B", "a", {}, "update"), "not_found"),
        (api.save_discover_search("B", "a", None), "invalid_entry"),
        (api.save_discover_search("B", "a", {}, "x"), "invalid_entry"),
        (api.rename_discover_search("A", ""), "invalid_name"),
        (api.rename_discover_search("B", "C"), "not_found"),
        (api.delete_discover_search("B"), "not_found"),
        (api.set_default_discover_search("B"), "not_found"),
        (api.restore_discover_search(None, 0, False), "invalid_entry"),
        (
            api.restore_discover_search({"name": "a", "filters": {}}, 0, False),
            "name_in_use",
        ),
    ]
    for reply, code in calls:
        assert reply["success"] is False and reply["error"]
        assert reply["error_code"] == code
        # The page shows what is stored now.
        assert reply["saved"] == before
    assert _stored() == before


@pytest.mark.parametrize("bad", [None, 1, True, [], {}, ["A"], "\ud800"])
def test_wrong_argument_types(api: Api, bad: object) -> None:
    assert api.save_discover_search("A", "a", {})["success"]
    before = _stored()
    assert api.save_discover_search(bad, "a", {})["success"] is False
    assert api.rename_discover_search(bad, "B")["success"] is False
    assert api.rename_discover_search("A", bad)["success"] is False
    assert api.delete_discover_search(bad)["success"] is False
    assert api.restore_discover_search(bad, bad, bad)["success"] is False
    assert api.save_discover_search("B", "a", {}, bad)["success"] is False
    assert api.set_default_discover_search(bad)["success"] is False
    assert _stored() == before


def test_two_changes_at_once_both_survive(api: Api) -> None:
    barrier = threading.Barrier(8)

    def save(index: int) -> None:
        _ = barrier.wait()
        assert api.save_discover_search(f"S{index}", "x", {})["success"]

    threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(_names(api.get_discover_searches())) == [f"S{i}" for i in range(8)]


def test_a_database_error_is_reported(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "modify_setting", locked)
    monkeypatch.setattr(database, "get_setting", locked)
    calls: list[Callable[[], dict[str, object]]] = [
        api.get_discover_searches,
        lambda: api.save_discover_search("A", "a", {}),
        lambda: api.rename_discover_search("A", "B"),
        lambda: api.delete_discover_search("A"),
        lambda: api.restore_discover_search({"name": "A", "filters": {}}, 0, False),
        lambda: api.set_default_discover_search("A"),
    ]
    for call in calls:
        assert call() == {"success": False, "error": "database is locked"}
