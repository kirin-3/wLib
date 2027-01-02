# SPDX-License-Identifier: GPL-3.0-or-later
"""Version-tolerant helper that drives one wLib tree's backend.

The compatibility suite runs this file with the Python of any wLib release
from v0.4.0 on (and of this tree), with the working folder set to that
release's checkout. It touches only the backend: no Qt window, no network.
The caller sets ``HOME``, ``USERPROFILE`` and ``WLIB_DATA_DIR`` to a temporary
folder, so a run never reads or writes a real library.

Commands (each writes JSON to the path it gets):

- ``seed`` adds the fixed compatibility library (``--link-sites-game``: only
  the game with Anime-Sharing and itch.io links; ``--library-features``:
  only the games with series, launch commands and an EasyRPG choice, plus
  a series filter preset and global launch commands; ``--source-rich``: only
  the source-rich library with every per-game preference column, protected
  blanks, two DLsite editions, an offline local game and device-local account
  data); ``--game-versions``: only the game-versions library with an
  ``installed`` version, a ``kept`` version folder, an ordinary launch target,
  version events and both new settings).
- ``versions-state OUT`` writes the seeded game, its launch targets, version
  events (when the table exists) and both version settings.
- ``launch-target --title TITLE --label LABEL OUT`` launches one launch target
  as an ordinary target through ``Api`` and waits for it to exit.
- ``delete-target --title TITLE --label LABEL OUT`` deletes one launch target
  through ``Api``.
- ``export BACKUP SYNC`` writes a full backup and a sync file.
- ``import FILE --mode backup|sync`` applies a backup or sync file.
- ``dump OUT`` writes every game row (with links) and the settings.
- ``schema OUT`` writes the table, column and index list.
- ``edit`` changes one game the way an update check and the user would.
- ``check OUT`` runs a mocked full update check (this tree only).
- ``fields OUT`` writes the exported game field names.
- ``latest-sites VALUE... --out OUT`` writes how the tree reads each value.
- ``lc-use OUT [--legacy]`` writes LC use for every game in the library.
- ``sync FOLDER OUT`` runs one folder sync and writes its status.
- ``seed-source-choices`` turns VNDB off in the sites setting.
- ``source-use OUT [--legacy]`` writes, per game, the non-LC sources it uses
  and its latest site (``--legacy``: the rule of wLib 1.1.0).
- ``seed-queue OUT`` adds a paused F95 and DLsite file-host download and a
  Ryuugames browser row, and writes their ids.
- ``queue OUT [--remove ID ...]`` starts the backend, lists the queue,
  removes the given downloads and lists it again.
- ``catalog-install OUT [--optional]`` installs the catalog from
  ``WLIB_CATALOG_MANIFEST_URL`` (``--optional``: with optional data on, and
  writes the installed packages and the fixture's gallery).
- ``catalog-remove-packages OUT`` removes the optional packages.
- ``account OUT`` writes where the device-local account marker is.
- ``where OUT`` writes the data folder the tree's backend uses (before it
  opens the database).
- ``catalog-view OUT`` writes the Discover cards, identities and tags built
  from the installed ``catalog.db``, and the catalog values of the five sites.

Only the standard library and the tree's own ``core`` package are imported,
so the file must stay valid Python 3.12 without third-party imports.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from collections.abc import Callable
from typing import Any

sys.path.insert(0, os.getcwd())

# The fixed library. Every value is one an older wLib accepts; a column the
# tree does not have is skipped when the game is written.
FIXED_TIME = "2026-01-02T03:04:05Z"
LATER_TIME = "2026-02-03T04:05:06Z"
UPDATE_NOW = "2026-03-01T12:00:00Z"
LC_WRITER_TITLE = "Compat New LC Thread"
# Sites turned off in Settings by `seed-source-choices` (sources_off).
SOURCES_OFF = ["vndb"]
# The device override `seed-source-choices` writes next to `SOURCES_OFF`.
DEVICE_SOURCES_OFF = ["vndb", "dlsite"]

SEED_GAMES: list[dict[str, Any]] = [
    {
        "key": "f95_only",
        "title": "Compat F95 Only",
        "developer": "Dev One",
        "f95_url": "https://f95zone.to/threads/compat-f95-only.100001/",
        "exe_path": "/games/f95only/game.sh",
        "version": "0.1",
        "columns": {
            "latest_version": "0.2",
            "f95_latest_version": "0.2",
            "f95_latest_at": FIXED_TIME,
            "latest_site": "f95",
            "engine": "Ren'Py",
        },
    },
    {
        "key": "lc_only",
        "title": "Compat LC Only",
        "developer": "Dev Two",
        "exe_path": "/games/lconly/game.sh",
        "version": "1.0",
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200001/",
            "lc_mode": "on",
            "lc_latest_version": "1.1",
            "lc_latest_at": FIXED_TIME,
            "latest_version": "1.1",
            "latest_site": "lc",
            "lc_thread_completed": 0,
        },
    },
    {
        "key": "both_tie",
        "title": "Compat Both Tie",
        "developer": "Dev Three",
        "f95_url": "https://f95zone.to/threads/compat-both.100002/",
        "exe_path": "/games/both/game.sh",
        "version": "0.9",
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200002/",
            "lc_mode": "on",
            "f95_latest_version": "1.0",
            "f95_latest_at": FIXED_TIME,
            "lc_latest_version": "1.0",
            "lc_latest_at": FIXED_TIME,
            "latest_version": "1.0",
            "latest_site": "both",
            "thread_completed": 1,
            "lc_thread_completed": 1,
        },
    },
    {
        "key": "ryuugames_only",
        "title": "Compat Ryuugames Only",
        "developer": "Dev Four",
        "exe_path": "/games/ryuu/game.exe",
        "version": "1.0",
        "links": [
            {
                "source": "ryuugames",
                "url": "https://www.ryuugames.com/?p=4242",
            }
        ],
        "columns": {"latest_version": "1.2", "latest_site": "ryuugames"},
    },
    {
        "key": "dlsite_f95",
        "title": "Compat DLsite And F95",
        "developer": "Dev Five",
        "f95_url": "https://f95zone.to/threads/compat-dlsite.100003/",
        "exe_path": "/games/dlsite/game.exe",
        "version": "2.0",
        "links": [
            {
                "source": "dlsite",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html",
            },
            {"source": "patreon", "url": "https://www.patreon.com/compatdev"},
        ],
        "columns": {
            "f95_latest_version": "2.1",
            "f95_latest_at": FIXED_TIME,
            "latest_version": "2.1",
            "latest_site": "f95",
            "thread_onhold": 1,
            "thread_abandoned": 0,
            "thread_states_at": FIXED_TIME,
        },
    },
    {
        "key": "local_only",
        "title": "Compat Local Only",
        "developer": "",
        "exe_path": "/games/local/start.sh",
        "version": "",
        "columns": {},
    },
    {
        "key": "wishlist",
        "title": "Compat Wishlist",
        "developer": "Dev Seven",
        "f95_url": "https://f95zone.to/threads/compat-wishlist.100004/",
        "exe_path": "",
        "version": "",
        "columns": {
            "f95_latest_version": "0.3",
            "f95_latest_at": FIXED_TIME,
            "latest_version": "0.3",
            "latest_site": "f95",
        },
    },
    {
        "key": "archived",
        "title": "Compat Archived",
        "developer": "Dev Eight",
        "f95_url": "https://f95zone.to/threads/compat-archived.100005/",
        "exe_path": "/games/archived/game.sh",
        "version": "1.0",
        "columns": {
            "play_status": "Archived",
            "f95_latest_version": "1.0",
            "latest_version": "1.0",
            "latest_site": "f95",
            "thread_abandoned": 1,
            "thread_onhold": 0,
            "thread_states_at": FIXED_TIME,
        },
    },
    {
        "key": "user_state",
        "title": "Compat User State",
        "developer": "Dev Nine",
        "f95_url": "https://f95zone.to/threads/compat-user-state.100006/",
        "exe_path": "/games/userstate/game.sh",
        "version": "0.5",
        "columns": {
            "f95_latest_version": "0.6",
            "f95_latest_at": LATER_TIME,
            "latest_version": "0.6",
            "latest_site": "f95",
            "play_status": "Playing",
            "finished_version": "0.4",
            "last_played_version": "0.5",
            "skipped_version": "0.6",
            "is_favorite": 1,
            "rating": "4.5/5 (12 reviews)",
            "rating_graphics": 4.0,
            "rating_story": 3.5,
            "rating_fappability": 5.0,
            "rating_gameplay": 2.5,
            "progress": "Chapter 3",
            "playtime_seconds": 3600,
            "last_played": "2026-01-05T10:00:00+00:00",
            "last_installed_at": "2026-01-04T09:00:00+00:00",
            "date_added": "2026-01-01T08:00:00+00:00",
            "collections": '["Compat Favorites"]',
            "note_links": '[{"url": "https://example.com/guide", "label": "Guide"}]',
            "notes": "Compat note text",
            "tags": "3dcg, male protagonist",
        },
    },
]

UPDATE_CHECK_GAMES: list[dict[str, Any]] = [
    {
        "key": "lc_legacy_default",
        "title": "Compat LC Legacy Default",
        "f95_url": "https://f95zone.to/threads/compat-lc-default.100007/",
        "exe_path": "/games/lcdefault/game.sh",
        "version": "1.0",
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200007/",
            "lc_mode": "",
        },
    },
    {
        "key": "lc_primary",
        "title": "Compat LC Primary",
        "f95_url": "https://f95zone.to/threads/compat-lc-primary.100008/",
        "exe_path": "/games/lcprimary/game.sh",
        "version": "1.0",
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200008/",
            "lc_mode": "on",
            "primary_source": "lc",
        },
    },
    {
        "key": "ryuugames_local",
        "title": "Compat Ryuugames Local",
        "exe_path": "/games/ryuulocal/game.exe",
        "version": "1.0",
        "links": [{"source": "ryuugames", "url": "https://www.ryuugames.com/?p=4243"}],
        "columns": {},
    },
    {
        # The user turned the own DLsite link off (key in ignored_sources).
        "key": "dlsite_turned_off",
        "title": "Compat DLsite Turned Off",
        "f95_url": "https://f95zone.to/threads/compat-dlsite-off.100010/",
        "exe_path": "/games/dlsiteoff/game.exe",
        "version": "1.0",
        "links": [
            {
                "source": "dlsite",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000010.html",
            },
            {"source": "vndb", "url": "https://vndb.org/v4242"},
        ],
        "columns": {"ignored_sources": '["dlsite:RJ01000010"]'},
    },
    {
        # F95 must keep deciding the latest version next to Ryuugames.
        "key": "f95_ryuugames",
        "title": "Compat F95 And Ryuugames",
        "f95_url": "https://f95zone.to/threads/compat-f95-ryuu.100011/",
        "exe_path": "/games/f95ryuu/game.exe",
        "version": "0.8",
        "links": [{"source": "ryuugames", "url": "https://www.ryuugames.com/?p=4244"}],
        "columns": {},
    },
    {
        # The user turned the own F95 thread off (its key in ignored_sources):
        # this tree uses only the Ryuugames link, older wLib still uses F95.
        "key": "f95_turned_off",
        "title": "Compat F95 Turned Off",
        "f95_url": "https://f95zone.to/threads/compat-f95-off.100014/",
        "exe_path": "/games/f95off/game.exe",
        "version": "0.8",
        "links": [{"source": "ryuugames", "url": "https://www.ryuugames.com/?p=4246"}],
        "columns": {"ignored_sources": '["f95:100014"]'},
    },
    {
        # The only thread is turned off, so the Ryuugames version counts.
        "key": "lc_off_ryuugames",
        "title": "Compat LC Off Ryuugames",
        "exe_path": "/games/lcoffryuu/game.exe",
        "version": "1.0",
        "links": [{"source": "ryuugames", "url": "https://www.ryuugames.com/?p=4245"}],
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200012/",
            "lc_mode": "off",
        },
    },
    {
        # A DLsite purchase import: wishlisted, no thread, a user DLsite link.
        "key": "dlsite_purchase",
        "title": "Compat DLsite Purchase",
        "developer": "Compat Circle",
        "exe_path": "",
        "links": [
            {
                "source": "dlsite",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000060.html",
            }
        ],
        "columns": {},
    },
    {
        # VNDB lists it as finished (VNDB_ANSWERS); no thread.
        "key": "vndb_finished",
        "title": "Compat VNDB Finished",
        "exe_path": "/games/vndbfinished/game.exe",
        "version": "1.0",
        "links": [{"source": "vndb", "url": "https://vndb.org/v90001"}],
        "columns": {},
    },
    {
        # VNDB lists it as cancelled; no thread.
        "key": "vndb_cancelled",
        "title": "Compat VNDB Cancelled",
        "exe_path": "/games/vndbcancelled/game.exe",
        "version": "1.0",
        "links": [{"source": "vndb", "url": "https://vndb.org/v90002"}],
        "columns": {},
    },
    {
        # The F95 thread keeps deciding the status next to a finished VNDB entry.
        "key": "f95_vndb",
        "title": "Compat F95 And VNDB",
        "f95_url": "https://f95zone.to/threads/compat-f95-vndb.100012/",
        "exe_path": "/games/f95vndb/game.exe",
        "version": "0.5",
        "links": [{"source": "vndb", "url": "https://vndb.org/v90003"}],
        "columns": {},
    },
    {
        "key": "steam_only",
        "title": "Compat Steam Only",
        "exe_path": "/games/steamonly/game.exe",
        "version": "1.0",
        "links": [
            {"source": "steam", "url": "https://store.steampowered.com/app/9000001/"}
        ],
        "columns": {},
    },
    {
        "key": "f95_steam",
        "title": "Compat F95 And Steam",
        "f95_url": "https://f95zone.to/threads/compat-f95-steam.100013/",
        "exe_path": "/games/f95steam/game.exe",
        "version": "0.5",
        "links": [
            {"source": "steam", "url": "https://store.steampowered.com/app/9000002/"}
        ],
        "columns": {},
    },
]


# F95 answers by thread id: a version, or an error payload.
F95_ANSWERS: dict[str, dict[str, object]] = {
    "100001": {"success": True, "version": "0.3"},
    "100002": {"success": True, "version": "1.1"},
    "100003": {"success": True, "version": "2.1"},
    "100004": {"success": True, "version": "0.4"},
    "100006": {
        "success": False,
        "error": "Too many requests",
        "code": "rate_limited",
    },
    "100007": {"success": True, "version": "1.1"},
    "100008": {"success": True, "version": "1.1"},
    "100010": {"success": True, "version": "1.1"},
    "100011": {"success": True, "version": "0.9"},
    "100012": {"success": True, "version": "0.6"},
    "100013": {"success": True, "version": "0.6"},
    "100014": {"success": True, "version": "0.9"},
}
F95_CATALOG: dict[str, dict[str, object]] = {
    "100001": {
        "version": "0.3",
        "ts": 1772366400,
        "thread_onhold": True,
        "thread_abandoned": False,
        "thread_states_seen_at": "2026-02-20T00:00:00Z",
    },
    "100003": {
        "version": "2.1",
        "ts": 1767323045,
        "thread_onhold": False,
        "thread_abandoned": True,
        "thread_states_seen_at": "2026-02-21T00:00:00Z",
    },
    "100008": {
        "version": "1.1",
        "ts": 1772366400,
        "thread_onhold": False,
        "thread_abandoned": False,
        "thread_states_seen_at": "2026-02-20T00:00:00Z",
    },
}
# VNDB development status by VN id (0 finished, 1 in development, 2 cancelled).
VNDB_ANSWERS: dict[str, int] = {
    "v90001": 0,
    "v90002": 2,
    "v90003": 0,
    "v4242": 1,
}
# Games whose thread flags VNDB decides (no thread in use), with the flags it
# gives; wLib 1.1.0 leaves them unset (compatibility suite lists them).
VNDB_STATUS_GAMES: dict[str, dict[str, int]] = {
    "Compat VNDB Finished": {"thread_completed": 1},
    "Compat VNDB Cancelled": {
        "thread_completed": 0,
        "thread_onhold": 0,
        "thread_abandoned": 1,
    },
}
LC_FEED = [
    {
        "id": 200001,
        "node_id": 6,
        "version": "1.2",
        "timestamp": 1772280000,
        "badges": [{"name": "Completed"}],
    },
    {
        "id": 200002,
        "node_id": 6,
        "version": "1.1",
        "timestamp": 1772366400,
        "badges": [],
    },
    {
        "id": 200007,
        "node_id": 6,
        "version": "1.2",
        "timestamp": 1772366400,
        "badges": [],
    },
    {
        "id": 200008,
        "node_id": 6,
        "version": "1.2",
        "timestamp": 1772366400,
        "badges": [{"name": "Abandoned"}],
    },
]


def _mock_sources(setattr_: Any, api: object) -> None:
    from core import database, extension_bridge, game_lookup

    def fetch(url: str, *, site: str) -> extension_bridge.BridgeResponse:
        assert site == "lc" and "/latest-updates/api?" in url
        body = json.dumps(
            {"status": "ok", "result": {"items": LC_FEED, "hasMore": False}}
        )
        return extension_bridge.BridgeResponse(200, url, body)

    setattr_(extension_bridge, "is_available", lambda *, site="f95": site == "lc")
    setattr_(extension_bridge, "fetch", fetch)
    setattr_(game_lookup, "lc_thread_entries", lambda ids: {})
    setattr_(
        game_lookup,
        "f95_thread_entries",
        lambda ids: {i: F95_CATALOG[i] for i in ids if i in F95_CATALOG},
    )

    def resolve_page(url: str, ids: object = ()) -> dict[str, object]:
        _ = ids
        assert "ryuugames" in url
        return {"catalog_entry": {"version": "1.3"}}

    setattr_(game_lookup, "resolve_page", resolve_page)
    setattr_(database, "utc_now_iso", lambda: UPDATE_NOW)

    def check_versions(
        urls: list[str], callback: Callable[[str, object], bool]
    ) -> dict[str, object]:
        from core.f95zone import extract_thread_id

        for url in urls:
            answer = F95_ANSWERS.get(extract_thread_id(url))
            if answer is None:
                continue
            if not callback(url, dict(answer)):
                break
        return {}

    def thread_metadata(url: str) -> dict[str, object]:
        _ = url
        return {
            "success": True,
            "version": "0.4",
            "thread_completed": True,
            "thread_onhold": False,
            "thread_abandoned": False,
        }

    scraper = getattr(api, "scraper")
    setattr_(scraper, "check_versions", check_versions)
    setattr_(scraper, "get_thread_metadata", thread_metadata)

    # Ryuugames versions are read live here (design D6); the answer gives the
    # version and time the catalog gives, so the results stay the same. The
    # probe also runs in older trees, which have no live reader.
    try:
        from core import ryuugames
    except ImportError:
        return

    def post_versions(post_ids: list[str]) -> ryuugames.PostVersions:
        found = ryuugames.PostVersion("1.3", UPDATE_NOW.removesuffix("Z"))
        return ryuugames.PostVersions(found={pid: found for pid in post_ids})

    setattr_(ryuugames, "post_versions", post_versions)

    # VNDB values and statuses are read live (vndb-steam-providers); older
    # trees have no reader.
    try:
        from core import vndb
    except ImportError:
        return

    def read_vns(ids: list[str], *, cancelled: object = None) -> object:
        _ = cancelled
        return vndb.VnReads(
            found={
                vid: vndb.parse_vn(
                    {"id": vid, "title": f"Compat Novel {vid}", "devstatus": status}
                )
                for vid in ids
                if (status := VNDB_ANSWERS.get(vid)) is not None
            }
        )

    setattr_(vndb, "read_vns", read_vns)

    try:
        from core import steam_store
    except ImportError:
        return

    def read_apps(ids: list[str], *, cancelled: object = None) -> object:
        _ = cancelled
        return steam_store.AppReads(
            found={
                app_id: steam_store.AppRead(
                    values={"title": f"Compat Steam App {app_id}"}, tag_ids=()
                )
                for app_id in ids
                if app_id.startswith("900000")
            }
        )

    setattr_(steam_store, "read_apps", read_apps)


class _InlineThread:
    def __init__(
        self,
        target: Callable[..., object],
        args: tuple[object, ...] = (),
        daemon: object = None,
    ) -> None:
        _ = daemon
        self._run: Callable[[], object] = lambda: target(*args)

    def start(self) -> None:
        _ = self._run()


def mocked_update_check(setattr_: Any = setattr) -> dict[str, object]:
    """Run a full update check of this tree with fixed answers, no requests.

    Only for this tree: it uses the current update-check code. `setattr_`
    is `monkeypatch.setattr` in tests and plain `setattr` in a probe run.
    """
    import threading

    database = _database()
    from core.api import Api

    database.update_setting("lc_enabled", "0")
    database.update_setting("catalog_enabled", "1")
    api = Api()
    _mock_sources(setattr_, api)
    setattr_(threading, "Thread", _InlineThread)
    started = api.check_all_updates()
    if not started.get("success"):
        raise RuntimeError(f"update check did not start: {started}")
    status = api.get_update_status()
    return {str(key): value for key, value in status.items()}


def _database() -> Any:
    from core import database

    return database


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    ]


def _init() -> Any:
    database = _database()
    database.init_db()
    return database


def _add_links(database: Any, game_id: int, links: list[dict[str, str]]) -> None:
    try:
        from core import store_links
    except ImportError:
        return  # Releases before store links have no links table.

    parse = getattr(store_links, "parse_store_link", None)
    parsed = [parse(link["url"]) if parse is not None else None for link in links]
    replace = getattr(database, "replace_game_links", None)
    if replace is not None and all(item is not None for item in parsed):
        replace(game_id, "user", parsed)
        return
    with closing(database.get_connection()) as conn:
        if "game_links" not in {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }:
            return
        cols = _columns(conn, "game_links")
        for link, item in zip(links, parsed, strict=True):
            values: dict[str, object] = {
                "game_id": game_id,
                "source": item["source"] if item is not None else link["source"],
                "external_id": item["id"] if item is not None else link["url"],
                "url": item["url"] if item is not None else link["url"],
            }
            if "origin" in cols:
                values["origin"] = "user"
            names = [name for name in values if name in cols]
            conn.execute(
                f"INSERT OR IGNORE INTO game_links ({', '.join(names)}) "
                + f"VALUES ({', '.join('?' for _ in names)})",
                [values[name] for name in names],
            )
        conn.commit()


def seed(games: list[dict[str, Any]] | None = None) -> dict[str, int]:
    database = _init()
    with closing(database.get_connection()) as conn:
        # Memberships only show for collections in the registry.
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("collections", '["Compat Favorites"]'),
        )
        conn.commit()
    ids: dict[str, int] = {}
    for game in SEED_GAMES if games is None else games:
        game_id = database.add_game(
            game["title"],
            game["exe_path"],
            game.get("f95_url", ""),
            game.get("version", ""),
            developer=game.get("developer", ""),
        )
        if game_id is None:
            raise RuntimeError(f"add_game refused {game['key']}")
        ids[game["key"]] = int(game_id)
        # A fixed add time, so every run writes the same files.
        wanted = {"date_added": "2026-01-01T00:00:00+00:00", **game["columns"]}
        with closing(database.get_connection()) as conn:
            existing = set(_columns(conn, "games"))
            fields = {name: value for name, value in wanted.items() if name in existing}
            if fields:
                conn.execute(
                    f"UPDATE games SET {', '.join(f'{n} = ?' for n in fields)} "
                    + "WHERE id = ?",
                    [*fields.values(), game_id],
                )
                conn.commit()
        if game.get("links"):
            _add_links(database, int(game_id), game["links"])
    return ids


# A game with links to two sites wLib 1.1.0 does not know as providers
# (Anime-Sharing: an `other` link there; itch.io: a link-only site there).
LINK_SITES_GAME: dict[str, Any] = {
    "key": "link_sites",
    "title": "Compat Anime-Sharing And Itch",
    "exe_path": "/games/link-sites/game.exe",
    "links": [
        {
            "source": "animesharing",
            "url": "https://www.anime-sharing.com/threads/compat-thread.2144998/",
        },
        {"source": "itch", "url": "https://studio.itch.io/compat-game"},
    ],
    "columns": {},
}


# Games with series, launch commands and an EasyRPG choice (library-features).
# Columns a tree does not have are skipped, so v1.1.0 can seed them too.
LIBRARY_FEATURES_GAMES: list[dict[str, Any]] = [
    {
        "key": "series_one",
        "title": "Compat Series Part One",
        "f95_url": "https://f95zone.to/threads/compat-series-one.100101/",
        "exe_path": "/games/series1/game.sh",
        "version": "1.0",
        "columns": {"series": "Compat Saga", "series_order": "1"},
    },
    {
        "key": "series_two",
        "title": "Compat Series Part Two",
        "f95_url": "https://f95zone.to/threads/compat-series-two.100102/",
        "exe_path": "/games/series2/game.sh",
        "version": "0.5",
        "columns": {
            "series": "Compat Saga",
            "series_order": "2",
            "play_status": "Playing",
        },
    },
    {
        "key": "launch_commands",
        "title": "Compat Launch Commands",
        "f95_url": "https://f95zone.to/threads/compat-commands.100103/",
        "exe_path": "/games/commands/game.sh",
        "version": "1.0",
        "columns": {
            "pre_launch_command": "notify-send 'Game starts'",
            "post_exit_command": "notify-send done",
        },
    },
    {
        "key": "rpg_maker_2003",
        "title": "Compat RPG Maker 2003",
        "f95_url": "https://f95zone.to/threads/compat-rm2k3.100104/",
        "exe_path": "/games/rm2k3/RPG_RT.exe",
        "version": "1.0",
        "columns": {"engine": "RPGM", "launch_mode": "auto", "easyrpg_mode": "on"},
    },
    {
        "key": "rpg_maker_mv",
        "title": "Compat RPG Maker MV",
        "f95_url": "https://f95zone.to/threads/compat-mv.100105/",
        "exe_path": "/games/mv/Game.exe",
        "version": "1.0",
        "columns": {
            "engine": "RPGM",
            "runner_scripts": "cheat_menu,save_slots",
            "nwjs_version": "0.90.0",
        },
    },
]
# The columns library-features adds; a tree that has them must keep them.
LIBRARY_FEATURES_COLUMNS = (
    "series",
    "series_order",
    "pre_launch_command",
    "post_exit_command",
    "easyrpg_mode",
    "runner_scripts",
    "nwjs_version",
    "launch_mode",
)
LIBRARY_FEATURES_SETTINGS: dict[str, str] = {
    "library_filter_presets": json.dumps(
        [
            {
                "name": "Compat Saga",
                "filterSeries": ["Compat Saga"],
                "filterExcludedSeries": [],
                "sortBy": "series",
                "sortDir": "asc",
            },
            {
                "name": "Compat Up Next",
                "filterInstallState": "installed",
                "filterStatuses": ["Plan to play"],
                "filterTagMatch": "any",
                "filterSourceMatch": "all",
                "orGroups": [
                    {
                        "filterInstallState": "wishlist",
                        "filterStatuses": ["Not started"],
                        "filterTagMatch": "any",
                    }
                ],
                "sortBy": "title",
                "sortDir": "asc",
            },
        ]
    ),
    "pre_launch_command": "notify-send before",
    "post_exit_command": "notify-send after",
    "rpgmaker_runner_scripts": "none",
}


def seed_library_features() -> dict[str, int]:
    ids = seed(LIBRARY_FEATURES_GAMES)
    database = _database()
    with closing(database.get_connection()) as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            list(LIBRARY_FEATURES_SETTINGS.items()),
        )
        conn.commit()
    return ids


# The source-rich library (verify-multisource-metadata-integration): every
# per-game preference column of the multisource milestone in its stored form,
# protected blanks ('' is never written, '{}' / '[]' is an explicit clear),
# two DLsite editions of one game with the second one chosen, and a local game
# whose only source is turned off (offline). Columns a tree does not have are
# skipped, so the baseline seeds the legacy part of the same library.
RICH_COLUMNS = (
    "source_listings",
    "metadata_field_choices",
    "metadata_personal_fields",
    "tag_policy",
    "tag_edits",
    "gallery_choice",
    "tracking_policy",
    "download_policy",
    "metadata_locked",
    "locked_fields",
)
_RICH_CLEARED = {
    "source_listings": "{}",
    "metadata_field_choices": "{}",
    "metadata_personal_fields": "[]",
    "tag_policy": "{}",
    "tag_edits": '{"removed":[],"added":[]}',
    "gallery_choice": "{}",
    "tracking_policy": "{}",
    "download_policy": "{}",
}
SOURCE_RICH_GAMES: list[dict[str, Any]] = [
    {
        "key": "rich_choices",
        "title": "Compat Rich Choices",
        "developer": "Dev Rich",
        "f95_url": "https://f95zone.to/threads/compat-rich.100201/",
        "exe_path": "/games/rich/game.exe",
        "version": "1.0",
        "links": [
            {
                "source": "dlsite",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000201.html",
            },
            {
                # The alternative edition the game follows.
                "source": "dlsite",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000202.html",
            },
            {"source": "vndb", "url": "https://vndb.org/v4201"},
        ],
        "columns": {
            "lc_url": "https://lewdcorner.com/threads/200201/",
            "lc_mode": "on",
            "f95_latest_version": "1.0",
            "f95_latest_at": FIXED_TIME,
            "lc_latest_version": "1.1",
            "lc_latest_at": FIXED_TIME,
            "latest_version": "1.1",
            "latest_site": "lc",
            "source_listings": '{"dlsite":"RJ01000202"}',
            "metadata_field_choices": '{"title":"f95","developer":"dlsite:RJ01000202"}',
            "metadata_personal_fields": '["overview"]',
            "overview": "A personal overview.",
            "tag_policy": '{"mode":"selected","sources":["f95","dlsite"]}',
            "tag_edits": '{"removed":["compat-removed"],"added":["compat-added"]}',
            "gallery_choice": '{"mode":"combine","sources":["f95","dlsite"]}',
            "tracking_policy": '{"version":{"mode":"preferred","sources":["lc","f95"]}}',
            # In user_state, not in RICH_COLUMNS (metadata).
            "completed_at": "2026-01-05T10:00:00+00:00",
            "download_policy": '{"order":["dlsite","f95"],"prefer_purchases":true}',
            "metadata_locked": 0,
            "locked_fields": '["title","tags"]',
        },
    },
    {
        "key": "rich_cleared",
        "title": "Compat Rich Cleared",
        "f95_url": "https://f95zone.to/threads/compat-rich-cleared.100202/",
        "exe_path": "/games/rich-cleared/game.sh",
        "version": "2.0",
        "columns": {
            "latest_version": "2.0",
            "f95_latest_version": "2.0",
            "f95_latest_at": FIXED_TIME,
            "latest_site": "f95",
            **_RICH_CLEARED,
            "metadata_locked": 1,
        },
    },
    {
        "key": "rich_never_written",
        "title": "Compat Rich Never Written",
        "f95_url": "https://f95zone.to/threads/compat-rich-blank.100203/",
        "exe_path": "/games/rich-blank/game.sh",
        "version": "0.3",
        "columns": {name: "" for name in _RICH_CLEARED},
    },
    {
        "key": "rich_offline_local",
        "title": "Compat Rich Offline Local",
        "exe_path": "/games/rich-local/game.exe",
        "version": "1.0",
        "links": [{"source": "vndb", "url": "https://vndb.org/v4202"}],
        "columns": {
            # The only source is turned off in Settings (`sources_off`).
            "tracking_policy": '{"status":{"mode":"preferred","sources":["vndb"]}}',
            "gallery_choice": '{"mode":"provider","sources":["stored"]}',
        },
    },
]
SOURCE_RICH_SETTINGS: dict[str, str] = {
    "metadata_field_order": '{"title":["dlsite","f95"]}',
    "game_tracking_policy": '{"status":{"mode":"multiple","sources":["f95","vndb"]}}',
    "download_policy": '{"order":["f95","dlsite"]}',
    "sources_off": json.dumps(SOURCES_OFF),
    # v2.0.0 and older ignore the Hidden list of Discover.
    "discover_hidden": json.dumps(
        {
            "games": [
                {"title": "Compat Hidden", "ids": ["f95:100299", "dlsite:RJ01000299"]}
            ],
            "developers": ["Compat Hidden Studio"],
            "tags": ["compat hidden tag"],
        }
    ),
    # v2.0.0 and older ignore the saved searches of Discover.
    "discover_saved_searches": json.dumps(
        {
            "searches": [
                {
                    "name": "Compat Saved Search",
                    "search": "academy",
                    "filters": {
                        "includeSites": ["vndb"],
                        "includeDevelopers": ["Compat Studio"],
                        "includeLanguages": ["English"],
                        "unknownLanguage": True,
                        "sort": "rating",
                    },
                }
            ],
            "default": "Compat Saved Search",
        }
    ),
    # v2.0.0 and older ignore the taste choices of Discover.
    "discover_taste": json.dumps(
        {"boost": ["compat boosted tag"], "ignore": ["compat ignored tag"]}
    ),
    # v2.0.0 and older ignore the seen date of Discover's new games.
    "discover_seen_until": "2026-12-20T06:00:22Z",
}
# The play history of removed games; v2.0.0 and older ignore all of it.
SOURCE_RICH_SETTINGS["stats_enabled"] = "false"
KEPT_UID = "c0" * 16
KEPT_TITLE = "Compat Removed Game"
FORGOTTEN_UID = "f0" * 16
KEPT_GAME: dict[str, object] = {
    "uid": KEPT_UID,
    "title": KEPT_TITLE,
    "developer": "Dev Removed",
    "engine": "Ren'Py",
    "tags": "3dcg, compat",
    "f95_url": "https://f95zone.to/threads/100290/",
    "lc_url": "https://lewdcorner.com/threads/200290/",
    "links": '[{"source": "vndb", "id": "v4290", "url": "https://vndb.org/v4290"}]',
    "playtime_seconds": 5000,
    "last_played": LATER_TIME,
    "last_played_version": "0.9",
    "play_status": "Completed",
    "completed_at": LATER_TIME,
    "date_added": FIXED_TIME,
    "removed_at": LATER_TIME,
}
KEPT_SESSIONS = (
    ("0.8", "2026-01-03T10:00:00.000001+00:00", "2026-01-03T11:00:00+00:00", 3600),
    ("0.9", "2026-01-04T10:00:00.000002+00:00", None, 400),
)


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }


def _seed_play_history(conn: sqlite3.Connection) -> None:
    if "removed_games" not in _table_names(conn):
        return
    conn.execute(
        f"INSERT INTO removed_games ({', '.join(KEPT_GAME)}) "
        + f"VALUES ({', '.join('?' for _ in KEPT_GAME)})",
        list(KEPT_GAME.values()),
    )
    conn.executemany(
        "INSERT INTO removed_play_sessions "
        + "(uid, version, started_at, ended_at, duration_seconds) VALUES (?, ?, ?, ?, ?)",
        [(KEPT_UID, *session) for session in KEPT_SESSIONS],
    )
    conn.execute(
        "INSERT INTO forgotten_games (uid, at) VALUES (?, ?)",
        (FORGOTTEN_UID, FIXED_TIME),
    )


def play_history_state(conn: sqlite3.Connection) -> dict[str, object] | None:
    """Every kept history with its sessions, and the forgotten identities;
    None on a wLib without them."""
    if "removed_games" not in _table_names(conn):
        return None
    conn.row_factory = sqlite3.Row
    removed: list[dict[str, object]] = []
    for row in conn.execute("SELECT * FROM removed_games ORDER BY uid").fetchall():
        game: dict[str, object] = {str(key): row[key] for key in row.keys()}
        game["sessions"] = [
            list(session)
            for session in conn.execute(
                "SELECT version, started_at, ended_at, duration_seconds "
                + "FROM removed_play_sessions WHERE uid = ? ORDER BY started_at",
                (row["uid"],),
            ).fetchall()
        ]
        removed.append(game)
    return {
        "removed": removed,
        "forgotten": [
            str(row[0])
            for row in conn.execute("SELECT uid FROM forgotten_games ORDER BY uid")
        ],
    }


def play(f95_thread: str, seconds: int) -> dict[str, object]:
    """Play one game for a while, as a launch from wLib records it."""
    database = _init()
    game = _game_by_thread(database, f95_thread)
    session = database.start_play_session(game, "1.0")
    database.record_play_tick(game, session, seconds, True)
    return {"sessions": len(database.get_play_sessions(game))}


def remove(f95_thread: str) -> None:
    database = _init()
    database.delete_game(_game_by_thread(database, f95_thread))


def share_own_cover(f95_thread: str, content: str) -> dict[str, object]:
    """Turn "Sync your own covers" on and pick an image for one game. The folder
    must be connected already. Returns what the library knows about the cover."""
    database = _init()
    from core import game_covers

    database.update_setting("sync_own_covers", "true")
    game = _game_by_thread(database, f95_thread)
    if content:
        _ = game_covers.set_cover(game, b"\x89PNG\r\n\x1a\n" + content.encode("utf-8"))
    with closing(database.get_connection()) as conn:
        own, name = conn.execute(
            "SELECT own_cover, cover_local FROM games WHERE id = ?", (game,)
        ).fetchone()
    found = game_covers.cover_file(name)
    shown = found[0].read_bytes().decode("latin-1") if found else ""
    return {"own_cover": json.loads(own or "null"), "shown": shown}


def _game_by_thread(database: Any, f95_thread: str) -> int:
    with closing(database.get_connection()) as conn:
        rows = conn.execute("SELECT id, f95_url FROM games").fetchall()
    for game_id, url in rows:
        if str(url or "").rstrip("/").replace(".", "/").endswith(f"/{f95_thread}"):
            return int(game_id)
    raise RuntimeError(f"no game with F95 thread {f95_thread}")


# Device-local account data. The marker must never reach a backup or sync
# file, and must stay on this device after any round trip.
ACCOUNT_MARKER = "compat-account-secret-7f3a"
ACCOUNT_SETTINGS: dict[str, str] = {
    "dlsite_session": json.dumps(
        {"cookies": [{"name": "compat", "value": ACCOUNT_MARKER}], "ua": "compat"}
    ),
    "dlsite_session_state": "connected",
    "pixeldrain_api_key": ACCOUNT_MARKER,
}
ACCOUNT_PURCHASE_WORKNO = "RJ01000202"


def seed_source_rich() -> dict[str, int]:
    """Seed the source-rich library, its settings and device-local account data."""
    ids = seed(SOURCE_RICH_GAMES)
    database = _database()
    with closing(database.get_connection()) as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            [*SOURCE_RICH_SETTINGS.items(), *ACCOUNT_SETTINGS.items()],
        )
        _seed_play_history(conn)
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "dlsite_purchases" in tables:
            cols = set(_columns(conn, "dlsite_purchases"))
            values = {
                "workno": ACCOUNT_PURCHASE_WORKNO,
                "maker_name": ACCOUNT_MARKER,
                "name_en": "Compat Purchase",
            }
            names = [name for name in values if name in cols]
            conn.execute(
                f"INSERT OR REPLACE INTO dlsite_purchases ({', '.join(names)}) "
                + f"VALUES ({', '.join('?' for _ in names)})",
                [values[name] for name in names],
            )
        conn.commit()
    return ids


def account_state() -> dict[str, object]:
    """Where the device-local account marker is on this device."""
    data = dump()
    settings = data["settings"]
    assert isinstance(settings, dict)
    keys = sorted(
        str(key) for key, value in settings.items() if ACCOUNT_MARKER in str(value)
    )
    purchases = 0
    database = _database()
    with closing(database.get_connection()) as conn:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "dlsite_purchases" in tables:
            purchases = int(
                conn.execute("SELECT COUNT(*) FROM dlsite_purchases").fetchone()[0]
            )
    return {"settings": keys, "purchases": purchases}


GAME_VERSIONS_TITLE = "Compat Game Versions"
GAME_VERSIONS_THREAD = "100301"
GAME_VERSIONS_SETTINGS: dict[str, str] = {
    "previous_versions_keep": "2",
    "backup_saves_on_version_switch": "false",
}
GAME_VERSIONS_EVENTS: tuple[tuple[str, str, str], ...] = (
    ("0.8", "installed", "2026-01-01T10:00:00+00:00"),
    ("0.9", "installed", "2026-01-02T10:00:00+00:00"),
    ("0.8", "kept", "2026-01-02T10:00:01+00:00"),
    ("0.9-jp", "added", "2026-01-03T10:00:00+00:00"),
    ("0.8", "made_default", "2026-01-04T10:00:00+00:00"),
    ("0.9", "made_default", "2026-01-05T10:00:00+00:00"),
    ("0.7", "removed", "2026-01-06T10:00:00+00:00"),
)


def _write_stub_executable(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if sys.platform == "win32":
        with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
            _ = handle.write("@echo off\r\nexit /b 0\r\n")
        return
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        _ = handle.write("#!/bin/sh\nexit 0\n")
    os.chmod(path, 0o755)


def seed_game_versions(
    root_dir: str = "", *, create_files: bool = True
) -> dict[str, int]:
    """Seed one game with default 0.9, kept v0.8 folder, installed JP 0.9,
    plain target, version events and both version settings."""
    database = _init()
    if not root_dir:
        root_dir = os.path.join(
            os.path.dirname(os.path.abspath(database.DB_PATH)),
            "compat-version-folders",
        )
    exe_name = "game.bat" if sys.platform == "win32" else "game.sh"
    cfg_name = "config.bat" if sys.platform == "win32" else "config.sh"
    if not create_files:
        # Deterministic POSIX layout for committed static fixtures.
        exe_name = "game.sh"
        cfg_name = "config.sh"

    def join_path(*parts: str) -> str:
        if not create_files:
            return "/".join(part.strip("/") for part in parts if part)
        return os.path.join(*parts)

    default_root = (
        f"/{join_path(root_dir, 'default-0.9')}"
        if not create_files
        else join_path(root_dir, "default-0.9")
    )
    kept_root = (
        f"/{join_path(root_dir, 'kept-0.8')}"
        if not create_files
        else join_path(root_dir, "kept-0.8")
    )
    installed_root = (
        f"/{join_path(root_dir, 'installed-0.9-jp')}"
        if not create_files
        else join_path(root_dir, "installed-0.9-jp")
    )
    default_exe = (
        f"{default_root}/{exe_name}"
        if not create_files
        else os.path.join(default_root, exe_name)
    )
    kept_exe = (
        f"{kept_root}/{exe_name}"
        if not create_files
        else os.path.join(kept_root, exe_name)
    )
    installed_exe = (
        f"{installed_root}/{exe_name}"
        if not create_files
        else os.path.join(installed_root, exe_name)
    )
    config_exe = (
        f"{default_root}/{cfg_name}"
        if not create_files
        else os.path.join(default_root, cfg_name)
    )

    if create_files:
        for exe in (default_exe, kept_exe, installed_exe, config_exe):
            _write_stub_executable(exe)
        with open(
            os.path.join(kept_root, "kept-marker.txt"), "w", encoding="utf-8"
        ) as handle:
            _ = handle.write("kept v0.8\n")

    ids = seed(
        [
            {
                "key": "game_versions",
                "title": GAME_VERSIONS_TITLE,
                "developer": "Dev Versions",
                "f95_url": f"https://f95zone.to/threads/compat-versions.{GAME_VERSIONS_THREAD}/",
                "exe_path": default_exe,
                "version": "0.9",
                "columns": {
                    "default_target_label": "v0.9",
                    "latest_version": "1.0",
                    "f95_latest_version": "1.0",
                    "f95_latest_at": FIXED_TIME,
                    "latest_site": "f95",
                    "engine": "Ren'Py",
                },
            }
        ]
    )
    game_id = ids["game_versions"]
    targets = [
        ("v0.8", kept_exe, 0, "0.8", kept_root, "kept"),
        ("JP 0.9", installed_exe, 1, "0.9-jp", installed_root, "installed"),
        ("Config", config_exe, 2, "", "", ""),
    ]
    with closing(database.get_connection()) as conn:
        target_cols = set(_columns(conn, "game_launch_targets"))
        for label, exe_path, sort_order, ver, inst_root, kind in targets:
            values: dict[str, object] = {
                "game_id": game_id,
                "label": label,
                "exe_path": exe_path,
                "sort_order": sort_order,
                "version": ver,
                "install_root": inst_root,
                "version_kind": kind,
                "created_at": FIXED_TIME,
                "updated_at": FIXED_TIME,
            }
            names = [name for name in values if name in target_cols]
            conn.execute(
                f"INSERT INTO game_launch_targets ({', '.join(names)}) "
                + f"VALUES ({', '.join('?' for _ in names)})",
                [values[name] for name in names],
            )
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "game_version_events" in tables:
            conn.executemany(
                "INSERT INTO game_version_events (game_id, version, kind, at) "
                + "VALUES (?, ?, ?, ?)",
                [(game_id, ver, kind, at) for ver, kind, at in GAME_VERSIONS_EVENTS],
            )
        conn.executemany(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            list(GAME_VERSIONS_SETTINGS.items()),
        )
        conn.commit()
    return ids


def versions_state() -> dict[str, object]:
    """Read game version state (games, launch targets, events, settings)."""
    database = _init()
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        games = [
            {
                "id": int(row["id"]),
                "title": str(row["title"] or ""),
                "version": str(row["version"] or ""),
                "exe_path": str(row["exe_path"] or ""),
                "default_target_label": (
                    str(row["default_target_label"] or "")
                    if "default_target_label" in row.keys()
                    else ""
                ),
            }
            for row in conn.execute("SELECT * FROM games ORDER BY title, id")
        ]
        targets: list[dict[str, object]] = []
        if "game_launch_targets" in tables:
            for row in conn.execute(
                "SELECT * FROM game_launch_targets ORDER BY game_id, sort_order, id"
            ):
                targets.append({str(key): row[key] for key in row.keys()})
        events: list[dict[str, object]] = []
        if "game_version_events" in tables:
            for row in conn.execute(
                "SELECT game_id, version, kind, at FROM game_version_events "
                + "ORDER BY at, id"
            ):
                events.append({str(key): row[key] for key in row.keys()})
        settings = {
            key: None
            for key in ("previous_versions_keep", "backup_saves_on_version_switch")
        }
        for row in conn.execute(
            "SELECT key, value FROM settings "
            + "WHERE key IN ('previous_versions_keep', 'backup_saves_on_version_switch')"
        ):
            settings[str(row["key"])] = row["value"]
    return {
        "games": games,
        "launch_targets": targets,
        "version_events": events,
        "settings": settings,
    }


def launch_target(title: str, label: str) -> dict[str, object]:
    """Find a launch target by game title and label, launch it, and wait for exit."""
    import time

    database = _init()
    from core.api import Api

    api = Api()
    games = [g for g in database.get_all_games() if str(g.get("title") or "") == title]
    if len(games) != 1:
        raise RuntimeError(f"expected one game {title!r}, found {len(games)}")
    game_id = int(games[0]["id"])
    targets = api.get_launch_targets(game_id)
    matches = [t for t in targets if str(t.get("label") or "") == label]
    if len(matches) != 1:
        raise RuntimeError(f"expected one target {label!r}, found {targets!r}")
    target = matches[0]
    result = api.launch_game(
        game_id,
        exe_path=str(target["exe_path"]),
        launch_mode="native",
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and game_id in api.launcher.get_running_games():
        time.sleep(0.05)
    # Give the monitor thread a brief moment to record the finished session.
    time.sleep(0.15)
    with closing(database.get_connection()) as conn:
        sessions = int(
            conn.execute(
                "SELECT COUNT(*) FROM play_sessions WHERE game_id = ?", (game_id,)
            ).fetchone()[0]
        )
    return {
        "target": dict(target),
        "launch_result": dict(result),
        "sessions": sessions,
    }


def delete_target(title: str, label: str) -> dict[str, object]:
    """Delete one launch target by game title and label through Api."""
    database = _init()
    from core.api import Api

    api = Api()
    games = [g for g in database.get_all_games() if str(g.get("title") or "") == title]
    if len(games) != 1:
        raise RuntimeError(f"expected one game {title!r}, found {len(games)}")
    game_id = int(games[0]["id"])
    targets = api.get_launch_targets(game_id)
    matches = [t for t in targets if str(t.get("label") or "") == label]
    if len(matches) != 1:
        raise RuntimeError(f"expected one target {label!r}, found {targets!r}")
    result = api.delete_launch_target(int(matches[0]["id"]))
    return {"deleted": label, "result": dict(result)}


def seed_lc_writer() -> None:
    database = _init()
    game_id = database.add_game(
        LC_WRITER_TITLE,
        "",
        "https://f95zone.to/threads/compat-new-lc.100009/",
        "1.0",
        lc_url="https://lewdcorner.com/threads/200009/",
    )
    if game_id is None:
        raise RuntimeError("add_game refused the LC writer fixture")
    database.update_setting("lc_enabled", "0")


def lc_use(*, legacy: bool) -> dict[str, bool]:
    from core import lewdcorner

    data = dump()
    enabled = lewdcorner.setting_enabled(data["settings"].get("lc_enabled"))
    games = data["games"]
    if legacy:
        rule = getattr(
            lewdcorner, "lc_active", lewdcorner.__dict__.get("legacy_lc_active")
        )
        return {game["title"]: rule(game, enabled) for game in games}
    from core.sources.identity import uses_source

    return {game["title"]: uses_source(game, "lc") for game in games}


def seed_source_choices() -> None:
    database = _init()
    database.update_setting("sources_off", json.dumps(SOURCES_OFF))
    # This device overrides the shared choice (older wLib ignores the keys).
    database.update_setting("sources_override_enabled", "true")
    database.update_setting("sources_off_override", json.dumps(DEVICE_SOURCES_OFF))


def _game_links(database: Any, game_id: int) -> list[dict[str, str]]:
    get_links = getattr(database, "get_game_links", None)
    if get_links is None:
        return []
    return [
        {"source": str(link["source"]), "id": str(link["id"]), "url": str(link["url"])}
        for link in get_links(game_id)
    ]


def _legacy_sources(game: dict[str, Any], links: list[dict[str, str]]) -> list[str]:
    """The non-LC sources wLib 1.1.0 uses: the F95 thread and every own link."""
    from core import f95zone

    sources: list[str] = []
    thread = f95zone.extract_thread_id(str(game.get("f95_url") or ""))
    if thread:
        sources.append(f"f95:{thread}")
    seen: set[str] = set()
    for link in links:
        site = link["source"]
        if site in ("dlsite", "vndb", "ryuugames") and site not in seen:
            seen.add(site)
            sources.append(f"{site}:{link['id']}")
    return sources


def source_use(*, legacy: bool) -> dict[str, dict[str, object]]:
    """Per game: the non-LC sources it uses and its latest site.

    LC use has its own probe (`lc-use`), which knows the legacy LC rule.
    """
    database = _init()
    result: dict[str, dict[str, object]] = {}
    for game in database.get_all_games():
        links = _game_links(database, int(game["id"]))
        if legacy:
            sources = _legacy_sources(game, links)
        else:
            from core.sources.identity import sources_in_use

            refs = sources_in_use({**game, "links": links})
            sources = [f"{ref.site}:{ref.external_id}" for ref in refs]
            sources = [key for key in sources if not key.startswith("lc:")]
        result[str(game["title"])] = {
            "sources": sorted(sources),
            "latest_site": str(game.get("latest_site") or ""),
        }
    return result


QUEUE_TITLES = {
    "f95": "Compat F95 Only",
    "dlsite": "Compat DLsite And F95",
    "ryuugames": "Compat Ryuugames Only",
}


def seed_queue() -> dict[str, str]:
    """Saved downloads as this tree writes them, without links or cookies."""
    database = _init()
    import time

    ids: dict[str, str] = {}
    # Now: the queue deletes file-host downloads untouched for 30 days.
    now = time.time()
    sources: dict[str, tuple[str, dict[str, object]]] = {
        "f95": (
            "host",
            {
                "site": "f95",
                "label": "Win/Linux",
                "section": "",
                "platform": "windows",
                "kind": "full",
                "host": "pixeldrain",
                "part": "",
                "mirror": "PIXELDRAIN",
                "copy": 0,
            },
        ),
        "dlsite": (
            "host",
            {
                "site": "dlsite",
                "host": "dlsite",
                "label": "Your DLsite purchase",
                "section": "",
                "platform": "windows",
                "kind": "full",
                "part": "",
                "mirror": "DLsite",
                "copy": 0,
                "workno": "RJ01000001",
                "site_id": "maniax",
                "parts": 3,
            },
        ),
        "ryuugames": (
            "browser",
            {
                "site": "ryuugames",
                "label": "Ryuugames post",
                "section": "",
                "platform": "windows",
                "kind": "full",
                "host": "",
                "part": "",
                "mirror": "MegaNZ",
                "copy": 0,
                "opened_at": now,
            },
        ),
    }
    with closing(database.get_connection()) as conn:
        for position, (name, (kind, source)) in enumerate(sources.items()):
            row = conn.execute(
                "SELECT id FROM games WHERE title = ?", (QUEUE_TITLES[name],)
            ).fetchone()
            if row is None:
                raise RuntimeError(f"no game {QUEUE_TITLES[name]!r}")
            job_id = f"compat-{name}"
            conn.execute(
                "INSERT INTO download_jobs (id, kind, game_id, title, version, "
                + "position, state, reason, source, bytes_done, bytes_total, "
                + "created_at, updated_at) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    kind,
                    int(row[0]),
                    QUEUE_TITLES[name],
                    "1.0",
                    position,
                    "paused" if kind == "host" else "attention",
                    "" if kind == "host" else "browser_download",
                    json.dumps(source, sort_keys=True),
                    1024,
                    4096,
                    now,
                    now,
                ),
            )
            ids[name] = job_id
        conn.commit()
    return ids


def _queue_rows(database: Any) -> list[dict[str, object]]:
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        return [
            {str(key): row[key] for key in row.keys()}
            for row in conn.execute("SELECT * FROM download_jobs ORDER BY id")
        ]


def check_frequency(chosen: str) -> dict[str, object]:
    """Choose the automatic check frequency through Api, or only read it."""
    database = _init()
    from core.api import Api

    api = Api()
    if chosen:
        answer = api.set_auto_check_setting(chosen)
        if answer.get("success") is not True:
            raise RuntimeError(f"frequency {chosen!r} was refused: {answer}")
    return {
        "frequency": api.get_auto_check_setting()["frequency"],
        "legacy": database.get_setting("auto_update_check"),
    }


def queue(remove: list[str]) -> dict[str, object]:
    """Start the backend on the saved queue, list it, remove `remove`, list again."""
    database = _init()
    from core.api import Api

    api = Api()
    shown = api.get_download_queue()
    removed = {job_id: api.remove_download(job_id) for job_id in remove}
    after = api.get_download_queue()

    def ids(status: dict[str, object]) -> list[str]:
        jobs = status.get("jobs")
        return sorted(
            str(job.get("job_id"))
            for job in (jobs if isinstance(jobs, list) else [])
            if isinstance(job, dict)
        )

    return {
        "shown": ids(shown),
        "removed": removed,
        "after": ids(after),
        "rows": _queue_rows(database),
    }


def export(backup_path: str, sync_path: str) -> None:
    _init()
    from core import library_backup

    sections = [
        section
        for section in library_backup.SUPPORTED_SECTIONS
        if section != getattr(library_backup, "SECTION_COVERS", "covers")
    ]
    backup = library_backup.build_library_backup({"sections": sections})
    with open(backup_path, "w", encoding="utf-8") as handle:
        json.dump(backup, handle, indent=2, sort_keys=True, ensure_ascii=False)
    sync = library_backup.build_sync_backup(FIXED_TIME, "compat-device")
    with open(sync_path, "w", encoding="utf-8") as handle:
        json.dump(sync, handle, indent=2, sort_keys=True, ensure_ascii=False)


def _combines_play(library_backup: Any) -> bool:
    return hasattr(library_backup, "combine_from_backup")


def import_file(path: str, mode: str) -> dict[str, object]:
    _init()
    from core import library_backup

    with open(path, encoding="utf-8") as handle:
        backup = json.load(handle)
    if mode == "sync":
        # A sync of this wLib combines play sessions; older ones have no mode.
        mode_option = {"play_mode": "combine"} if _combines_play(library_backup) else {}
        return library_backup.apply_library_backup(
            backup,
            {"sections": list(library_backup.SYNC_SECTIONS)},
            sync=True,
            **mode_option,
        )
    sections = [
        section
        for section in library_backup.SUPPORTED_IMPORT_SECTIONS
        if section != getattr(library_backup, "SECTION_COVERS", "covers")
    ]
    return library_backup.apply_library_backup(backup, {"sections": sections})


def dump() -> dict[str, object]:
    database = _init()
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        games = [
            {str(key): row[key] for key in row.keys()}
            for row in conn.execute("SELECT * FROM games ORDER BY title, id")
        ]
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        links: dict[int, list[dict[str, object]]] = {}
        if "game_links" in tables:
            for row in conn.execute(
                "SELECT game_id, source, external_id, url FROM game_links "
                + "ORDER BY game_id, source, external_id"
            ):
                links.setdefault(int(row["game_id"]), []).append(
                    {
                        "source": row["source"],
                        "id": row["external_id"],
                        "url": row["url"],
                    }
                )
        states: dict[int, dict[str, dict[str, object]]] = {}
        if "game_source_state" in tables:
            for row in conn.execute("SELECT * FROM game_source_state"):
                item = {str(key): row[key] for key in row.keys()}
                states.setdefault(int(row["game_id"]), {})[str(row["source"])] = item
        settings = {
            str(row["key"]): row["value"]
            for row in conn.execute("SELECT key, value FROM settings")
        }
        sessions: dict[int, list[int]] = {}
        if "play_sessions" in tables:
            for row in conn.execute(
                "SELECT game_id, duration_seconds FROM play_sessions "
                + "ORDER BY game_id, started_at"
            ):
                sessions.setdefault(int(row[0]), []).append(int(row[1]))
        history = play_history_state(conn)
    for game in games:
        game_id = int(game["id"])
        game["links"] = links.get(game_id, [])
        game["source_state"] = states.get(game_id, {})
        game["sessions"] = sessions.get(game_id, [])
    return {"games": games, "settings": settings, "play_history": history}


def presets_list() -> list[dict[str, object]]:
    database = _init()
    return list(database.get_library_filter_presets())


def schema() -> dict[str, object]:
    database = _init()
    result: dict[str, object] = {}
    with closing(database.get_connection()) as conn:
        objects = conn.execute(
            "SELECT type, name, tbl_name FROM sqlite_master "
            + "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        for kind, name, table in objects:
            entry: dict[str, object] = {"type": kind, "table": table}
            if kind == "table":
                entry["columns"] = {
                    str(row[1]): str(row[2]).upper()
                    for row in conn.execute(f"PRAGMA table_info({name})").fetchall()
                }
            if kind == "index":
                entry["columns"] = [
                    str(row[2])
                    for row in conn.execute(f"PRAGMA index_info({name})").fetchall()
                ]
            result[f"{kind}:{name}"] = entry
    return result


def fields() -> dict[str, list[str]]:
    """The game fields this tree exports, by kind."""
    from core import library_backup

    def names(attr: str) -> list[str]:
        return [str(name) for name in getattr(library_backup, attr, ())]

    return {
        "metadata": names("METADATA_FIELDS"),
        "user_state": names("USER_STATE_FIELDS"),
        "launch_config": names("LAUNCH_CONFIG_FIELDS"),
        "executable_paths": names("EXECUTABLE_PATH_FIELDS"),
    }


def latest_sites(values: list[str]) -> dict[str, str]:
    """How this tree reads each latest site value ('' when it drops it)."""
    from core import lewdcorner

    normalize = getattr(lewdcorner, "normalize_latest_site", None)
    if normalize is not None:
        return {value: str(normalize(value)) for value in values}
    known = {"", "both", "f95", "lc"}
    return {value: value if value in known else "" for value in values}


def edit(
    f95_thread: str, title: str, finished: str, latest: str, play_status: str = ""
) -> None:
    """Edit one game like the user (title, finished, play status) and an
    update check would."""
    database = _init()
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT id FROM games WHERE f95_url LIKE ?", (f"%.{f95_thread}/%",)
        ).fetchone()
        if row is None:
            raise RuntimeError(f"no game with F95 thread {f95_thread}")
        game_id = int(row[0])
    user_fields = {"title": title, "finished_version": finished}
    if play_status:
        user_fields["play_status"] = play_status
    database.update_game(game_id, user_fields)
    store = getattr(database, "store_thread_update", None)
    with closing(database.get_connection()) as conn:
        url = str(
            conn.execute(
                "SELECT f95_url FROM games WHERE id = ?", (game_id,)
            ).fetchone()[0]
        )
    if store is not None:
        store(game_id, "f95", url, (latest, LATER_TIME))
        return
    with closing(database.get_connection()) as conn:
        cols = set(_columns(conn, "games"))
        fields = {"latest_version": latest}
        if "f95_latest_version" in cols:
            fields["f95_latest_version"] = latest
        conn.execute(
            f"UPDATE games SET {', '.join(f'{n} = ?' for n in fields)} WHERE id = ?",
            [*fields.values(), game_id],
        )
        conn.commit()


def folder_sync(folder: str) -> dict[str, object]:
    _init()
    from core import library_sync

    manager = library_sync.SyncManager()
    database = _database()
    if not database.get_setting("sync_location"):
        result = manager.set_folder(folder)
        if not result.get("success", True):
            raise RuntimeError(f"set_folder failed: {result}")
    status = manager.run(wait=True)
    if status.get("state") == "needs_choice" or status.get("needs_choice"):
        status = manager.run("merge-once", wait=True)
    return {str(key): value for key, value in status.items()}


# The five catalog sites every release reads, with their table and key.
CATALOG_SITES = (
    ("f95", "f95_threads", "thread_id"),
    ("lc", "lc_threads", "thread_id"),
    ("dlsite", "dlsite_works", "product_id"),
    ("vndb", "vndb_vns", "vn_id"),
    ("ryuugames", "ryuu_posts", "post_id"),
)


def catalog_view() -> dict[str, object]:
    """What the tree shows from the installed `catalog.db`: every Discover
    card and identity, and `source_catalog_values()` of the five sites."""
    database = _init()
    data_dir = os.path.dirname(database.DB_PATH)
    path = os.path.join(data_dir, "catalog.db")
    target = os.path.join(data_dir, "compat-discover-index.sqlite")
    from core import catalog_discover

    _ = catalog_discover.build_index(path, target)
    view: dict[str, object] = {}
    with closing(sqlite3.connect(path)) as conn:
        view["indexes"] = [
            list(row)
            for row in conn.execute(
                "SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' "
                + "ORDER BY name"
            )
        ]
    with closing(sqlite3.connect(target)) as conn:
        conn.row_factory = sqlite3.Row
        view["cards"] = [
            dict(row) for row in conn.execute("SELECT * FROM games ORDER BY key")
        ]
        view["entry_ids"] = [
            list(row)
            for row in conn.execute(
                "SELECT kind, value, key FROM entry_ids ORDER BY kind, value, key"
            )
        ]
        view["tags"] = [
            list(row) for row in conn.execute("SELECT * FROM tags ORDER BY key")
        ]
    try:
        from core.game_lookup import source_catalog_values
    except ImportError:
        return view
    values: dict[str, object] = {}
    with closing(sqlite3.connect(path)) as conn:
        for site, table, key in CATALOG_SITES:
            ids = [str(row[0]) for row in conn.execute(f"SELECT {key} FROM {table}")]
            values[site] = source_catalog_values(site, ids)
    view["values"] = values
    return view


def catalog_install(*, optional: bool = False) -> dict[str, object]:
    """Install the catalog from `WLIB_CATALOG_MANIFEST_URL` the way the app does.

    `optional` turns optional catalog data on (this tree only) and also
    writes the installed packages and the gallery of the fixture's listings.
    """
    database = _init()
    from core.catalog import CatalogClient

    data_dir = os.path.dirname(database.DB_PATH)
    if not optional:
        client = CatalogClient(data_dir, app_version="compat")
        result = client.check(force=True)
        return {"check": result, "status": client.status()}
    from core import catalog, catalog_packages

    client = CatalogClient(
        data_dir, app_version="compat", optional_enabled=lambda: True
    )
    result = client.check(force=True)
    return {
        "check": result,
        "status": client.status(),
        "packages": catalog.installed_packages(data_dir),
        "gallery": catalog_packages.gallery_references(
            data_dir, "itch", ["studio/compat", "other/game"]
        ),
    }


def catalog_remove_packages() -> dict[str, object]:
    """Remove the optional packages the way Settings does (this tree only)."""
    database = _init()
    from core import catalog, catalog_packages
    from core.catalog import CatalogClient

    data_dir = os.path.dirname(database.DB_PATH)
    CatalogClient(data_dir, app_version="compat").remove_packages()
    return {
        "packages": catalog.installed_packages(data_dir),
        "files": catalog.package_data_files(data_dir),
        "gallery": catalog_packages.gallery_references(
            data_dir, "itch", ["studio/compat"]
        ),
    }


def _write(path: str, data: object) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            data, handle, indent=2, sort_keys=True, ensure_ascii=False, default=str
        )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    seed_cmd = commands.add_parser("seed")
    seed_cmd.add_argument("--out", default="")
    seed_cmd.add_argument("--update-check-games", action="store_true")
    seed_cmd.add_argument("--link-sites-game", action="store_true")
    seed_cmd.add_argument("--library-features", action="store_true")
    seed_cmd.add_argument("--source-rich", action="store_true")
    seed_cmd.add_argument("--game-versions", action="store_true")
    seed_cmd.add_argument("--versions-root", default="")
    seed_cmd.add_argument("--no-files", action="store_true")
    _ = commands.add_parser("seed-lc-writer")
    export_cmd = commands.add_parser("export")
    export_cmd.add_argument("backup")
    export_cmd.add_argument("sync")
    import_cmd = commands.add_parser("import")
    import_cmd.add_argument("file")
    import_cmd.add_argument("--mode", choices=("backup", "sync"), default="backup")
    import_cmd.add_argument("--out", default="")
    dump_cmd = commands.add_parser("dump")
    dump_cmd.add_argument("out")
    schema_cmd = commands.add_parser("schema")
    schema_cmd.add_argument("out")
    edit_cmd = commands.add_parser("edit")
    edit_cmd.add_argument("--thread", required=True)
    edit_cmd.add_argument("--title", required=True)
    edit_cmd.add_argument("--finished", required=True)
    edit_cmd.add_argument("--latest", required=True)
    edit_cmd.add_argument("--play-status", default="")
    play_cmd = commands.add_parser("play")
    play_cmd.add_argument("--thread", required=True)
    play_cmd.add_argument("--seconds", type=int, required=True)
    own_cover_cmd = commands.add_parser("own-cover")
    own_cover_cmd.add_argument("--thread", required=True)
    own_cover_cmd.add_argument("--content", default="")
    own_cover_cmd.add_argument("out")
    remove_cmd = commands.add_parser("remove")
    remove_cmd.add_argument("--thread", required=True)
    check_cmd = commands.add_parser("check")
    check_cmd.add_argument("out")
    fields_cmd = commands.add_parser("fields")
    fields_cmd.add_argument("out")
    sites_cmd = commands.add_parser("latest-sites")
    sites_cmd.add_argument("values", nargs="*")
    sites_cmd.add_argument("--out", required=True)
    lc_use_cmd = commands.add_parser("lc-use")
    lc_use_cmd.add_argument("out")
    lc_use_cmd.add_argument("--legacy", action="store_true")
    sync_cmd = commands.add_parser("sync")
    sync_cmd.add_argument("folder")
    sync_cmd.add_argument("out")
    _ = commands.add_parser("seed-source-choices")
    source_use_cmd = commands.add_parser("source-use")
    source_use_cmd.add_argument("out")
    source_use_cmd.add_argument("--legacy", action="store_true")
    seed_queue_cmd = commands.add_parser("seed-queue")
    seed_queue_cmd.add_argument("out")
    catalog_cmd = commands.add_parser("catalog-view")
    catalog_cmd.add_argument("out")
    install_cmd = commands.add_parser("catalog-install")
    install_cmd.add_argument("out")
    install_cmd.add_argument("--optional", action="store_true")
    remove_packages_cmd = commands.add_parser("catalog-remove-packages")
    remove_packages_cmd.add_argument("out")
    queue_cmd = commands.add_parser("queue")
    queue_cmd.add_argument("--remove", action="append", default=[])
    queue_cmd.add_argument("out")
    presets_cmd = commands.add_parser("presets")
    presets_cmd.add_argument("out")
    account_cmd = commands.add_parser("account")
    account_cmd.add_argument("out")
    frequency_cmd = commands.add_parser("frequency")
    frequency_cmd.add_argument("--set", default="")
    frequency_cmd.add_argument("out")
    where_cmd = commands.add_parser("where")
    where_cmd.add_argument("out")
    ver_state_cmd = commands.add_parser("versions-state")
    ver_state_cmd.add_argument("out")
    launch_target_cmd = commands.add_parser("launch-target")
    launch_target_cmd.add_argument("--title", required=True)
    launch_target_cmd.add_argument("--label", required=True)
    launch_target_cmd.add_argument("out")
    delete_target_cmd = commands.add_parser("delete-target")
    delete_target_cmd.add_argument("--title", required=True)
    delete_target_cmd.add_argument("--label", required=True)
    delete_target_cmd.add_argument("out")
    args = parser.parse_args(argv)

    if args.command == "seed":
        games = [*SEED_GAMES, *UPDATE_CHECK_GAMES] if args.update_check_games else None
        if args.link_sites_game:
            games = [LINK_SITES_GAME]
        if args.source_rich:
            ids = seed_source_rich()
        elif args.game_versions:
            ids = seed_game_versions(
                root_dir=args.versions_root, create_files=not args.no_files
            )
        elif args.library_features:
            ids = seed_library_features()
        else:
            ids = seed(games)
        if args.out:
            _write(args.out, ids)
    elif args.command == "seed-lc-writer":
        seed_lc_writer()
    elif args.command == "export":
        export(args.backup, args.sync)
    elif args.command == "import":
        result = import_file(args.file, args.mode)
        if args.out:
            _write(args.out, result)
    elif args.command == "own-cover":
        _write(args.out, share_own_cover(args.thread, args.content))
    elif args.command == "dump":
        _write(args.out, dump())
    elif args.command == "schema":
        _write(args.out, schema())
    elif args.command == "edit":
        edit(args.thread, args.title, args.finished, args.latest, args.play_status)
    elif args.command == "play":
        _ = play(args.thread, args.seconds)
    elif args.command == "remove":
        remove(args.thread)
    elif args.command == "check":
        _ = _init()
        _write(args.out, mocked_update_check())
    elif args.command == "fields":
        _write(args.out, fields())
    elif args.command == "latest-sites":
        _write(args.out, latest_sites(list(args.values)))
    elif args.command == "lc-use":
        _write(args.out, lc_use(legacy=args.legacy))
    elif args.command == "sync":
        _write(args.out, folder_sync(args.folder))
    elif args.command == "seed-source-choices":
        seed_source_choices()
    elif args.command == "source-use":
        _write(args.out, source_use(legacy=args.legacy))
    elif args.command == "seed-queue":
        _write(args.out, seed_queue())
    elif args.command == "catalog-view":
        _write(args.out, catalog_view())
    elif args.command == "catalog-install":
        _write(args.out, catalog_install(optional=args.optional))
    elif args.command == "catalog-remove-packages":
        _write(args.out, catalog_remove_packages())
    elif args.command == "presets":
        _write(args.out, presets_list())
    elif args.command == "account":
        _write(args.out, account_state())
    elif args.command == "frequency":
        _write(args.out, check_frequency(args.set))
        sys.stdout.flush()
        os._exit(0)
    elif args.command == "where":
        database = _database()
        _write(
            args.out,
            {
                "data_dir": os.path.dirname(os.path.abspath(database.DB_PATH)),
                "home": os.path.expanduser("~"),
            },
        )
    elif args.command == "versions-state":
        _write(args.out, versions_state())
    elif args.command == "launch-target":
        _write(args.out, launch_target(args.title, args.label))
        sys.stdout.flush()
        os._exit(0)
    elif args.command == "delete-target":
        _write(args.out, delete_target(args.title, args.label))
        sys.stdout.flush()
        os._exit(0)
    elif args.command == "queue":
        _write(args.out, queue(list(args.remove)))
        # Api() leaves worker threads; end without waiting for them.
        sys.stdout.flush()
        os._exit(0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
