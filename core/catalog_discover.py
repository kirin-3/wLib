# SPDX-License-Identifier: GPL-3.0-or-later
"""The device-local Discover index, built from the installed catalog.

`discover-index.db` in the data folder holds one row per catalog game group
(`game_groups`; one entry per group when the catalog has no groups), with the
card fields already resolved, so Discover can search, filter, sort and page
without reading the catalog's per-site tables. The file is rebuilt after each
catalog install and is never exported, synced or backed up.
"""

import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from urllib.parse import urlsplit, urlunsplit

from core import (
    discover_hidden,
    discover_languages,
    discover_seen,
    discover_taste,
    f95zone,
    lewdcorner,
    recommendations,
)
from core.catalog import remove_retrying, replace_retrying
from core.catalog_format import (
    LISTING_RELATION_COLUMNS,
    LISTING_RELATIONS,
    LISTING_RELATIONS_TABLE,
)
from core.metadata_preferences import (
    normalize_field_orders,
    orders_key,
    read_field_orders,
)
from core.store_links import MATCHABLE_SOURCES
from core.discover_hidden import HiddenList
from core.discover_taste import TasteChoices
from core.recommendations import CatalogRow, KnownGame, LibraryGame, Taste
from core.tag_keys import developer_key, normalize_text, tag_key

INDEX_FILE = "discover-index.db"
# Raise when the index layout changes, so the next start builds it again.
INDEX_FORMAT = 11
META_FORMAT = "format"
META_CATALOG_SHA256 = "catalog_sha256"
META_BUILT_AT = "built_at"
# The effective sites turned off on this device when the index was built,
# sorted and comma-separated. An index is current only for the same set.
META_SITES_OFF = "sites_off"
# The global field orders of the card fields when the index was built
# (`metadata_preferences.orders_key`). Missing in older indexes: no orders.
META_FIELD_ORDERS = "field_orders"
# The newest `first_seen` of all listings read, also those of turned-off sites:
# the seen date with which no game of this index is new. "" when the catalog
# has no dates.
META_ADDED_UNTIL = "added_until"

SITE_ORDER: tuple[str, ...] = (
    "f95",
    "lc",
    "dlsite",
    "vndb",
    "ryuugames",
    "steam",
    "itch",
    "animesharing",
)
SITE_BITS: dict[str, int] = {site: 1 << index for index, site in enumerate(SITE_ORDER)}
# Weighted F95 rating (f95-game-rating): (v * R + m * C) / (v + m).
F95_RATING_PRIOR_MEAN = 3.2
F95_RATING_PRIOR_REVIEWS = 25
STATUSES = ("ongoing", "completed", "onhold", "abandoned")

Node = tuple[str, str]

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE games (
    key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    sort_title TEXT NOT NULL,
    developer TEXT NOT NULL,
    version TEXT NOT NULL,
    version_site TEXT NOT NULL,
    cover_url TEXT NOT NULL,
    sites INTEGER NOT NULL,
    f95_id INTEGER,
    lc_id INTEGER,
    lc_tier TEXT NOT NULL,
    dlsite_id TEXT NOT NULL,
    vndb_id TEXT NOT NULL,
    ryuu_id INTEGER,
    steam_id INTEGER,
    itch_id TEXT NOT NULL,
    animesharing_id INTEGER,
    tags TEXT NOT NULL,
    status TEXT NOT NULL,
    engine TEXT NOT NULL,
    rating REAL,
    rating_count INTEGER,
    wrating REAL,
    -- The weighted rating, else the plain F95 rating while the review count
    -- is unknown. The rating sort and filter use it.
    score REAL,
    released_at TEXT NOT NULL,
    updated_ts INTEGER NOT NULL,
    search_text TEXT NOT NULL,
    match_titles TEXT NOT NULL,
    -- When the catalog first saw the oldest enabled listing, or "".
    added_at TEXT NOT NULL,
    -- `|English|Japanese|`, names of `discover_languages`; "" when unknown.
    languages TEXT NOT NULL
);
CREATE INDEX games_title ON games (sort_title, key);
CREATE INDEX games_updated ON games (updated_ts DESC, sort_title, key);
CREATE INDEX games_score ON games (score DESC, sort_title, key);
CREATE INDEX games_released ON games (released_at DESC, sort_title, key);
CREATE INDEX games_added ON games (added_at DESC, sort_title, key);
CREATE TABLE tags (key TEXT PRIMARY KEY, name TEXT NOT NULL, count INTEGER NOT NULL);
CREATE TABLE languages (name TEXT PRIMARY KEY, count INTEGER NOT NULL);
-- Every identity of every entry of a group (its own entry IDs and the store
-- IDs its first posts state), for the library markers.
CREATE TABLE entry_ids (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    key TEXT NOT NULL,
    PRIMARY KEY (kind, value, key)
) WITHOUT ROWID;
-- Identities from sites turned off on this device, of groups that still have
-- a card. Only the library markers and match rejections read them (a library
-- game stays marked; a rejection keeps every ID of the group); they are never
-- shown, searched, linked or added.
CREATE TABLE hidden_ids (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    key TEXT NOT NULL,
    PRIMARY KEY (kind, value, key)
) WITHOUT ROWID;
-- Exact listings of a group's work outside the group (`listing_relations`):
-- matching reads them as the same work (`alternative`) or for review only
-- (`ambiguous`). Never shown, searched, linked, added or rejected with the
-- group.
CREATE TABLE alt_ids (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    key TEXT NOT NULL,
    relation TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (kind, value, key)
) WITHOUT ROWID;
-- Every developer name of every enabled listing of a group, and the name its
-- card shows, by `tag_keys.developer_key`. The Hidden list and the developer
-- filter match them.
CREATE TABLE developers (
    dev TEXT NOT NULL,
    key TEXT NOT NULL,
    PRIMARY KEY (dev, key)
) WITHOUT ROWID;
-- The most frequent spelling of each developer and its number of games, for
-- the search of the Hidden list window.
CREATE TABLE developer_names (
    dev TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    count INTEGER NOT NULL
) WITHOUT ROWID;
-- The identities of one group (match previews, conflicts and rejections).
CREATE INDEX entry_ids_key ON entry_ids (key);
CREATE INDEX hidden_ids_key ON hidden_ids (key);
CREATE INDEX alt_ids_key ON alt_ids (key);
"""

_GAME_COLUMNS = 30
_LEWDCORNER_HOSTS = ("lewdcorner.com",)
_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?")
_PRODUCT_CODE_RE = re.compile(r"(?:RJ|VJ|BJ)\d+", re.I)


def weighted_rating(rating: object, count: object) -> float | None:
    """Bayesian weighted F95 rating, or None without a rating in (0, 5] and a positive count."""
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        return None
    if isinstance(rating, bool) or not isinstance(rating, (int, float)):
        return None
    if not 0 < rating <= 5:
        return None
    return (count * rating + F95_RATING_PRIOR_REVIEWS * F95_RATING_PRIOR_MEAN) / (
        count + F95_RATING_PRIOR_REVIEWS
    )


def plain_rating(rating: object) -> float | None:
    """The F95 rating as a float, or None outside (0, 5]; the feed gives 0 for no reviews."""
    if isinstance(rating, bool) or not isinstance(rating, (int, float)):
        return None
    return float(rating) if 0 < rating <= 5 else None


def card_cover_url(site: str, url: object) -> str:
    """A cover URL the wLib window may load, or "".

    F95 covers load from the preview host; covers on lewdcorner.com are never
    loaded by the window (the card shows the placeholder).
    """
    text = str(url or "").strip()
    if text.startswith("//"):
        text = "https:" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return ""
    if any(host == name or host.endswith("." + name) for name in _LEWDCORNER_HOSTS):
        return ""
    if site == "f95" and host == "attachments.f95zone.to":
        return urlunsplit(("https", "preview.f95zone.to", parts.path, parts.query, ""))
    return text


def _iso_date(value: object) -> str:
    """`YYYY-MM-DD` from an ISO-like date; a missing month or day becomes 01."""
    match = _DATE_RE.match(str(value or "").strip())
    if not match:
        return ""
    year, month, day = match.group(1), match.group(2) or "01", match.group(3) or "01"
    if year == "0000":
        return ""
    return f"{year}-{month}-{day}"


def _epoch(value: object) -> int:
    """The time of a past date; 0 for a missing or a planned (future) date."""
    date = _iso_date(value)
    if not date:
        return 0
    try:
        stamp = int(datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())
    except ValueError:
        return 0
    return stamp if stamp <= time.time() else 0


def _json(raw: object, default: object) -> object:
    if raw == "[]" or raw == "{}":
        return default
    try:
        return cast(object, json.loads(str(raw))) if raw else default
    except ValueError:
        return default


def _items(raw: object) -> list[object]:
    value = _json(raw, [])
    return cast(list[object], value) if isinstance(value, list) else []


def _strings(raw: object) -> list[str]:
    return [
        item.strip() for item in _items(raw) if isinstance(item, str) and item.strip()
    ]


def _named(raw: object, names: Mapping[int, str]) -> list[str]:
    """Names of a JSON list of IDs or names (prefixes, F95 tags)."""
    values: list[str] = []
    for item in _items(raw):
        if isinstance(item, int) and not isinstance(item, bool):
            name = names.get(item, "")
        elif isinstance(item, str) and item.isascii() and item.isdigit():
            name = names.get(int(item), "")
        else:
            name = item if isinstance(item, str) else ""
        if name.strip():
            values.append(name.strip())
    return values


def _lc_prefixes(raw: object, names: Mapping[int, str]) -> list[lewdcorner.LcPrefix]:
    prefixes: list[lewdcorner.LcPrefix] = []
    for item in _items(raw):
        if isinstance(item, int) and not isinstance(item, bool):
            prefix = lewdcorner.lc_prefix(names.get(item, ""), item)
        elif isinstance(item, str) and item.isascii() and item.isdigit():
            prefix = lewdcorner.lc_prefix(names.get(int(item), ""), int(item))
        else:
            prefix = lewdcorner.lc_prefix(item)
        if prefix:
            prefixes.append(prefix)
    return prefixes


def _stated_ids(raw: object) -> dict[str, list[str]]:
    """Store IDs a first post states, by kind (`external_ids` JSON)."""
    value = _json(raw, {})
    found: dict[str, list[str]] = {}
    if not isinstance(value, dict):
        return found
    for kind, entries in cast(dict[str, object], value).items():
        if kind not in MATCHABLE_SOURCES or not isinstance(entries, list):
            continue
        for entry in cast(list[object], entries):
            identity = (
                cast(dict[str, object], entry).get("id")
                if isinstance(entry, dict)
                else entry
            )
            if isinstance(identity, str) and identity.strip():
                found.setdefault(kind, []).append(identity.strip())
    return found


def _status(flags: f95zone.ThreadPrefixFlags) -> str:
    if flags.abandoned:
        return "abandoned"
    if flags.onhold:
        return "onhold"
    if flags.completed:
        return "completed"
    return "ongoing"


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _version_text(value: object) -> str:
    text = str(value or "").strip()
    return "" if _PRODUCT_CODE_RE.fullmatch(text) else text


@dataclass
class Entry:
    """One catalog entry with the fields the index needs."""

    site: str
    id: str
    title: str = ""
    titles: list[str] = field(default_factory=list)
    developer: str = ""
    developers: list[str] = field(default_factory=list)
    version: str = ""
    cover: str = ""
    updated_ts: int = 0
    released_at: str = ""
    tags: list[str] = field(default_factory=list)
    status: str = ""
    engine: str = ""
    rating: float | None = None
    rating_count: int | None = None
    tier: str = ""
    stated: dict[str, list[str]] = field(default_factory=dict)
    # When the catalog first saw the listing, or "".
    first_seen: str = ""
    # Names of `discover_languages`; none when the listing names no language.
    languages: list[str] = field(default_factory=list)


@dataclass
class BuildResult:
    games: int
    entries: int
    seconds: float
    size: int


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        str(name)
        for (name,) in cast(
            list[tuple[object]],
            conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall(),
        )
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            conn.execute(f"PRAGMA table_info({table})").fetchall(),
        )
    }


def _names(conn: sqlite3.Connection, tables: set[str], table: str) -> dict[int, str]:
    if table not in tables:
        return {}
    return {
        int(identity): str(name)
        for identity, name in cast(
            list[tuple[int, str]],
            conn.execute(f"SELECT id, name FROM {table}").fetchall(),
        )
        if name
    }


def _rows(conn: sqlite3.Connection, query: str) -> list[dict[str, object]]:
    return _rows_with_args(conn, query, ())


def _optional(columns: set[str], alias: str, name: str) -> str:
    return (
        f"{alias}.{name}" if name in columns else f"NULL AS {name}"
    )  # i18n-ignore: SQL


def _first_seen(conn: sqlite3.Connection, table: str, alias: str = "") -> str:
    """The select term of a listing's date; NULL from a table without it."""
    return _optional(_columns(conn, table), alias or table, "first_seen")


def _read_f95(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    prefix_names = _names(conn, tables, "f95_prefix_names")
    tag_names = _names(conn, tables, "f95_tag_names")
    if "f95_thread_details" in tables:
        details = _columns(conn, "f95_thread_details")
        fields = ", ".join(
            _optional(details, "d", name)
            for name in (
                "original_title",
                "aliases",
                "rating_count",
                "external_ids",
                "languages",
                "language",
            )
        )
        join = "LEFT JOIN f95_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok'"
    else:
        fields = (
            "NULL AS original_title, NULL AS aliases, NULL AS rating_count, "  # i18n-ignore: SQL
            + "NULL AS external_ids, NULL AS languages, NULL AS language"
        )
        join = ""
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT t.thread_id, t.title, t.creator, t.version, t.ts, t.rating, t.prefixes, "
        + f"t.tags, t.cover_url, {_first_seen(conn, 'f95_threads', 't')}, "  # i18n-ignore: SQL
        + f"{fields} FROM f95_threads t {join} WHERE t.removed_at IS NULL",
    ):
        prefixes = _named(row["prefixes"], prefix_names)
        labels = [f95zone.normalize_prefix_label(prefix) for prefix in prefixes]
        engine = next(
            (
                prefix
                for prefix, label in zip(prefixes, labels, strict=True)
                if label not in f95zone.NON_ENGINE_PREFIXES
            ),
            "",
        )
        rating = row["rating"]
        count = row["rating_count"]
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="f95",
                id=str(row["thread_id"]),
                title=title,
                titles=[
                    title,
                    str(row["original_title"] or ""),
                    *_strings(row["aliases"]),
                ],
                developer=str(row["creator"] or "").strip(),
                developers=[str(row["creator"] or "")],
                version=_version_text(row["version"]),
                cover=card_cover_url("f95", row["cover_url"]),
                updated_ts=_int(row["ts"]),
                tags=_named(row["tags"], tag_names),
                status=_status(f95zone.thread_prefix_flags(prefixes))
                if prefixes
                else "",
                engine=engine,
                rating=float(rating)
                if isinstance(rating, (int, float)) and not isinstance(rating, bool)
                else None,
                rating_count=count
                if isinstance(count, int) and not isinstance(count, bool)
                else None,
                stated=_stated_ids(row["external_ids"]),
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=discover_languages.names_of_post(
                    _strings(row["languages"]), row["language"]
                ),
            )
        )
    return entries


def _read_lc(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    prefix_names = _names(conn, tables, "lc_prefix_names")
    if "lc_thread_details" in tables:
        details = _columns(conn, "lc_thread_details")
        fields = (
            "d.developer, d.released_at, d.external_ids, "  # i18n-ignore: SQL
            + f"{_optional(details, 'd', 'languages')}, {_optional(details, 'd', 'language')}"
        )
        join = "LEFT JOIN lc_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok'"
    else:
        fields = (
            "NULL AS developer, NULL AS released_at, NULL AS external_ids, "  # i18n-ignore: SQL
            + "NULL AS languages, NULL AS language"
        )
        join = ""
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT t.thread_id, t.title, t.creator, t.version, t.ts, t.tier, t.prefixes, "
        + f"t.tags, t.cover_url, {_first_seen(conn, 'lc_threads', 't')}, "  # i18n-ignore: SQL
        + f"{fields} FROM lc_threads t {join} WHERE t.removed_at IS NULL",
    ):
        prefixes = _lc_prefixes(row["prefixes"], prefix_names)
        engine, flags = lewdcorner.prefix_details(prefixes)
        developer = str(row["developer"] or row["creator"] or "").strip()
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="lc",
                id=str(row["thread_id"]),
                title=title,
                titles=[title],
                developer=developer,
                developers=[str(row["developer"] or ""), str(row["creator"] or "")],
                version=_version_text(row["version"]),
                cover=card_cover_url("lc", row["cover_url"]),
                updated_ts=_int(row["ts"]),
                released_at=_iso_date(row["released_at"]),
                tags=_strings(row["tags"]),
                status=_status(flags) if prefixes else "",
                engine=engine,
                tier=str(row["tier"] or ""),
                stated=_stated_ids(row["external_ids"]),
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=discover_languages.names_of_post(
                    _strings(row["languages"]), row["language"]
                ),
            )
        )
    return entries


def _read_dlsite(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    if "dlsite_works" not in tables:
        return []
    columns = _columns(conn, "dlsite_works")
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT w.product_id, w.title, w.circle, w.released_at, w.cover_url, "
        + f"{_optional(columns, 'w', 'title_en')}, {_optional(columns, 'w', 'circle_en')}, "
        + f"{_optional(columns, 'w', 'first_seen')}, {_optional(columns, 'w', 'languages')} "
        + "FROM dlsite_works w WHERE w.removed_at IS NULL AND COALESCE(w.site, '') != 'appx'",
    ):
        title_en = str(row["title_en"] or "").strip()
        title = str(row["title"] or "").strip()
        circle_en = str(row["circle_en"] or "").strip()
        circle = str(row["circle"] or "").strip()
        released = _iso_date(row["released_at"])
        entries.append(
            Entry(
                site="dlsite",
                id=str(row["product_id"]),
                title=title_en or title,
                titles=[title_en, title],
                developer=circle_en or circle,
                developers=[circle_en, circle],
                cover=card_cover_url("dlsite", row["cover_url"]),
                updated_ts=_epoch(released),
                released_at=released,
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=discover_languages.names_of_all(_strings(row["languages"])),
            )
        )
    return entries


# VNDB `devstatus`: 0 finished, 1 in development, 2 cancelled.
_VNDB_STATUSES = {0: "completed", 1: "ongoing", 2: "abandoned"}


def _read_vndb(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    if "vndb_vns" not in tables:
        return []
    entries: list[Entry] = []
    columns = _columns(conn, "vndb_vns")
    for row in _rows(
        conn,
        "SELECT v.vn_id, v.title, v.alttitle, v.developers, v.released, v.cover_url, "
        + f"{_optional(columns, 'v', 'devstatus')}, {_optional(columns, 'v', 'first_seen')}, "
        + f"{_optional(columns, 'v', 'languages')}, {_optional(columns, 'v', 'olang')} "
        + "FROM vndb_vns v WHERE v.removed_at IS NULL",
    ):
        developers = _strings(row["developers"])
        released = _iso_date(row["released"])
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="vndb",
                id=str(row["vn_id"]),
                title=title,
                titles=[title, str(row["alttitle"] or "")],
                developer=developers[0] if developers else "",
                developers=developers,
                cover=card_cover_url("vndb", row["cover_url"]),
                updated_ts=_epoch(released),
                released_at=released,
                status=_VNDB_STATUSES.get(_int(row["devstatus"]), "")
                if row["devstatus"] is not None
                else "",
                first_seen=discover_seen.parse(row["first_seen"]),
                # The original language until the builder has read the others.
                languages=discover_languages.from_codes(
                    _strings(row["languages"]) or [row["olang"]]
                ),
            )
        )
    return entries


def _read_ryuu(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    if "ryuu_posts" not in tables:
        return []
    columns = _columns(conn, "ryuu_posts")
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT post_id, title, developer, version, published_at, cover_url, "
        + f"{_optional(columns, 'p', 'first_seen')}, {_optional(columns, 'p', 'language')} "
        + "FROM ryuu_posts p WHERE removed_at IS NULL",
    ):
        published = _iso_date(row["published_at"])
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="ryuugames",
                id=str(row["post_id"]),
                title=title,
                titles=[title],
                developer=str(row["developer"] or "").strip(),
                developers=[str(row["developer"] or "")],
                version=_version_text(row["version"]),
                cover=card_cover_url("ryuugames", row["cover_url"]),
                # A post's modification time changes on site-wide edits, so
                # the post date stands for the update time.
                updated_ts=_epoch(published),
                released_at=published,
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=discover_languages.names_of(row["language"]),
            )
        )
    return entries


def _steam_languages(raw: object) -> list[str]:
    """The languages with an interface or subtitles, not those of the audio."""
    texts: list[object] = []
    for item in _items(raw):
        if isinstance(item, dict):
            support = cast(dict[str, object], item)
            if support.get("interface") is True or support.get("subtitles") is True:
                texts.append(support.get("language"))
    return discover_languages.names_of_all(texts)


def _read_steam(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    if "steam_apps" not in tables:
        return []
    columns = _columns(conn, "steam_apps")
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT app_id, title, developers, released_at, cover_url, header_url, "
        + f"{_optional(columns, 'a', 'first_seen')}, {_optional(columns, 'a', 'languages')} "
        + "FROM steam_apps a WHERE removed_at IS NULL",
    ):
        developers = _strings(row["developers"])
        released = _iso_date(row["released_at"])
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="steam",
                id=str(row["app_id"]),
                title=title,
                titles=[title],
                developer=", ".join(developers),
                developers=developers,
                cover=card_cover_url("steam", row["cover_url"])
                or card_cover_url("steam", row["header_url"]),
                updated_ts=_epoch(released),
                released_at=released,
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=_steam_languages(row["languages"]),
            )
        )
    return entries


def _read_itch(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    if "itch_games" not in tables:
        return []
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT id, title, developers, cover_url, updated_at, "
        + f"{_first_seen(conn, 'itch_games')} FROM itch_games WHERE removed_at IS NULL",
    ):
        developers = _strings(row["developers"])
        title = str(row["title"] or "").strip()
        entries.append(
            Entry(
                site="itch",
                id=str(row["id"]),
                title=title,
                titles=[title],
                developer=", ".join(developers),
                developers=developers,
                cover=card_cover_url("itch", row["cover_url"]),
                updated_ts=_epoch(row["updated_at"]),
                first_seen=discover_seen.parse(row["first_seen"]),
            )
        )
    return entries


def _read_animesharing(conn: sqlite3.Connection, tables: set[str]) -> list[Entry]:
    """Threads the builder placed in a group (one per DLsite or FANZA code)."""
    if "animesharing_threads" not in tables:
        return []
    columns = _columns(conn, "animesharing_threads")
    placed = ""
    if "game_groups" in tables:
        placed = (
            " AND CAST(thread_id AS TEXT) IN "
            + "(SELECT id FROM game_groups WHERE src = 'animesharing')"  # i18n-ignore: SQL
        )
    entries: list[Entry] = []
    for row in _rows(
        conn,
        "SELECT thread_id, title, maker, posted_on, last_post_at, dlsite_codes, "
        + f"fanza_codes, {_optional(columns, 't', 'first_seen')}, "
        + f"{_optional(columns, 't', 'language')}, {_optional(columns, 't', 'title_languages')} "
        + f"FROM animesharing_threads t WHERE removed_at IS NULL{placed}",
    ):
        title = str(row["title"] or "").strip()
        maker = str(row["maker"] or "").strip()
        stated = {
            kind: codes
            for kind, codes in (
                ("dlsite", _strings(row["dlsite_codes"])),
                ("fanza", _strings(row["fanza_codes"])),
            )
            if codes
        }
        entries.append(
            Entry(
                site="animesharing",
                id=str(row["thread_id"]),
                title=title,
                titles=[title],
                developer=maker,
                developers=[maker],
                updated_ts=_epoch(row["last_post_at"]),
                released_at=_iso_date(row["posted_on"]),
                stated=stated,
                first_seen=discover_seen.parse(row["first_seen"]),
                languages=discover_languages.names_of_all(
                    [row["language"], *_strings(row["title_languages"])]
                ),
            )
        )
    return entries


def _read_relations(
    conn: sqlite3.Connection, tables: set[str]
) -> list[tuple[Node, Node, str, str]]:
    """`(anchor, listing, relation, language)` rows of `listing_relations`.

    None from an older catalog without the table or its columns.
    """
    if LISTING_RELATIONS_TABLE not in tables:
        return []
    columns = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            conn.execute(f"PRAGMA table_info({LISTING_RELATIONS_TABLE})").fetchall(),
        )
    }
    if not set(LISTING_RELATION_COLUMNS) <= columns:
        return []
    found: list[tuple[Node, Node, str, str]] = []
    for src, identity, alt_src, alt_id, relation, language in cast(
        list[tuple[object, object, object, object, object, object]],
        conn.execute(
            "SELECT src, id, alt_src, alt_id, relation, language "
            + f"FROM {LISTING_RELATIONS_TABLE}"
        ).fetchall(),
    ):
        if relation not in LISTING_RELATIONS:
            continue
        found.append(
            (
                (str(src), str(identity)),
                (str(alt_src), str(alt_id)),
                str(relation),
                str(language or "").strip(),
            )
        )
    return found


def _steam_links(conn: sqlite3.Connection, tables: set[str]) -> dict[Node, list[str]]:
    found: dict[Node, list[str]] = defaultdict(list)
    if "links" not in tables:
        return found
    for src, identity, steam_id in cast(
        list[tuple[str, str, str]],
        conn.execute(
            "SELECT src_a, id_a, id_b FROM links WHERE src_b = 'steam'"
        ).fetchall(),
    ):
        found[(str(src), str(identity))].append(str(steam_id))
    return found


def _group_keys(
    conn: sqlite3.Connection, tables: set[str], nodes: Iterable[Node]
) -> dict[Node, str]:
    """Each entry's group key; an entry outside `game_groups` is its own group."""
    keys: dict[Node, str] = {}
    if "game_groups" in tables:
        keys = {
            (str(src), str(identity)): str(key)
            for src, identity, key in cast(
                list[tuple[str, str, str]],
                conn.execute("SELECT src, id, group_key FROM game_groups").fetchall(),
            )
        }
    return {node: keys.get(node) or f"{node[0]}:{node[1]}" for node in nodes}


def _first(values: Iterable[str]) -> str:
    return next((value for value in values if value), "")


# The card fields the shared selector decides (`core/sources/selection.py`).
CARD_FIELDS: tuple[str, ...] = ("title", "developer", "cover_image_path", "engine")


def card_fields(
    entries: Iterable[Entry], orders: Mapping[str, Sequence[str]] | None = None
) -> dict[str, str]:
    """A group's title, developer, cover and engine through the shared selector.

    Discover inputs: catalog evidence only, the global field `orders` and no
    game's own choice (no primary, no per-field choice), and covers the
    window may load (`card_cover_url` already empties a LewdCorner image, so
    it gives no candidate). With the same inputs the library and Add Game
    choose the same values.
    """
    from core.sources.selection import Candidate, catalog_values

    candidates = [
        Candidate(
            entry.site,
            entry.id,
            {
                "title": entry.title,
                "developer": entry.developer,
                "cover_image_path": entry.cover,
                "engine": entry.engine,
            },
        )
        for entry in entries
    ]
    return catalog_values(candidates, CARD_FIELDS, orders or {})


def _card(
    key: str,
    members: list[Entry],
    steam: Mapping[Node, list[str]],
    today: str,
    orders: Mapping[str, Sequence[str]] | None = None,
) -> tuple[tuple[object, ...], dict[str, tuple[str, bool]], set[tuple[str, str]]]:
    """The `games` row of a group, its tags (key -> name) and its identities."""
    by_site = {entry.site: entry for entry in members}
    ordered = [by_site[site] for site in SITE_ORDER if site in by_site]
    f95, lc = by_site.get("f95"), by_site.get("lc")
    shown = card_fields(ordered, orders)
    title = shown["title"]
    developer = shown["developer"]
    version, latest = lewdcorner.pick_latest(
        (f95.version, f"{f95.updated_ts:020d}") if f95 else None,
        (lc.version, f"{lc.updated_ts:020d}") if lc else None,
    )
    version_site = {"both": "f95"}.get(latest, latest)
    if not version:
        other = next(
            (
                entry
                for entry in ordered
                if entry.site not in ("f95", "lc") and entry.version
            ),
            None,
        )
        version, version_site = (other.version, other.site) if other else ("", "")
    cover = shown["cover_image_path"]
    # Tag key -> (display name, from F95). The F95 name wins; an LC slug
    # shows with spaces.
    tags: dict[str, tuple[str, bool]] = {}
    for entry in (f95, lc):
        if entry is None:
            continue
        for name in entry.tags:
            if tag := tag_key(name):
                _ = tags.setdefault(
                    tag,
                    (name.replace("-", " "), False)
                    if entry.site == "lc"
                    else (name, True),
                )
    thread = f95 if f95 and f95.status else lc if lc and lc.status else None
    vndb = by_site.get("vndb")
    # Without a thread status, VNDB's development status.
    status = thread.status if thread else (vndb.status if vndb else "")
    engine = shown["engine"]
    rating = f95.rating if f95 else None
    count = f95.rating_count if f95 else None
    weighted = weighted_rating(rating, count)
    # Keep title evidence separate. A secondary creator can be absent from
    # the displayed developer field, or be another game's valid alias.
    # Normalize each title once for search, matching and sorting. Keep
    # search order interleaved by entry, including its developers.
    match_titles: dict[str, None] = {}
    search: dict[str, None] = {}
    sort_title: str | None = None
    for entry in ordered:
        for value in entry.titles:
            text = normalize_text(value)
            if value == title:
                sort_title = text
            if text:
                match_titles[text] = search[text] = None
        for value in entry.developers:
            if text := normalize_text(value):
                search[text] = None
    if sort_title is None:
        sort_title = normalize_text(title)
    # A translation is often on one site only, so every listing counts.
    languages = sorted({name for entry in ordered for name in entry.languages})
    identities: set[tuple[str, str]] = set()
    for entry in ordered:
        identities.add((entry.site, entry.id))
        for kind, values in entry.stated.items():
            identities.update((kind, value) for value in values)
        identities.update(
            ("steam", value) for value in steam.get((entry.site, entry.id), ())
        )
    row = (
        key,
        title,
        sort_title or title.casefold(),
        developer,
        version,
        version_site,
        cover,
        sum(SITE_BITS[entry.site] for entry in ordered),
        int(f95.id) if f95 else None,
        int(lc.id) if lc else None,
        lc.tier if lc else "",
        by_site["dlsite"].id if "dlsite" in by_site else "",
        by_site["vndb"].id if "vndb" in by_site else "",
        int(by_site["ryuugames"].id) if "ryuugames" in by_site else None,
        int(by_site["steam"].id) if "steam" in by_site else None,
        by_site["itch"].id if "itch" in by_site else "",
        int(by_site["animesharing"].id) if "animesharing" in by_site else None,
        "|" + "|".join(sorted(tags)) + "|" if tags else "",
        status,
        engine,
        rating,
        count,
        weighted,
        weighted if weighted is not None else plain_rating(rating),
        _first(entry.released_at for entry in ordered if entry.released_at <= today),
        max((entry.updated_ts for entry in ordered), default=0),
        "\n".join(search),
        "\n".join(match_titles),
        min((entry.first_seen for entry in ordered if entry.first_seen), default=""),
        "|" + "|".join(languages) + "|" if languages else "",
    )
    return row, tags, identities


def _identity(kind: str, value: str) -> tuple[str, str]:
    """Library form of an identity (`game_links` and thread IDs)."""
    if kind == "dlsite":
        return kind, value.upper()
    if kind in ("vndb", "fanza", "itch"):
        return kind, value.lower()
    return kind, value


def identity_form(kind: str, value: str) -> tuple[str, str]:
    """The `entry_ids` form of a site identity (DLsite upper, VNDB lower, ...)."""
    return _identity(kind, value)


def sites_off_key(sites_off: Iterable[str]) -> str:
    """The `META_SITES_OFF` value of a set of turned-off sites."""
    return ",".join(sorted({site for site in sites_off if site in SITE_BITS}))


def _entry_identities(
    entry: Entry, steam: Mapping[Node, list[str]]
) -> set[tuple[str, str]]:
    """An entry's own identity, the store IDs its post states and its Steam links."""
    found = {(entry.site, entry.id)}
    for kind, values in entry.stated.items():
        found.update((kind, value) for value in values)
    found.update(("steam", value) for value in steam.get((entry.site, entry.id), ()))
    return found


def _developer_names(entries: Iterable[Entry]) -> set[str]:
    """Every developer name of a group's entries.

    A Steam or itch.io entry shows its developers as one joined text, so that
    text is a name too: hiding the shown name must match the card.
    """
    return {
        name
        for entry in entries
        for value in (*entry.developers, entry.developer)
        if (name := value.strip())
    }


def build_index(
    catalog_path: str | os.PathLike[str],
    target: str | os.PathLike[str],
    *,
    catalog_sha256: str = "",
    sites_off: Iterable[str] = (),
    field_orders: Mapping[str, Sequence[str]] | None = None,
) -> BuildResult:
    """Build the index from a catalog file into `target`, replacing it atomically.

    Only entries of enabled sites make cards, tags, search text, covers and
    links (filtered before a group collapses into its card, so a turned-off
    partner leaks nothing). A group with only turned-off entries has no card.
    The identities of turned-off entries (and turned-off kinds stated by
    enabled ones) of a group with a card go to `hidden_ids` for the library
    markers. Raises `sqlite3.Error` or `OSError` on failure; `target` is then
    unchanged.
    """
    started = time.monotonic()
    off = frozenset(site for site in sites_off if site in SITE_BITS)
    orders = normalize_field_orders(dict(field_orders or {}))
    source = Path(catalog_path)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as conn:
        tables = _tables(conn)
        entries = [
            *(_read_f95(conn, tables) if "f95_threads" in tables else []),
            *(_read_lc(conn, tables) if "lc_threads" in tables else []),
            *_read_dlsite(conn, tables),
            *_read_vndb(conn, tables),
            *_read_ryuu(conn, tables),
            *_read_steam(conn, tables),
            *_read_itch(conn, tables),
            *_read_animesharing(conn, tables),
        ]
        steam = _steam_links(conn, tables)
        keys = _group_keys(conn, tables, ((entry.site, entry.id) for entry in entries))
        relations = _read_relations(conn, tables)
    groups: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        groups[keys[(entry.site, entry.id)]].append(entry)
    final = Path(target)
    temporary = final.with_name(f"{final.name}.tmp-{os.getpid()}")
    _remove(temporary)
    try:
        with closing(sqlite3.connect(temporary)) as out:
            _ = out.execute("PRAGMA journal_mode = OFF")
            _ = out.execute("PRAGMA synchronous = OFF")
            _ = out.executescript(_SCHEMA)
            tag_names: dict[str, tuple[str, bool]] = {}
            tag_counts: dict[str, int] = defaultdict(int)
            language_counts: Counter[str] = Counter()
            rows: list[tuple[object, ...]] = []
            identities: list[tuple[str, str, str]] = []
            hidden: list[tuple[str, str, str]] = []
            carded: set[str] = set()
            # Developer key of each spelling; the same names repeat often.
            developer_keys: dict[str, str] = {}
            developer_rows: list[tuple[str, str]] = []
            spellings: dict[str, Counter[str]] = defaultdict(Counter)
            today = datetime.now(UTC).date().isoformat()
            for key, members in groups.items():
                enabled = [entry for entry in members if entry.site not in off]
                if not enabled:
                    continue
                carded.add(key)
                row, tags, ids = _card(key, enabled, steam, today, orders)
                rows.append(row)
                language_counts.update(
                    {name for entry in enabled for name in entry.languages}
                )
                for tag, name in tags.items():
                    tag_counts[tag] += 1
                    if tag not in tag_names or (name[1] and not tag_names[tag][1]):
                        tag_names[tag] = name
                names: dict[str, list[str]] = defaultdict(list)
                for developer in _developer_names(enabled):
                    if (dev := developer_keys.get(developer)) is None:
                        dev = developer_keys[developer] = developer_key(developer)
                    names[dev].append(developer)
                for dev, found in names.items():
                    developer_rows.append((dev, key))
                    spellings[dev].update(found)
                shown = {item for item in ids if item[0] not in off}
                kept = {item for item in ids if item[0] in off}
                for entry in members:
                    if entry.site in off:
                        kept.update(_entry_identities(entry, steam))
                identities.extend(
                    (*_identity(kind, value), key) for kind, value in shown
                )
                hidden.extend(
                    (*_identity(kind, value), key) for kind, value in kept - shown
                )
            with out:
                _ = out.executemany(
                    f"INSERT INTO games VALUES ({', '.join('?' * _GAME_COLUMNS)})",
                    rows,
                )
                _ = out.executemany(
                    "INSERT OR IGNORE INTO entry_ids (kind, value, key) VALUES (?, ?, ?)",
                    identities,
                )
                _ = out.executemany(
                    "INSERT OR IGNORE INTO hidden_ids (kind, value, key) VALUES (?, ?, ?)",
                    hidden,
                )
                _ = out.executemany(
                    "INSERT OR IGNORE INTO alt_ids (kind, value, key, relation, "
                    + "language) VALUES (?, ?, ?, ?, ?)",
                    (
                        (*_identity(*listing), key, relation, language)
                        for anchor, listing, relation, language in relations
                        if listing[0] not in off
                        and (key := keys.get(anchor, "")) in carded
                    ),
                )
                _ = out.executemany(
                    "INSERT INTO tags (key, name, count) VALUES (?, ?, ?)",
                    (
                        (tag, tag_names[tag][0], count)
                        for tag, count in tag_counts.items()
                    ),
                )
                _ = out.executemany(
                    "INSERT INTO languages (name, count) VALUES (?, ?)",
                    language_counts.items(),
                )
                _ = out.executemany(
                    "INSERT INTO developers (dev, key) VALUES (?, ?)", developer_rows
                )
                games_of = Counter(dev for dev, _key in developer_rows)
                _ = out.executemany(
                    "INSERT INTO developer_names (dev, name, count) VALUES (?, ?, ?)",
                    (
                        (
                            dev,
                            # The same spelling for the same catalog on a tie.
                            min(found, key=lambda name: (-found[name], name)),
                            games_of[dev],
                        )
                        for dev, found in spellings.items()
                    ),
                )
                _ = out.executemany(
                    "INSERT INTO meta (key, value) VALUES (?, ?)",
                    (
                        (META_FORMAT, str(INDEX_FORMAT)),
                        (META_CATALOG_SHA256, catalog_sha256),
                        (META_SITES_OFF, sites_off_key(off)),
                        (META_FIELD_ORDERS, orders_key(orders, CARD_FIELDS)),
                        (
                            META_ADDED_UNTIL,
                            max((entry.first_seen for entry in entries), default=""),
                        ),
                        (
                            META_BUILT_AT,
                            datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                        ),
                    ),
                )
            _ = out.execute("ANALYZE")
        replace_retrying(str(temporary), str(final))
    except BaseException:
        _remove(temporary)
        raise
    return BuildResult(
        games=len(rows),
        entries=len(entries),
        seconds=time.monotonic() - started,
        size=final.stat().st_size,
    )


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def index_meta(path: str | os.PathLike[str]) -> dict[str, str]:
    """The index file's meta values, or {} when it is missing or unreadable."""
    target = Path(path)
    if not target.is_file():
        return {}
    try:
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as conn:
            return {
                str(key): str(value)
                for key, value in cast(
                    list[tuple[object, object]],
                    conn.execute("SELECT key, value FROM meta").fetchall(),
                )
            }
    except (sqlite3.Error, OSError, ValueError):
        return {}


def added_until(path: str | os.PathLike[str]) -> str:
    """The newest date of the index's listings, or "" without dates."""
    return discover_seen.parse(index_meta(path).get(META_ADDED_UNTIL))


def index_is_current(
    path: str | os.PathLike[str],
    catalog_sha256: str,
    sites_off: Iterable[str] = (),
    field_orders: Mapping[str, Sequence[str]] | None = None,
) -> bool:
    """True when the index exists, has this layout and was built from this
    catalog for this set of turned-off sites and these card field orders."""
    meta = index_meta(path)
    return (
        meta.get(META_FORMAT) == str(INDEX_FORMAT)
        and meta.get(META_CATALOG_SHA256) == catalog_sha256
        and meta.get(META_SITES_OFF, "") == sites_off_key(sites_off)
        and meta.get(META_FIELD_ORDERS, "{}")
        == orders_key(field_orders or {}, CARD_FIELDS)
    )


class DiscoverIndex:
    """The index file's lifecycle: build when stale, replace atomically, remove.

    `ensure` runs on the catalog thread; the bridge reads `state` and `path`.
    """

    def __init__(
        self,
        data_dir: str,
        *,
        enabled: Callable[[], bool],
        sites_off: Callable[[], Iterable[str]] = lambda: (),
        field_orders: Callable[[], Mapping[str, Sequence[str]]] = lambda: {},
        on_ready: Callable[[], None] | None = None,
        on_stale: Callable[[], None] | None = None,
    ) -> None:
        self.path: Path = Path(data_dir) / INDEX_FILE
        # `on_ready` runs when `ensure` finds or makes a current index;
        # `on_stale` when a build starts or the index is removed. Both run on
        # the caller's thread and must return at once.
        self._on_ready: Callable[[], None] | None = on_ready
        self._on_stale: Callable[[], None] | None = on_stale
        self._enabled: Callable[[], bool] = enabled
        # The effective sites turned off on this device, read at each build.
        self._sites_off: Callable[[], Iterable[str]] = sites_off
        # The global field orders, read at each build (portable setting).
        self._field_orders: Callable[[], Mapping[str, Sequence[str]]] = field_orders
        # One build at a time. remove() does not wait for a build: the
        # setting is saved first, and a build checks it again after writing.
        self._lock: threading.Lock = threading.Lock()
        self._building: bool = False
        # True once the file was seen in this layout; builds only write it.
        self._layout_ok: bool = False
        self.error: str = ""
        for stale in self.path.parent.glob(f"{INDEX_FILE}.tmp-*"):
            _remove(stale)

    @property
    def building(self) -> bool:
        return self._building

    def ready(self) -> bool:
        """An index in this layout is there; the old one of an update is not."""
        if self._building or not self.path.is_file():
            return False
        if not self._layout_ok:
            self._layout_ok = index_meta(self.path).get(META_FORMAT) == str(
                INDEX_FORMAT
            )
        return self._layout_ok

    def is_current(self, catalog_sha256: str) -> bool:
        return bool(catalog_sha256) and index_is_current(
            self.path, catalog_sha256, self._sites_off(), self._field_orders()
        )

    def ensure(self, catalog_path: str | os.PathLike[str], catalog_sha256: str) -> bool:
        """Build the index unless it is current; True when a build ran and succeeded.

        A site change saved during a build (a late save) builds again at once,
        so the index never stays on an old site set.
        """
        with self._lock:
            built = False
            while True:
                if not self._enabled() or not catalog_sha256:
                    self.remove()
                    return False
                off = sites_off_key(self._sites_off())
                orders = dict(self._field_orders())
                if index_is_current(self.path, catalog_sha256, off.split(","), orders):
                    _notify(self._on_ready)
                    return built
                _notify(self._on_stale)
                self._building = True
                try:
                    result = build_index(
                        catalog_path,
                        self.path,
                        catalog_sha256=catalog_sha256,
                        sites_off=off.split(","),
                        field_orders=orders,
                    )
                except (sqlite3.Error, OSError) as exc:
                    self.error = str(exc) or type(exc).__name__
                    print(f"[wLib] Could not build the Discover index: {self.error}")
                    return False
                finally:
                    self._building = False
                self.error = ""
                print(
                    f"[wLib] Discover index: {result.games} games from {result.entries} "
                    + f"entries in {result.seconds:.1f} s ({result.size // 1024} KiB)"
                )
                if not self._enabled():
                    remove_retrying(str(self.path))
                    return False
                built = True

    def remove(self) -> None:
        """Delete the index; used when the catalog is turned off.

        `on_stale` runs first: it stops the match review, which would otherwise
        keep the file open for its whole pass and block the delete on Windows.
        """
        _notify(self._on_stale)
        remove_retrying(str(self.path))
        self.error = ""


def _notify(callback: Callable[[], None] | None) -> None:
    if callback is None:
        return
    try:
        callback()
    except Exception as exc:  # noqa: BLE001 - a listener must not break a build
        print(f"[wLib] Discover index listener failed: {exc}")


# --- Queries ---------------------------------------------------------------

PAGE_SIZE = 120
ADDED = "added"
SORTS: dict[str, str] = {
    # SQLite puts NULL and "" last in a descending order.
    "updated": "updated_ts DESC, sort_title, key",  # i18n-ignore: SQL
    "rating": "score DESC, sort_title, key",  # i18n-ignore: SQL
    "released": "released_at DESC, sort_title, key",  # i18n-ignore: SQL
    "title": "sort_title, key",  # i18n-ignore: SQL
    ADDED: "added_at DESC, sort_title, key",  # i18n-ignore: SQL
    # The games that nothing matches; the ranked ones come before them.
    "for_you": "score DESC, sort_title, key",  # i18n-ignore: SQL
}
FOR_YOU = "for_you"
RATING_STEPS = (3.5, 4.0, 4.5)
_CARD_COLUMNS = (
    "key, title, developer, version, version_site, cover_url, sites, f95_id, lc_id, "  # i18n-ignore: SQL
    + "lc_tier, dlsite_id, vndb_id, ryuu_id, steam_id, itch_id, animesharing_id, "
    + "status, engine, rating, rating_count, "
    + "wrating, score, released_at, updated_ts, added_at"
)


@dataclass
class DiscoverQuery:
    search: str = ""
    include_sites: list[str] = field(default_factory=list)
    exclude_sites: list[str] = field(default_factory=list)
    include_tags: list[str] = field(default_factory=list)
    exclude_tags: list[str] = field(default_factory=list)
    tag_match: Literal["all", "any"] = "all"
    statuses: list[str] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    # Names of `discover_languages.LANGUAGES`; a game with any of them matches.
    languages: list[str] = field(default_factory=list)
    # With a language: also the games without a known one.
    unknown_language: bool = False
    # Keys of whole developer names (`tag_keys.developer_key`).
    developers: list[str] = field(default_factory=list)
    min_rating: float | None = None
    hide_library: bool = False
    # Include the games of the Hidden list, marked with their reasons.
    show_hidden: bool = False
    # Only games added after this time (`discover_seen`); "" for all games.
    # Never from the page: `parse_query()` does not read it.
    added_after: str = ""
    sort: str = "updated"
    offset: int = 0
    limit: int = PAGE_SIZE


def _string_list(value: object, allowed: Iterable[str] | None = None) -> list[str]:
    if not isinstance(value, list):
        return []
    known = set(allowed) if allowed is not None else None
    found = dict.fromkeys(
        item.strip()
        for item in cast(list[object], value)
        if isinstance(item, str)
        and item.strip()
        and (known is None or item.strip() in known)
    )
    return list(found)


def _count(value: object, default: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(0, min(value, maximum))


def parse_query(params: object) -> DiscoverQuery:
    """A query from untrusted bridge parameters; unknown values are dropped."""
    raw = cast(dict[str, object], params) if isinstance(params, dict) else {}
    search = raw.get("search")
    rating = raw.get("min_rating")
    sort = raw.get("sort")
    raw_tag_match = raw.get("tag_match")
    tag_match: Literal["all", "any"] = "any" if raw_tag_match == "any" else "all"
    return DiscoverQuery(
        search=search[:200] if isinstance(search, str) else "",
        include_sites=_string_list(raw.get("include_sites"), SITE_ORDER),
        exclude_sites=_string_list(raw.get("exclude_sites"), SITE_ORDER),
        include_tags=[
            tag for tag in map(tag_key, _string_list(raw.get("include_tags"))) if tag
        ],
        exclude_tags=[
            tag for tag in map(tag_key, _string_list(raw.get("exclude_tags"))) if tag
        ],
        tag_match=tag_match,
        statuses=_string_list(raw.get("statuses"), STATUSES),
        engines=_string_list(raw.get("engines")),
        languages=_string_list(raw.get("languages"), discover_languages.LANGUAGES),
        unknown_language=raw.get("unknown_language") is True,
        developers=[
            dev
            for dev in map(developer_key, _string_list(raw.get("developers")))
            if dev
        ],
        min_rating=float(rating)
        if isinstance(rating, (int, float))
        and not isinstance(rating, bool)
        and float(rating) in RATING_STEPS
        else None,
        hide_library=raw.get("hide_library") is True,
        show_hidden=raw.get("show_hidden") is True,
        sort=sort if isinstance(sort, str) and sort in SORTS else "updated",
        offset=_count(raw.get("offset"), 0, 10_000_000),
        limit=_count(raw.get("limit"), PAGE_SIZE, PAGE_SIZE) or PAGE_SIZE,
    )


def _like(word: str) -> str:
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _where(query: DiscoverQuery) -> tuple[str, list[object]]:
    terms: list[str] = []
    args: list[object] = []
    for word in normalize_text(query.search).split():
        terms.append("search_text LIKE ? ESCAPE '\\'")  # i18n-ignore: SQL
        args.append(_like(word))
    if query.include_sites:
        terms.append("(sites & ?) != 0")
        args.append(sum(SITE_BITS[site] for site in query.include_sites))
    if query.exclude_sites:
        # Hide only games found on excluded sites alone.
        terms.append("(sites & ~?) != 0")
        args.append(sum(SITE_BITS[site] for site in query.exclude_sites))
    if query.include_tags:
        if query.tag_match == "any":
            terms.append(
                "("  # i18n-ignore: SQL
                + " OR ".join(
                    "tags LIKE ? ESCAPE '\\'" for _ in query.include_tags
                )  # i18n-ignore: SQL
                + ")"
            )
            args.extend(_like(f"|{tag}|") for tag in query.include_tags)
        else:
            for tag in query.include_tags:
                terms.append("tags LIKE ? ESCAPE '\\'")  # i18n-ignore: SQL
                args.append(_like(f"|{tag}|"))
    for tag in query.exclude_tags:
        terms.append("tags NOT LIKE ? ESCAPE '\\'")  # i18n-ignore: SQL
        args.append(_like(f"|{tag}|"))
    if query.statuses:
        terms.append(
            f"status IN ({', '.join('?' * len(query.statuses))})"
        )  # i18n-ignore: SQL
        args.extend(query.statuses)
    if query.engines:
        terms.append(
            f"engine IN ({', '.join('?' * len(query.engines))})"
        )  # i18n-ignore: SQL
        args.extend(query.engines)
    if query.languages:
        matches = ["languages LIKE ?"] * len(query.languages)  # i18n-ignore: SQL
        args.extend(f"%|{name}|%" for name in query.languages)
        if query.unknown_language:
            matches.append("languages = ''")
        terms.append(f"({' OR '.join(matches)})")
    if query.developers:
        terms.append(
            "key IN (SELECT key FROM developers WHERE dev IN "  # i18n-ignore: SQL
            + f"({', '.join('?' * len(query.developers))}))"
        )
        args.extend(query.developers)
    if query.min_rating is not None:
        terms.append("score >= ?")
        args.append(query.min_rating)
    if query.hide_library:
        terms.append(
            "key NOT IN (SELECT key FROM temp.library_keys)"
        )  # i18n-ignore: SQL
    if query.added_after:
        terms.append("added_at > ?")
        args.append(query.added_after)
    return (" WHERE " + " AND ".join(terms)) if terms else "", args


@dataclass(frozen=True)
class LibraryMark:
    game_id: int
    state: str  # "installed", "in_library", or "wishlisted"


# (kind, value, game_id, priority_rank) where rank 2 = non-wishlisted installed,
# 1 = non-wishlisted not installed, 0 = wishlisted.
LibraryIdentity = tuple[str, str, int, int]


def library_identities(conn: sqlite3.Connection) -> list[LibraryIdentity]:
    """`(kind, value, game id, state rank)` for each identity of each library game."""
    from core.ownership import is_installed_path, resolve_ownership

    found: list[LibraryIdentity] = []
    cols = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            conn.execute("PRAGMA table_info(games)").fetchall(),
        )
        if len(row) > 1 and row[1]
    }
    if "ownership" in cols:
        games = cast(
            list[tuple[int, object, object, object, object]],
            conn.execute(
                "SELECT id, f95_url, lc_url, exe_path, ownership FROM games"
            ).fetchall(),
        )
    else:
        games = [
            (game_id, f95_url, lc_url, exe_path, "")
            for game_id, f95_url, lc_url, exe_path in cast(
                list[tuple[int, object, object, object]],
                conn.execute(
                    "SELECT id, f95_url, lc_url, exe_path FROM games"
                ).fetchall(),
            )
        ]
    links: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for game_id, source, external_id in cast(
        list[tuple[int, object, object]],
        conn.execute("SELECT game_id, source, external_id FROM game_links").fetchall(),
    ):
        links[game_id].append((str(source), str(external_id)))
    for game_id, f95_url, lc_url, exe_path, raw_ownership in games:
        installed = is_installed_path(exe_path)
        ownership = resolve_ownership(raw_ownership, exe_path)
        rank = 0 if ownership == "wishlist" else (2 if installed else 1)
        found.extend(
            (kind, value, game_id, rank)
            for kind, value in _stored_identities(
                f95_url, lc_url, links.get(game_id, ())
            )
        )
    return found


def _stored_identities(
    f95_url: object, lc_url: object, links: Iterable[tuple[str, str]]
) -> list[tuple[str, str]]:
    """What a library game can match in the index: its threads and store links."""
    found: list[tuple[str, str]] = []
    if thread := f95zone.extract_thread_id(f95_url):
        found.append(("f95", thread))
    if thread := lewdcorner.extract_thread_id(lc_url):
        found.append(("lc", thread))
    found.extend(
        _identity(source, value)
        for source, value in links
        if source in MATCHABLE_SOURCES
    )
    return found


def signal_identities(games: Iterable[LibraryGame]) -> list[LibraryIdentity]:
    """The identities of "For you" games, removed ones (negative id) included.

    Removed games rank last: a library game that matches the same card wins.
    """
    return [
        (kind, value, game.id, 0 if game.id > 0 else -1)
        for game in games
        for kind, value in _stored_identities(game.f95_url, game.lc_url, game.links)
    ]


def _library_matches(
    conn: sqlite3.Connection, identities: Iterable[LibraryIdentity]
) -> list[tuple[str, int, int]]:
    """`(group key, game id, state rank)` of each match, the highest rank first."""
    normalized_identities: list[tuple[str, str, int, int]] = []
    for kind, value, game_id, raw_rank in identities:
        # Accept legacy boolean (True -> installed/2, False -> wishlisted/0) as well as int ranks.
        if isinstance(raw_rank, bool):
            rank = 2 if raw_rank else 0
        else:
            rank = int(raw_rank)
        normalized_identities.append((kind, value, game_id, rank))
    threads = {
        (game_id, kind): value
        for kind, value, game_id, _rank in normalized_identities
        if kind in ("f95", "lc")
    }
    _ = conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS library_ids "
        + "(kind TEXT, value TEXT, game_id INTEGER, rank INTEGER)"
    )
    _ = conn.execute("DELETE FROM temp.library_ids")
    _ = conn.executemany(
        "INSERT INTO temp.library_ids VALUES (?, ?, ?, ?)", normalized_identities
    )
    matches: list[tuple[str, int, int]] = []
    for key, game_id, rank, kind, card_f95, card_lc in cast(
        list[tuple[str, int, int, str, int | None, int | None]],
        conn.execute(
            # hidden_ids: a library game stays marked when the site it is
            # linked by is turned off on this device. CROSS JOIN looks each
            # library identity up instead of reading both tables.
            " UNION ".join(
                "SELECT e.key, l.game_id, l.rank, l.kind, g.f95_id, g.lc_id "
                + f"FROM temp.library_ids l CROSS JOIN {table} e "
                + "ON e.kind = l.kind AND e.value = l.value "
                + "CROSS JOIN games g ON g.key = e.key"
                for table in ("entry_ids", "hidden_ids")
            )
            + " ORDER BY 3 DESC, 2, 1"
        ).fetchall(),
    ):
        # The games row holds the group's own threads. entry_ids also holds
        # identities stated in those threads' posts.
        if kind not in ("f95", "lc"):
            local_f95 = threads.get((game_id, "f95"))
            local_lc = threads.get((game_id, "lc"))
            if (card_f95 is not None and local_f95 and str(card_f95) != local_f95) or (
                card_lc is not None and local_lc and str(card_lc) != local_lc
            ):
                continue
        matches.append((key, game_id, rank))
    return matches


def _library_marks(
    conn: sqlite3.Connection, identities: Iterable[LibraryIdentity]
) -> dict[str, LibraryMark]:
    """Group key -> the library game it matches; non-wishlisted installed wins."""
    marks: dict[str, LibraryMark] = {}
    for key, game_id, rank in _library_matches(conn, identities):
        state = (
            "installed" if rank >= 2 else ("in_library" if rank == 1 else "wishlisted")
        )
        _ = marks.setdefault(key, LibraryMark(game_id, state))
    _ = conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS library_keys (key TEXT PRIMARY KEY)"
    )
    _ = conn.execute("DELETE FROM temp.library_keys")
    _ = conn.executemany(
        "INSERT INTO temp.library_keys VALUES (?)", ((key,) for key in marks)
    )
    return marks


def _open(path: str | os.PathLike[str]) -> sqlite3.Connection:
    return sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)


def _card_dict(
    row: Mapping[str, object], marks: Mapping[str, LibraryMark]
) -> dict[str, object]:
    key = str(row["key"])
    sites = _int(row["sites"])
    mark = marks.get(key)
    return {
        **row,
        "sites": [site for site in SITE_ORDER if sites & SITE_BITS[site]],
        "library": {"game_id": mark.game_id, "state": mark.state} if mark else None,
    }


# The `games` column of each site's own listing.
SITE_COLUMNS: dict[str, str] = {
    "f95": "f95_id",
    "lc": "lc_id",
    "dlsite": "dlsite_id",
    "vndb": "vndb_id",
    "ryuugames": "ryuu_id",
    "steam": "steam_id",
    "itch": "itch_id",
    "animesharing": "animesharing_id",
}


def own_listing_ids(card: Mapping[str, object]) -> list[str]:
    """`site:id` of each listing a card shows as its own, in site order.

    `entry_ids` also holds identities that a post only states; those are not
    the card's own.
    """
    return [
        ":".join(_identity(site, str(value)))
        for site, column in SITE_COLUMNS.items()
        if (value := card.get(column)) not in (None, "")
    ]


_NOT_HIDDEN = "key NOT IN (SELECT key FROM temp.hidden_keys)"  # i18n-ignore: SQL


def _fill_hidden_keys(conn: sqlite3.Connection, hidden: HiddenList) -> None:
    """`temp.hidden_keys`: the group key of every game the Hidden list matches.

    The values go through temp tables or one bounded list (the tags of the
    index), never one variable per entry.
    """
    _ = conn.execute(
        "CREATE TEMP TABLE hidden_keys (key TEXT PRIMARY KEY) WITHOUT ROWID"
    )
    if hidden["games"]:
        _ = conn.execute(
            "CREATE TEMP TABLE hidden_listings (kind TEXT, value TEXT, "
            + "PRIMARY KEY (kind, value)) WITHOUT ROWID"
        )
        _ = conn.executemany(
            "INSERT OR IGNORE INTO temp.hidden_listings VALUES (?, ?)",
            (
                _identity(kind, value)
                for game in hidden["games"]
                for kind, _, value in (item.partition(":") for item in game["ids"])
            ),
        )
        own = " ".join(
            f"WHEN '{site}' THEN g.{column}" for site, column in SITE_COLUMNS.items()
        )
        _ = conn.execute(
            "INSERT OR IGNORE INTO temp.hidden_keys "
            + "SELECT e.key FROM temp.hidden_listings h "
            + "CROSS JOIN entry_ids e ON e.kind = h.kind AND e.value = h.value "
            + "CROSS JOIN games g ON g.key = e.key "
            + f"WHERE CAST(CASE h.kind {own} END AS TEXT) = h.value COLLATE NOCASE"
        )
    if hidden["developers"]:
        _fill_hidden_developers(conn, hidden)
        _ = conn.execute(
            "INSERT OR IGNORE INTO temp.hidden_keys "
            + "SELECT d.key FROM temp.hidden_developers h "
            + "CROSS JOIN developers d ON d.dev = h.dev"
        )
    if hidden["tags"]:
        wanted = {tag_key(tag) for tag in hidden["tags"]}
        tags = [
            tag
            for (tag,) in cast(
                list[tuple[str]], conn.execute("SELECT key FROM tags").fetchall()
            )
            if tag in wanted
        ]
        if tags:
            _ = conn.execute(
                "INSERT OR IGNORE INTO temp.hidden_keys "
                + "SELECT key FROM games WHERE tags != '' AND ("
                + " OR ".join("instr(tags, ?)" for _ in tags)
                + ")",
                [f"|{tag}|" for tag in tags],
            )


def _fill_hidden_developers(conn: sqlite3.Connection, hidden: HiddenList) -> None:
    _ = conn.execute(
        "CREATE TEMP TABLE hidden_developers (dev TEXT PRIMARY KEY, name TEXT) "
        + "WITHOUT ROWID"
    )
    _ = conn.executemany(
        "INSERT OR IGNORE INTO temp.hidden_developers VALUES (?, ?)",
        ((developer_key(name), name) for name in hidden["developers"]),
    )


def _hidden_reasons(
    conn: sqlite3.Connection, hidden: HiddenList, cards: Sequence[Mapping[str, object]]
) -> dict[str, list[dict[str, str]]]:
    """The entries that hide each of a page's cards: `{kind, value, label}`.

    `value` is what `unhide_in_discover` takes. Cards need the `tags` column;
    `temp.hidden_developers` must be filled when the list has developers.
    """
    reasons: dict[str, list[dict[str, str]]] = defaultdict(list)
    games = {
        ":".join(_identity(*item.split(":", 1))): game
        for game in hidden["games"]
        for item in game["ids"]
    }
    for card in cards:
        found: list[str] = []
        for listing in own_listing_ids(card):
            game = games.get(listing)
            if game is None or game["ids"][0] in found:
                continue
            found.append(game["ids"][0])
            reasons[str(card["key"])].append(
                {"kind": "game", "value": game["ids"][0], "label": game["title"]}
            )
    if hidden["developers"] and cards:
        for key, name in cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT d.key, h.name FROM temp.hidden_developers h "
                + "CROSS JOIN developers d ON d.dev = h.dev "
                + f"WHERE d.key IN ({', '.join('?' * len(cards))}) ORDER BY h.name",
                [card["key"] for card in cards],
            ).fetchall(),
        ):
            reasons[key].append({"kind": "developer", "value": name, "label": name})
    tags = [(tag_key(tag), tag) for tag in hidden["tags"]]
    for card in cards:
        text = str(card["tags"])
        reasons[str(card["key"])].extend(
            {"kind": "tag", "value": name, "label": name}
            for key, name in tags
            if f"|{key}|" in text
        )
    return reasons


@dataclass(frozen=True, slots=True)
class ThreadMark:
    """What a link to one forum thread shows on a site page."""

    # The library game of the thread's card, as Discover marks it.
    game_id: int | None
    # The Hidden list entries that match the card: `{kind, label}`.
    hidden: list[dict[str, str]]


def thread_marks(
    path: str | os.PathLike[str],
    threads: Iterable[tuple[str, str]],
    identities: Iterable[LibraryIdentity],
    hidden: HiddenList,
) -> dict[tuple[str, str], ThreadMark]:
    """The marks of `("f95" | "lc", thread number)`; threads without one are left out.

    Only a card's own thread counts: `entry_ids` also holds threads that a
    post only mentions.
    """
    wanted = sorted(set(threads))
    if not wanted:
        return {}
    with closing(_open(path)) as conn:
        _ = conn.execute("CREATE TEMP TABLE page_threads (kind TEXT, value TEXT)")
        _ = conn.executemany("INSERT INTO temp.page_threads VALUES (?, ?)", wanted)
        cursor = conn.execute(
            "SELECT DISTINCT t.kind AS thread_kind, t.value AS thread_id, "
            + f"{', '.join(f'g.{column}' for column in SITE_COLUMNS.values())}, "
            + "g.key, g.tags FROM temp.page_threads t "
            + "CROSS JOIN entry_ids e ON e.kind = t.kind AND e.value = t.value "
            + "CROSS JOIN games g ON g.key = e.key "
            + "WHERE CAST(CASE t.kind WHEN 'f95' THEN g.f95_id "
            + "WHEN 'lc' THEN g.lc_id END AS TEXT) = t.value"
        )
        names = [
            str(column[0])
            for column in cast(tuple[tuple[object, ...], ...], cursor.description)
        ]
        rows = [
            dict(zip(names, row, strict=True))
            for row in cast(list[tuple[object, ...]], cursor.fetchall())
        ]
        if not rows:
            return {}
        games: dict[str, int] = {}
        for key, game_id, _rank in _library_matches(conn, identities):
            _ = games.setdefault(key, game_id)
        reasons: dict[str, list[dict[str, str]]] = {}
        if not discover_hidden.is_empty(hidden):
            if hidden["developers"]:
                _fill_hidden_developers(conn, hidden)
            cards = list({str(row["key"]): row for row in rows}.values())
            reasons = _hidden_reasons(conn, hidden, cards)
    marks: dict[tuple[str, str], ThreadMark] = {}
    for row in rows:
        key = str(row["key"])
        mark = ThreadMark(
            games.get(key),
            [
                {"kind": reason["kind"], "label": reason["label"]}
                for reason in reasons.get(key, ())
            ],
        )
        if mark.game_id is not None or mark.hidden:
            marks[str(row["thread_kind"]), str(row["thread_id"])] = mark
    return marks


# --- For you ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ranking:
    """One "For you" order, and the taste that explains its games."""

    keys: tuple[str, ...]
    taste: Taste


# Orders that are kept: the one on the page, and the one before it.
RANKINGS_MAX = 2


@dataclass(frozen=True, slots=True)
class RankingInputs:
    """What an order is made from. Equal inputs give the same order."""

    # The index file: when it was built, and its size.
    index: tuple[int, int]
    games: Sequence[LibraryGame]
    choices: TasteChoices
    # How long ago a game was played counts by the day.
    day: str

    @property
    def removed(self) -> set[str]:
        return {game.removed_uid for game in self.games if game.removed_uid}


class KeptRankings:
    """The last "For you" orders by token, so that pages keep one order.

    An order belongs to one index file. It is also dropped once the history of
    a removed game that it used is gone (Stats turned off, a game forgotten):
    its titles must not show any more.
    """

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._kept: OrderedDict[str, tuple[RankingInputs, Ranking]] = OrderedDict()

    def find(self, token: object, now: RankingInputs) -> tuple[str, Ranking] | None:
        """The order of a token, whatever changed in the library since; for an
        unknown token the order that the present inputs already gave."""
        removed = now.removed
        with self._lock:
            for key, (inputs, _) in list(self._kept.items()):
                if inputs.index != now.index or not inputs.removed <= removed:
                    del self._kept[key]
            if isinstance(token, str) and token in self._kept:
                return token, self._kept[token][1]
            return next(
                (
                    (key, ranking)
                    for key, (inputs, ranking) in self._kept.items()
                    if inputs == now
                ),
                None,
            )

    def add(self, inputs: RankingInputs, ranking: Ranking) -> str:
        token = secrets.token_hex(8)
        with self._lock:
            self._kept[token] = (inputs, ranking)
            while len(self._kept) > RANKINGS_MAX:
                _ = self._kept.popitem(last=False)
        return token


def _fill_wanted_keys(conn: sqlite3.Connection, keys: Iterable[str]) -> None:
    _ = conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS wanted_keys (key TEXT PRIMARY KEY) "
        + "WITHOUT ROWID"
    )
    _ = conn.execute("DELETE FROM temp.wanted_keys")
    _ = conn.executemany(
        "INSERT OR IGNORE INTO temp.wanted_keys VALUES (?)", ((key,) for key in keys)
    )


def _developers_of(
    conn: sqlite3.Connection, keys: Iterable[str]
) -> dict[str, list[str]]:
    """Every developer key of some game groups.

    One pass over the table, which has no index by game: never call it per game.
    """
    _fill_wanted_keys(conn, keys)
    found: dict[str, list[str]] = {}
    for key, dev in cast(
        list[tuple[str, str]],
        conn.execute(
            "SELECT key, dev FROM developers "
            + "WHERE key IN (SELECT key FROM temp.wanted_keys)"
        ).fetchall(),
    ):
        found.setdefault(key, []).append(dev)
    return found


def _ranking_developers(
    conn: sqlite3.Connection, keys: Collection[str]
) -> dict[str, list[str]]:
    """The developers that can move one of the games `keys` in a ranking: those
    in `temp.known_developers`, and those with too many games in it.

    The games of a developer come as one text: 100,000 rows would take longer.
    """
    most = recommendations.DEVELOPER_GAMES
    found: dict[str, list[str]] = {}
    for dev, known, joined in cast(
        Iterable[tuple[str, int, str | None]],
        conn.execute(
            "SELECT r.dev, r.known, (SELECT group_concat(key, char(10)) "
            + "FROM developers d WHERE d.dev = r.dev) "
            + "FROM (SELECT dev, MAX(known) AS known FROM ("
            + "SELECT dev, 1 AS known FROM temp.known_developers UNION ALL "
            + "SELECT dev, 0 FROM developer_names WHERE count > ?"
            + ") GROUP BY dev) r",
            (most,),
        ),
    ):
        games = [key for key in (joined or "").split("\n") if key in keys]
        if known or len(games) > most:
            for key in games:
                found.setdefault(key, []).append(dev)
    return found


def _tags_of(conn: sqlite3.Connection, keys: Iterable[str]) -> dict[str, list[str]]:
    _fill_wanted_keys(conn, keys)
    return {
        key: [tag for tag in tags.split("|") if tag]
        for key, tags in cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT g.key, g.tags FROM temp.wanted_keys w "
                + "CROSS JOIN games g ON g.key = w.key"
            ).fetchall(),
        )
    }


def _known_games(
    conn: sqlite3.Connection,
    games: Sequence[LibraryGame],
    cards: Mapping[int, Sequence[str]],
    tags: Collection[str],
) -> list[KnownGame]:
    """The games with the tag and developer keys that the index knows.

    The library's own tags come first: the user can correct them. A game
    without one the catalog knows takes those of the card it matches
    (`cards`: game id -> group keys). The same goes for a missing developer.
    """
    own_tags = {
        game.id: {
            key for name in game.tags.split(",") if (key := tag_key(name)) in tags
        }
        for game in games
    }
    own_developer = {game.id: developer_key(game.developer) for game in games}
    card_tags = _tags_of(
        conn, (key for id, keys in cards.items() if not own_tags[id] for key in keys)
    )
    no_developer = {
        key for id, keys in cards.items() if not own_developer[id] for key in keys
    }
    card_developers = _developers_of(conn, no_developer) if no_developer else {}
    known: list[KnownGame] = []
    for game in games:
        of_card = cards.get(game.id, ())
        known.append(
            KnownGame(
                game,
                own_tags[game.id]
                or {tag for key in of_card for tag in card_tags.get(key, ())},
                [own_developer[game.id]]
                if own_developer[game.id]
                else sorted(
                    {dev for key in of_card for dev in card_developers.get(key, ())}
                ),
            )
        )
    return known


def _taste(
    conn: sqlite3.Connection,
    games: Sequence[LibraryGame],
    choices: TasteChoices,
    tagged_games: int,
    now: datetime,
) -> tuple[Taste, set[str]]:
    """The taste, and the group keys of the user's own games."""
    counts = dict(
        cast(
            list[tuple[str, int]],
            conn.execute("SELECT key, count FROM tags").fetchall(),
        )
    )
    cards: dict[int, list[str]] = defaultdict(list)
    for key, game_id, _rank in _library_matches(conn, signal_identities(games)):
        cards[game_id].append(key)
    taste = recommendations.build_taste(
        _known_games(conn, games, cards, counts),
        counts,
        tagged_games,
        now=now,
        boost=discover_taste.keys(choices["boost"]),
        ignore=discover_taste.keys(choices["ignore"]),
    )
    return taste, {key for keys in cards.values() for key in keys}


def rank_for_you(
    path: str | os.PathLike[str],
    games: Sequence[LibraryGame],
    choices: TasteChoices,
    now: datetime | None = None,
) -> Ranking:
    """The order of all games that fit the user's games, for `search()`."""
    with closing(_open(path)) as conn:
        rows = cast(
            list[CatalogRow],
            conn.execute(
                "SELECT key, sort_title, tags, score FROM games WHERE tags != ''"
            ).fetchall(),
        )
        taste, owned = _taste(conn, games, choices, len(rows), now or datetime.now(UTC))
        keys: list[str] = []
        if taste.enough:
            # Games without tags count only by a developer the user knows.
            _ = conn.execute("CREATE TEMP TABLE known_developers (dev TEXT)")
            _ = conn.executemany(
                "INSERT INTO temp.known_developers VALUES (?)",
                ((dev,) for dev in taste.developers),
            )
            rows.extend(
                cast(
                    list[CatalogRow],
                    conn.execute(
                        "SELECT key, sort_title, tags, score FROM games "
                        + "WHERE tags = '' AND key IN (SELECT d.key "
                        + "FROM temp.known_developers k "
                        + "CROSS JOIN developers d ON d.dev = k.dev)"
                    ).fetchall(),
                )
            )
            developers = _ranking_developers(conn, {row[0] for row in rows})
            keys = recommendations.rank(taste, rows, developers, owned)
    return Ranking(tuple(keys), taste)


def _for_you_rows(
    conn: sqlite3.Connection,
    ranking: Ranking | None,
    where: str,
    args: Sequence[object],
    query: DiscoverQuery,
) -> tuple[list[dict[str, object]], int]:
    """One page, and how many of its first rows are ranked games."""
    _ = conn.execute("CREATE TEMP TABLE for_you (place INTEGER PRIMARY KEY, game TEXT)")
    if ranking:
        _ = conn.executemany(
            "INSERT INTO temp.for_you VALUES (?, ?)", enumerate(ranking.keys)
        )
    ranked = f"FROM temp.for_you CROSS JOIN games ON key = game{where}"
    rows = _rows_with_args(
        conn,
        f"SELECT {_CARD_COLUMNS}, tags {ranked} ORDER BY place LIMIT ? OFFSET ?",
        [*args, query.limit, query.offset],
    )
    fitting = len(rows)
    if fitting < query.limit:
        # The page goes past the ranked games.
        before = cast(
            tuple[int], conn.execute(f"SELECT COUNT(*) {ranked}", args).fetchone()
        )[0]
        rest = (" AND " if where else " WHERE ") + (  # i18n-ignore: SQL
            "key NOT IN (SELECT game FROM temp.for_you)"
        )
        rows += _rows_with_args(
            conn,
            f"SELECT {_CARD_COLUMNS}, tags FROM games{where}{rest} "
            + f"ORDER BY {SORTS[FOR_YOU]} LIMIT ? OFFSET ?",
            [*args, query.limit - fitting, max(0, query.offset - before)],
        )
    return rows, fitting


def _for_you_reasons(
    conn: sqlite3.Connection, taste: Taste, cards: Sequence[Mapping[str, object]]
) -> dict[str, dict[str, object]]:
    """Why each of these ranked cards is there: `{kind, title, tags}`."""
    if not cards:
        return {}
    names = _tag_names(conn)
    developers = _developers_of(conn, (str(card["key"]) for card in cards))
    reasons: dict[str, dict[str, object]] = {}
    for card in cards:
        key = str(card["key"])
        why = recommendations.reason(taste, str(card["tags"]), developers.get(key, ()))
        if why:
            reasons[key] = {
                "kind": why.kind,
                "title": why.title,
                "tags": [names.get(tag, tag) for tag in why.tags],
            }
    return reasons


def _tag_names(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(
        cast(
            list[tuple[str, str]],
            conn.execute("SELECT key, name FROM tags").fetchall(),
        )
    )


TASTE_TAGS = 40


def taste_overview(
    path: str | os.PathLike[str],
    games: Sequence[LibraryGame],
    choices: TasteChoices,
    hidden: HiddenList,
    now: datetime | None = None,
) -> dict[str, object]:
    """What the taste window shows: `{tags, games, enough}`.

    `tags` holds `{key, name, strength}`: the strongest first, at most
    `TASTE_TAGS`, then every other tag that the user changed. Tags of the
    Hidden list are not in it.
    """
    with closing(_open(path)) as conn:
        tagged = cast(
            tuple[int],
            conn.execute("SELECT COUNT(*) FROM games WHERE tags != ''").fetchone(),
        )[0]
        taste, _ = _taste(conn, games, choices, tagged, now or datetime.now(UTC))
        names = _tag_names(conn)
    left_out = {tag_key(tag) for tag in hidden["tags"]}
    strengths = [
        item for item in recommendations.strengths(taste) if item[0] not in left_out
    ]
    changed = {tag_key(tag): tag for tag in (*choices["boost"], *choices["ignore"])}
    shown = dict(strengths[:TASTE_TAGS])
    known = dict(strengths)
    for key in changed:
        if key not in left_out:
            _ = shown.setdefault(key, known.get(key, 0.0))
    return {
        "tags": [
            {
                "key": key,
                "name": names.get(key) or changed.get(key, key),
                "strength": round(strength, 3),
            }
            for key, strength in shown.items()
        ],
        "games": taste.games,
        "enough": taste.enough,
    }


def search(
    path: str | os.PathLike[str],
    query: DiscoverQuery,
    identities: Iterable[LibraryIdentity] = (),
    *,
    prioritize_title: bool = False,
    hidden: HiddenList | None = None,
    ranking: Ranking | None = None,
) -> dict[str, object]:
    """One page of games: `{games, total, hidden_total, next_offset}`.

    `next_offset` is None at the end. `hidden` is the Hidden list: `total`
    leaves its games out and `hidden_total` counts them. With
    `query.show_hidden` they are in the page and in `total`, and each has the
    reasons in `hidden`.

    The sort `for_you` follows `ranking`, always leaves out the games of
    `identities`, and gives each ranked card its `reason`. Without a ranking
    the highest rated games come first.
    """
    for_you = query.sort == FOR_YOU
    if for_you:
        query = replace(query, hide_library=True)
    hiding = hidden is not None and not discover_hidden.is_empty(hidden)
    with closing(_open(path)) as conn:
        marks = _library_marks(conn, identities)
        where, args = _where(query)
        total, hidden_total = 0, 0
        if hidden is not None and hiding:
            _fill_hidden_keys(conn, hidden)
            total, hidden_total = cast(
                tuple[int, int],
                conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(key IN "
                    + f"(SELECT key FROM temp.hidden_keys)), 0) FROM games{where}",
                    args,
                ).fetchone(),
            )
            if not query.show_hidden:
                total -= hidden_total
                where += (" AND " if where else " WHERE ") + _NOT_HIDDEN
        else:
            total = cast(
                tuple[int],
                conn.execute(f"SELECT COUNT(*) FROM games{where}", args).fetchone(),
            )[0]
        order = SORTS[query.sort]
        if prioritize_title:
            # Apply Add game's exact and prefix priority before the page limit.
            needle = normalize_text(query.search)
            order = (
                "sort_title = ? DESC, instr(sort_title, ?) = 1 DESC, " + order
            )  # i18n-ignore: SQL
            args.extend((needle, needle))
        fits: dict[str, dict[str, object]] = {}
        if for_you:
            rows, fitting = _for_you_rows(conn, ranking, where, args, query)
            if ranking:
                fits = _for_you_reasons(conn, ranking.taste, rows[:fitting])
        else:
            rows = _rows_with_args(
                conn,
                f"SELECT {_CARD_COLUMNS}, tags FROM games{where} ORDER BY {order} "
                + "LIMIT ? OFFSET ?",
                [*args, query.limit, query.offset],
            )
        reasons = (
            _hidden_reasons(conn, hidden, rows)
            if hidden is not None and hiding and query.show_hidden
            else {}
        )
    end = query.offset + len(rows)
    games: list[dict[str, object]] = []
    for row in rows:
        del row["tags"]
        card = _card_dict(row, marks)
        if why := reasons.get(str(row["key"])):
            card["hidden"] = why
        if fit := fits.get(str(row["key"])):
            card["reason"] = fit
        games.append(card)
    return {
        "games": games,
        "total": total,
        "hidden_total": hidden_total,
        "next_offset": end if end < total else None,
    }


def hidden_match_count(path: str | os.PathLike[str], hidden: HiddenList) -> int:
    """How many catalog games a Hidden list matches."""
    with closing(_open(path)) as conn:
        _fill_hidden_keys(conn, hidden)
        return cast(
            tuple[int], conn.execute("SELECT COUNT(*) FROM temp.hidden_keys").fetchone()
        )[0]


def has_new_games(path: str | os.PathLike[str], after: str) -> bool:
    """Whether the catalog added a game after a time. A new listing of an older
    game makes the index's date newer, but no game new."""
    with closing(_open(path)) as conn:
        found = conn.execute("SELECT 1 FROM games WHERE added_at > ? LIMIT 1", (after,))
        return bool(found.fetchall())


def new_game_count(
    path: str | os.PathLike[str], after: str, until: str, hidden: HiddenList
) -> int:
    """How many games were added after one time and up to another, without
    those of the Hidden list."""
    with closing(_open(path)) as conn:
        _fill_hidden_keys(conn, hidden)
        return cast(
            tuple[int],
            conn.execute(
                "SELECT COUNT(*) FROM games WHERE added_at > ? AND added_at <= ? "
                + f"AND {_NOT_HIDDEN}",
                (after, until),
            ).fetchone(),
        )[0]


DEVELOPER_RESULTS = 50


def search_developers(
    path: str | os.PathLike[str], text: str
) -> list[dict[str, object]]:
    """Catalog developers whose name holds every word: `{name, count}`.

    Names that start with the text come first, then the most games.
    """
    needle = developer_key(text)
    if not needle:
        return []
    words = needle.split()
    with closing(_open(path)) as conn:
        return _rows_with_args(
            conn,
            "SELECT name, count FROM developer_names WHERE "
            + " AND ".join("dev LIKE ? ESCAPE '\\'" for _ in words)  # i18n-ignore: SQL
            + " ORDER BY dev = ? DESC, instr(dev, ?) = 1 DESC, count DESC, dev LIMIT ?",
            [*map(_like, words), needle, needle, DEVELOPER_RESULTS],
        )


def _rows_with_args(
    conn: sqlite3.Connection, query: str, args: Iterable[object]
) -> list[dict[str, object]]:
    cursor = conn.execute(query, list(args))
    names = [
        str(column[0]) for column in cast(list[tuple[object, ...]], cursor.description)
    ]
    return [
        dict(zip(names, row, strict=True))
        for row in cast(list[tuple[object, ...]], cursor.fetchall())
    ]


def game_card(
    path: str | os.PathLike[str],
    key: str,
    identities: Iterable[LibraryIdentity] = (),
    *,
    hidden: HiddenList | None = None,
) -> dict[str, object] | None:
    """One game's card fields with its tag names and entry IDs, or None when the key is unknown.

    With the Hidden list, a card it matches has the reasons in `hidden`.
    """
    with closing(_open(path)) as conn:
        marks = _library_marks(conn, identities)
        rows = _rows_with_args(
            conn, f"SELECT {_CARD_COLUMNS}, tags FROM games WHERE key = ?", [key]
        )
        if not rows:
            return None
        tags = [tag for tag in str(rows[0]["tags"]).split("|") if tag]
        names = dict(
            cast(
                list[tuple[str, str]],
                conn.execute(
                    f"SELECT key, name FROM tags WHERE key IN ({', '.join('?' * len(tags))})",
                    tags,
                ).fetchall(),
            )
        )
        ids = cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT kind, value FROM entry_ids WHERE key = ? ORDER BY kind, value",
                (key,),
            ).fetchall(),
        )
        reasons: list[dict[str, str]] = []
        if hidden is not None and not discover_hidden.is_empty(hidden):
            if hidden["developers"]:
                _fill_hidden_developers(conn, hidden)
            reasons = _hidden_reasons(conn, hidden, rows).get(key, [])
    card = _card_dict(rows[0], marks)
    if reasons:
        card["hidden"] = reasons
    card["tags"] = [names.get(tag, tag) for tag in tags]
    card["entry_ids"] = [{"kind": kind, "value": value} for kind, value in ids]
    return card


def filters(path: str | os.PathLike[str]) -> dict[str, object]:
    """The filter choices: tags, engines, statuses and languages with game
    counts, and how many games have no known language."""
    with closing(_open(path)) as conn:
        tags = cast(
            list[tuple[str, str, int]],
            conn.execute(
                "SELECT key, name, count FROM tags ORDER BY name, key"
            ).fetchall(),
        )
        engines = cast(
            list[tuple[str, int]],
            conn.execute(
                "SELECT engine, COUNT(*) FROM games WHERE engine != '' "
                + "GROUP BY engine ORDER BY engine COLLATE NOCASE"
            ).fetchall(),
        )
        statuses = dict(
            cast(
                list[tuple[str, int]],
                conn.execute(
                    "SELECT status, COUNT(*) FROM games WHERE status != '' GROUP BY status"
                ).fetchall(),
            )
        )
        languages = cast(
            list[tuple[str, int]],
            conn.execute(
                "SELECT name, count FROM languages ORDER BY count DESC, name"
            ).fetchall(),
        )
        unknown_language = cast(
            tuple[int],
            conn.execute("SELECT COUNT(*) FROM games WHERE languages = ''").fetchone(),
        )[0]
    return {
        "tags": [
            {"key": key, "name": name, "count": count} for key, name, count in tags
        ],
        "engines": [{"name": name, "count": count} for name, count in engines],
        "statuses": [
            {"key": status, "count": statuses.get(status, 0)} for status in STATUSES
        ],
        "languages": [{"name": name, "count": count} for name, count in languages],
        "unknown_language_count": unknown_language,
    }


# --- Preview details ---------------------------------------------------------

SITE_NAMES = {
    "f95": "F95Zone",
    "lc": "LewdCorner",
    "dlsite": "DLsite",
    "vndb": "VNDB",
    "ryuugames": "Ryuugames",
    "steam": "Steam",
    "itch": "itch.io",
    "animesharing": "Anime-Sharing",
}
_ENTRY_TABLES: dict[str, tuple[str, str]] = {
    "f95": ("f95_threads", "thread_id"),
    "lc": ("lc_threads", "thread_id"),
    "dlsite": ("dlsite_works", "product_id"),
    "vndb": ("vndb_vns", "vn_id"),
    "ryuugames": ("ryuu_posts", "post_id"),
    "steam": ("steam_apps", "app_id"),
    "itch": ("itch_games", "id"),
    "animesharing": ("animesharing_threads", "thread_id"),
}
# Entry keys that hold text, not a number.
_TEXT_KEYS = ("product_id", "vn_id", "id")


def _one(
    conn: sqlite3.Connection, query: str, args: Iterable[object]
) -> dict[str, object]:
    rows = _rows_with_args(conn, query, args)
    return rows[0] if rows else {}


def _https_url(value: object) -> str:
    text = str(value or "").strip()
    try:
        scheme = urlsplit(text).scheme
    except ValueError:
        return ""
    return text if scheme in ("http", "https") else ""


def entry_details(
    catalog_path: str | os.PathLike[str],
    card: Mapping[str, object],
    *,
    lc_plus: bool = False,
    field_orders: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, object]:
    """Preview details of a group's entries, read from the catalog.

    The overview, original title and language follow the global field orders
    (`field_orders`, read from the setting when not given).

    `entries` lists each entry in site order with its page URL; the overview
    comes from the F95 thread, else the LC thread. Values the catalog lacks
    are left out.
    """
    ids: dict[str, str] = {}
    for site, column in SITE_COLUMNS.items():
        value = card.get(column)
        if value not in (None, ""):
            ids[site] = str(value)
    details: dict[str, object] = {}
    entries: list[dict[str, object]] = []
    with closing(_open(catalog_path)) as conn:
        tables = _tables(conn)
        for site in SITE_ORDER:
            if site not in ids or _ENTRY_TABLES[site][0] not in tables:
                continue
            table, key = _ENTRY_TABLES[site]
            identity: object = ids[site] if key in _TEXT_KEYS else int(ids[site])
            row = _one(
                conn,
                f"SELECT title, url{', tier' if site == 'lc' else ''} FROM {table} WHERE {key} = ?",
                [identity],
            )
            if not row:
                continue
            entry: dict[str, object] = {
                "site": site,
                "name": SITE_NAMES[site],
                "id": ids[site],
                "title": str(row.get("title") or ""),
                "url": _https_url(row.get("url")),
            }
            if site == "lc":
                entry["tier"] = str(row.get("tier") or "")
            entries.append(entry)
        f95: dict[str, object] = {}
        if "f95" in ids and "f95_thread_details" in tables:
            columns = _columns(conn, "f95_thread_details")
            fields = ", ".join(
                _optional(columns, "d", name)
                for name in (
                    "overview",
                    "original_title",
                    "aliases",
                    "languages",
                    "language",
                )
            )
            f95 = _one(
                conn,
                f"SELECT {fields} FROM f95_thread_details d WHERE d.thread_id = ? AND d.status = 'ok'",
                [int(ids["f95"])],
            )
        lc: dict[str, object] = {}
        premium = any(
            str(entry.get("tier") or "").casefold() == "premium" for entry in entries
        )
        if "lc" in ids and "lc_thread_details" in tables and (lc_plus or not premium):
            lc = _one(
                conn,
                "SELECT overview, languages, language, release_text FROM lc_thread_details "
                + "WHERE thread_id = ? AND status = 'ok'",
                [int(ids["lc"])],
            )
        dlsite: dict[str, object] = {}
        if "dlsite" in ids and "dlsite_works" in tables:
            columns = _columns(conn, "dlsite_works")
            dlsite = _one(
                conn,
                f"SELECT w.genres, {_optional(columns, 'w', 'genres_en')} FROM dlsite_works w "
                + "WHERE w.product_id = ?",
                [ids["dlsite"]],
            )
    from core.sources.selection import Candidate, SelectionInputs, select_fields

    descriptions = select_fields(
        SelectionInputs(
            [
                Candidate(site, ids[site], data)
                for site, data in (("f95", f95), ("lc", lc))
                if data
            ],
            field_orders=read_field_orders() if field_orders is None else field_orders,
            fields=("overview", "original_title", "language"),
        )
    )
    for name in ("overview", "original_title"):
        if descriptions[name].has_candidate:
            details[name] = descriptions[name].value
    aliases = _strings(f95.get("aliases"))
    if aliases:
        details["aliases"] = aliases
    languages = _strings(f95.get("languages")) or _strings(lc.get("languages"))
    if not languages:
        single = descriptions["language"].value
        languages = [single] if single else []
    if languages:
        details["languages"] = languages
    genres = _strings(dlsite.get("genres_en")) or _strings(dlsite.get("genres"))
    if genres:
        details["dlsite_genres"] = genres
    details["entries"] = entries
    return details
