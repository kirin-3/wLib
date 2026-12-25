# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of "New games" and "Mark all as seen" on the Discover page."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from discover_catalog import FIRST_SEEN, make_catalog

from core import catalog_discover, database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import init_db, update_setting

DAY_2, DAY_3, DAY_4 = (f"2026-01-0{day}T06:00:22Z" for day in (2, 3, 4))
UNTIL, START = "discover_seen_until", "discover_seen_start"


def _date(catalog: Path, *dates: tuple[str, str, object, str]) -> None:
    with closing(sqlite3.connect(catalog)) as conn, conn:
        for table, key, value, first_seen in dates:
            _ = conn.execute(
                f"UPDATE {table} SET first_seen = ? WHERE {key} = ?",
                (first_seen, value),
            )


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    """The first catalog had all games from the same day; the next one adds
    f95:200 (day 2) and lc:400 (day 3)."""
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    catalog = make_catalog(tmp_path)
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    assert api.discover_index.ensure(catalog, "sha") is True
    _date(
        catalog,
        ("f95_threads", "thread_id", 200, DAY_2),
        ("lc_threads", "thread_id", 400, DAY_3),
    )
    assert api.discover_index.ensure(catalog, "sha 2") is True
    return api


def _new(api: Api, **params: object) -> list[str]:
    result = api.search_discover({"new_only": True, "sort": "added", **params})
    assert result["success"], result
    games = cast(list[dict[str, object]], result["games"])
    assert result["total"] == len(games)
    return [str(game["key"]) for game in games]


def _dates(api: Api) -> dict[str, object]:
    return cast(dict[str, object], api.search_discover({})["added"])


def _add_newer(api: Api, tmp_path: Path) -> None:
    """A newer catalog with vndb:v88 (day 4)."""
    catalog = tmp_path / "catalog.db"
    _date(catalog, ("vndb_vns", "vn_id", "v88", DAY_4))
    assert api.discover_index.ensure(catalog, "sha 3") is True


def test_games_added_since_the_first_start_are_new(api: Api) -> None:
    assert database.get_setting(START) == FIRST_SEEN
    assert database.get_setting(UNTIL) is None
    assert _dates(api) == {"since": FIRST_SEEN, "until": DAY_3, "any": True}
    assert _new(api) == ["lc:400", "f95:200"]
    assert api.search_discover({})["total"] == 6
    # Only `true` turns the filter on.
    for value in (False, 1, "true", None):
        assert api.search_discover({"new_only": value})["total"] == 6
    # Looking does not mark.
    assert _new(api) == ["lc:400", "f95:200"]


def test_the_page_cannot_send_a_date(api: Api) -> None:
    for name in ("added_after", "since", "until", "added"):
        assert _new(api, **{name: DAY_2}) == ["lc:400", "f95:200"]


def test_mark_and_undo_without_an_earlier_date(api: Api) -> None:
    marked = api.mark_discover_seen(DAY_3)
    assert marked == {"success": True, "since": DAY_3, "previous": "", "count": 2}
    assert _new(api) == [] and _dates(api) == {
        "since": DAY_3,
        "until": DAY_3,
        "any": False,
    }
    undone = api.restore_discover_seen(marked["since"], marked["previous"])
    assert undone == {"success": True, "since": FIRST_SEEN}
    assert _new(api) == ["lc:400", "f95:200"]
    # "" says "not set" in a backup or a sync file.
    assert database.get_setting(UNTIL) == ""


def test_mark_and_undo_with_an_earlier_date(api: Api) -> None:
    update_setting(UNTIL, DAY_2)
    assert _new(api) == ["lc:400"]
    marked = api.mark_discover_seen(DAY_3)
    assert (marked["previous"], marked["count"]) == (DAY_2, 1)
    assert api.restore_discover_seen(DAY_3, DAY_2)["since"] == DAY_2
    assert _new(api) == ["lc:400"]
    assert database.get_setting(START) == FIRST_SEEN


def test_undo_keeps_a_later_date(api: Api, tmp_path: Path) -> None:
    marked = api.mark_discover_seen(DAY_3)
    _add_newer(api, tmp_path)
    update_setting(UNTIL, DAY_4)  # a sync
    undone = api.restore_discover_seen(marked["since"], marked["previous"])
    assert undone == {"success": True, "since": DAY_4}
    assert database.get_setting(UNTIL) == DAY_4


def test_games_of_a_catalog_installed_meanwhile_stay_new(
    api: Api, tmp_path: Path
) -> None:
    until = _dates(api)["until"]
    _add_newer(api, tmp_path)
    marked = api.mark_discover_seen(until)
    assert (marked["since"], marked["count"]) == (DAY_3, 2)
    assert _new(api) == ["vndb:v88"]


def test_a_date_newer_than_the_index_is_lowered(api: Api, tmp_path: Path) -> None:
    marked = api.mark_discover_seen("2099-01-01T00:00:00Z")
    assert (marked["since"], marked["count"]) == (DAY_3, 2)
    assert database.get_setting(UNTIL) == DAY_3
    _add_newer(api, tmp_path)
    assert _new(api) == ["vndb:v88"]


def test_marking_never_moves_the_date_back(api: Api) -> None:
    update_setting(UNTIL, DAY_3)
    marked = api.mark_discover_seen(DAY_2)
    assert marked == {"success": True, "since": DAY_3, "previous": DAY_3, "count": 0}
    assert database.get_setting(UNTIL) == DAY_3


def test_nothing_new_stores_nothing(api: Api) -> None:
    marked = api.mark_discover_seen(FIRST_SEEN)
    assert marked == {
        "success": True,
        "since": FIRST_SEEN,
        "previous": "",
        "count": 0,
    }
    assert database.get_setting(UNTIL) is None
    assert api.restore_discover_seen(FIRST_SEEN, "")["since"] == FIRST_SEEN
    assert database.get_setting(UNTIL) is None


def test_a_new_listing_of_an_older_game_is_no_new_game(
    api: Api, tmp_path: Path
) -> None:
    _ = api.mark_discover_seen(DAY_3)
    # The LC thread of f95:100.
    catalog = tmp_path / "catalog.db"
    _date(catalog, ("lc_threads", "thread_id", 300, DAY_4))
    assert api.discover_index.ensure(catalog, "sha 3") is True
    assert _new(api) == []
    assert _dates(api) == {"since": DAY_3, "until": DAY_4, "any": False}


def test_the_count_leaves_out_hidden_games(api: Api) -> None:
    assert api.hide_in_discover("game", "lc:400")["success"]
    assert _new(api) == ["f95:200"]
    assert api.mark_discover_seen(DAY_3)["count"] == 1
    # The hidden game is seen too.
    assert api.unhide_in_discover("game", "lc:400")["success"]
    assert _new(api) == []


BAD_DATES = (None, "", 5, True, [DAY_2], {"until": DAY_2}, "soon", "2026-01-02")


@pytest.mark.parametrize("bad", BAD_DATES)
def test_bad_dates(api: Api, bad: object) -> None:
    replies = [api.mark_discover_seen(bad), api.restore_discover_seen(bad, "")]
    if bad != "":
        replies.append(api.restore_discover_seen(DAY_3, bad))
    for reply in replies:
        assert reply["success"] is False and reply["error"]
        assert reply["error_code"] == "invalid_date"
    assert database.get_setting(UNTIL) is None


def test_an_undo_never_moves_the_date_forward(api: Api) -> None:
    _ = api.mark_discover_seen(DAY_3)
    reply = api.restore_discover_seen(DAY_3, DAY_4)
    assert reply["error_code"] == "invalid_date"
    assert database.get_setting(UNTIL) == DAY_3


def test_without_a_ready_index(api: Api) -> None:
    marked = api.mark_discover_seen(DAY_3)
    api.discover_index.path.unlink()
    assert api.mark_discover_seen(DAY_3)["error_code"] == "not_ready"
    # The Undo needs no index.
    assert api.restore_discover_seen(marked["since"], "")["since"] == FIRST_SEEN
    update_setting("catalog_enabled", "0")
    assert api.mark_discover_seen(DAY_3)["error_code"] == "catalog_off"


def test_a_catalog_without_dates(api: Api, tmp_path: Path) -> None:
    catalog = tmp_path / "catalog.db"
    with closing(sqlite3.connect(catalog)) as conn, conn:
        for table in catalog_discover._ENTRY_TABLES.values():  # pyright: ignore[reportPrivateUsage]
            _ = conn.execute(f"UPDATE {table[0]} SET first_seen = ''")
    assert api.get_discover_status()["dates"] is True
    assert api.discover_index.ensure(catalog, "no dates") is True
    assert api.get_discover_status()["dates"] is False
    assert api.mark_discover_seen(DAY_3)["error_code"] == "no_dates"
    # The filter has no effect, and the sort is the default one.
    result = api.search_discover({"new_only": True, "sort": "added"})
    assert result["total"] == 6
    assert result["games"] == api.search_discover({})["games"]
    assert result["added"] == {"since": "", "until": "", "any": False}


def test_for_you_has_the_dates_too(api: Api) -> None:
    result = api.search_discover({"sort": "for_you", "new_only": True})
    assert result["total"] == 2 and "ranking" in result
    assert result["added"] == {"since": FIRST_SEEN, "until": DAY_3, "any": True}


def test_a_failed_write_is_an_answer(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object) -> object:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(database, "modify_setting", fail)
        for reply in (
            api.mark_discover_seen(DAY_3),
            api.restore_discover_seen(DAY_3, ""),
        ):
            assert reply == {"success": False, "error": "database is locked"}
    assert _new(api) == ["lc:400", "f95:200"]
