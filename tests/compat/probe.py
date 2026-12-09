# SPDX-License-Identifier: GPL-3.0-or-later
"""Version-tolerant helper that drives one wLib tree's backend.

The compatibility suite runs this file with the Python of any wLib release
from v0.4.0 on (and of this tree), with the working folder set to that
release's checkout. It touches only the backend: no Qt window, no network.
The caller sets ``HOME``, ``USERPROFILE`` and ``WLIB_DATA_DIR`` to a temporary
folder, so a run never reads or writes a real library.

Commands (each writes JSON to the path it gets):

- ``seed`` adds the fixed compatibility library.
- ``export BACKUP SYNC`` writes a full backup and a sync file.
- ``import FILE --mode backup|sync`` applies a backup or sync file.
- ``dump OUT`` writes every game row (with links) and the settings.
- ``schema OUT`` writes the table, column and index list.
- ``edit`` changes one game the way an update check and the user would.
- ``check OUT`` runs a mocked full update check (this tree only).
- ``fields OUT`` writes the exported game field names.
- ``latest-sites VALUE... --out OUT`` writes how the tree reads each value.
- ``sync FOLDER OUT`` runs one folder sync and writes its status.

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

    database.update_setting("lc_enabled", "true")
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


def seed() -> dict[str, int]:
    database = _init()
    with closing(database.get_connection()) as conn:
        # Memberships only show for collections in the registry.
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("collections", '["Compat Favorites"]'),
        )
        conn.commit()
    ids: dict[str, int] = {}
    for game in SEED_GAMES:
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


def import_file(path: str, mode: str) -> dict[str, object]:
    _init()
    from core import library_backup

    with open(path, encoding="utf-8") as handle:
        backup = json.load(handle)
    if mode == "sync":
        return library_backup.apply_library_backup(
            backup, {"sections": list(library_backup.SYNC_SECTIONS)}, sync=True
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
    for game in games:
        game_id = int(game["id"])
        game["links"] = links.get(game_id, [])
        game["source_state"] = states.get(game_id, {})
    return {"games": games, "settings": settings}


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


def edit(f95_thread: str, title: str, finished: str, latest: str) -> None:
    """Edit one game like the user (title, finished) and an update check would."""
    database = _init()
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT id FROM games WHERE f95_url LIKE ?", (f"%.{f95_thread}/%",)
        ).fetchone()
        if row is None:
            raise RuntimeError(f"no game with F95 thread {f95_thread}")
        game_id = int(row[0])
    database.update_game(game_id, {"title": title, "finished_version": finished})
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
    check_cmd = commands.add_parser("check")
    check_cmd.add_argument("out")
    fields_cmd = commands.add_parser("fields")
    fields_cmd.add_argument("out")
    sites_cmd = commands.add_parser("latest-sites")
    sites_cmd.add_argument("values", nargs="*")
    sites_cmd.add_argument("--out", required=True)
    sync_cmd = commands.add_parser("sync")
    sync_cmd.add_argument("folder")
    sync_cmd.add_argument("out")
    args = parser.parse_args(argv)

    if args.command == "seed":
        ids = seed()
        if args.out:
            _write(args.out, ids)
    elif args.command == "export":
        export(args.backup, args.sync)
    elif args.command == "import":
        result = import_file(args.file, args.mode)
        if args.out:
            _write(args.out, result)
    elif args.command == "dump":
        _write(args.out, dump())
    elif args.command == "schema":
        _write(args.out, schema())
    elif args.command == "edit":
        edit(args.thread, args.title, args.finished, args.latest)
    elif args.command == "check":
        _ = _init()
        _write(args.out, mocked_update_check())
    elif args.command == "fields":
        _write(args.out, fields())
    elif args.command == "latest-sites":
        _write(args.out, latest_sites(list(args.values)))
    elif args.command == "sync":
        _write(args.out, folder_sync(args.folder))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
