# SPDX-License-Identifier: GPL-3.0-or-later
"""What the browser extension marks on F95Zone and LewdCorner pages.

For the threads that a page links to: the library game with its play status,
and the reasons of Discover's Hidden list. For the page's tags: the user's
colors and the hidden tags. `POST /api/page-marks` (core/extension_server.py)
sends the answer to a paired extension.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

from core import catalog_discover, database, discover_hidden, game_lookup
from core.catalog_discover import LibraryIdentity, ThreadMark
from core.discover_hidden import HiddenList
from core.ownership import is_game_wishlisted
from core.tag_keys import tag_key

# The extension sends the links of a page in batches of this size.
THREADS_MAX = 250
SITES = ("f95", "lc")
_THREAD_RE = re.compile(r"[1-9][0-9]{0,17}")

Thread = tuple[str, str]


def parse_threads(body: object) -> list[Thread]:
    """The threads of a request body `{"threads": {"f95": ["48214"], "lc": []}}`.

    Raises ValueError for a wrong type and for more than THREADS_MAX numbers.
    Another site's list is left out, so a newer extension still gets an answer.
    """
    threads = cast(dict[str, object], body).get("threads") if _is_map(body) else None
    if not _is_map(threads):
        raise ValueError("Threads must be an object of number lists")
    found: list[Thread] = []
    for site in SITES:
        numbers = cast(dict[str, object], threads).get(site, [])
        if not isinstance(numbers, list):
            raise ValueError("Threads must be an object of number lists")
        for number in cast(list[object], numbers):
            if not isinstance(number, str) or not _THREAD_RE.fullmatch(number):
                raise ValueError("A thread number must be a text of digits")
            found.append((site, number))
    if len(found) > THREADS_MAX:
        raise ValueError(f"At most {THREADS_MAX} threads are allowed")
    return list(dict.fromkeys(found))


def _is_map(value: object) -> bool:
    return isinstance(value, dict)


def page_marks(threads: Iterable[Thread], index: Path | None) -> dict[str, object]:
    """`{marks, tags}` of one page.

    `index` is the Discover index, or None when the catalog is off or not
    ready. Without a readable index, only the threads stored in the library
    count, and the hidden tags have names but no F95Zone numbers.
    """
    wanted = list(threads)
    hidden = discover_hidden.stored(
        database.get_setting(database.DISCOVER_HIDDEN_SETTING)
    )
    with closing(database.get_connection()) as conn:
        identities = catalog_discover.library_identities(conn) if wanted else []
        by_catalog = _catalog_marks(index, wanted, identities, hidden)
        stored = _stored_threads(identities)
        games = {
            thread: game_id
            for thread in wanted
            if (game_id := _game_of(thread, stored, by_catalog)) is not None
        }
        library = _library_entries(conn, set(games.values()))
    marks: dict[str, dict[str, object]] = {}
    for thread in wanted:
        mark: dict[str, object] = {}
        if entry := library.get(games.get(thread, 0)):
            mark["library"] = entry
        if (found := (by_catalog or {}).get(thread)) and found.hidden:
            mark["hidden"] = found.hidden
        if mark:
            marks[":".join(thread)] = mark
    return {
        "marks": marks,
        "tags": {
            "colors": database.get_tag_colors(),
            "hidden": hidden["tags"],
            "hidden_f95_ids": {}
            if index is None or by_catalog is None
            else _f95_tag_ids(hidden),
        },
    }


def _catalog_marks(
    index: Path | None,
    threads: list[Thread],
    identities: list[LibraryIdentity],
    hidden: HiddenList,
) -> dict[Thread, ThreadMark] | None:
    """The marks by catalog, or None without a readable index."""
    if index is None:
        return None
    try:
        return catalog_discover.thread_marks(index, threads, identities, hidden)
    except (sqlite3.Error, OSError) as exc:
        print(f"[wLib] Could not read the Discover index for page marks: {exc}")
        return None


def _stored_threads(identities: list[LibraryIdentity]) -> dict[Thread, int]:
    """Thread -> library game; of two games the higher state rank wins, then the
    older one, as in Discover."""
    found: dict[Thread, int] = {}
    for kind, value, game_id, _rank in sorted(
        (item for item in identities if item[0] in SITES),
        key=lambda item: (-item[3], item[2]),
    ):
        _ = found.setdefault((kind, value), game_id)
    return found


def _game_of(
    thread: Thread,
    stored: Mapping[Thread, int],
    by_catalog: Mapping[Thread, ThreadMark] | None,
) -> int | None:
    if (game_id := stored.get(thread)) is not None:
        return game_id
    mark = (by_catalog or {}).get(thread)
    return mark.game_id if mark else None


def _library_entries(
    conn: sqlite3.Connection, game_ids: set[int]
) -> dict[int, dict[str, object]]:
    """What the icon of each library game needs, by game id."""
    ids = sorted(game_ids)
    entries: dict[int, dict[str, object]] = {}
    for game_id, exe_path, ownership, play_status in cast(
        list[tuple[int, object, object, object]],
        conn.execute(
            "SELECT id, exe_path, ownership, play_status FROM games "
            + f"WHERE id IN ({', '.join('?' * len(ids))})",
            ids,
        ).fetchall(),
    ):
        status = database.normalize_play_status(play_status)
        entries[game_id] = {
            "game_id": game_id,
            "wishlisted": is_game_wishlisted(
                {"exe_path": exe_path, "ownership": ownership}
            ),
            "status": status,
            "label": database.play_status_label(status),
        }
    return entries


def _f95_tag_ids(hidden: HiddenList) -> dict[str, str]:
    """F95Zone's number -> name of the hidden tags: its tiles name no tag before
    a hover."""
    if not hidden["tags"]:
        return {}
    numbers = game_lookup.catalog_tag_names().f95_ids
    return {
        str(number): tag
        for tag in hidden["tags"]
        for number in numbers.get(tag_key(tag), ())
    }
