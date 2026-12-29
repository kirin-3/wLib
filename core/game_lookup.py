# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve exact page identities using the installed, read-only catalog."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast
from urllib.parse import urlsplit, urlunsplit

if TYPE_CHECKING:
    from core.catalog_packages import GalleryReference
    from core.sources.base import SourceValues

from core import database, f95zone, lewdcorner
from core.catalog import CATALOG_FILE, CATALOG_OPTIONAL_SETTING
from core.catalog_format import (
    GALLERY_ART_ROLES,
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLE_SCREENSHOT_MATURE,
    GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
    VNDB_CONTENT_UNCLASSIFIED,
    vndb_image_content,
    ryuu_cover_allowed,
    LISTING_PREVIEW_COLUMNS,
    LISTING_PREVIEWS_TABLE,
    LISTING_RELATION_COLUMNS,
    LISTING_RELATIONS_TABLE,
    META_BUILT_AT,
    PREVIEW_VARIANTS,
    RELATION_ALTERNATIVE,
    RELATION_AMBIGUOUS,
    preview_url_allowed,
)
from core.store_links import StoreLink, link_from_id, parse_store_link
from core.tag_keys import tag_key


# One local operation can make many related lookups. Share the read-only
# handle only until that operation finishes, never between requests.
_readers: ContextVar[dict[Path, sqlite3.Connection] | None] = ContextVar(
    "catalog_readers", default=None
)


@contextmanager
def catalog_read_batch() -> Generator[None]:
    readers: dict[Path, sqlite3.Connection] = {}
    token = _readers.set(readers)
    try:
        yield
    finally:
        _readers.reset(token)
        for conn in readers.values():
            conn.close()


@contextmanager
def _catalog_reader(path: Path) -> Generator[sqlite3.Connection]:
    readers = _readers.get()
    if readers is None:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            yield conn
        return
    conn = readers.get(path)
    if conn is None:
        conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        readers[path] = conn
    previous = conn.row_factory
    conn.row_factory = None
    try:
        yield conn
    finally:
        conn.row_factory = previous


class PageResolution(TypedDict):
    ids: list[StoreLink]
    # The IDs the page supplied or states itself (no catalog link expansion).
    page_ids: list[StoreLink]
    catalog_entry: dict[str, object]
    matches: list[int]
    attach_lc_available: bool


# SQLite binds Python ints only up to a signed 64-bit value.
_MAX_SQLITE_INT = 2**63 - 1
_MIN_SQLITE_INT = -(2**63)


def _sqlite_ids(values: Sequence[str]) -> list[int]:
    """The decimal IDs that SQLite can bind, sorted; others are skipped."""
    ids: set[int] = set()
    for value in values:
        if not value.isdecimal():
            continue
        try:
            number = int(value)
        except ValueError:
            continue
        if number <= _MAX_SQLITE_INT:
            ids.add(number)
    return sorted(ids)


def _bindable_ids(values: Sequence[int]) -> list[int]:
    """The distinct IDs that SQLite can bind, sorted; others are skipped."""
    return sorted(
        {
            number
            for number in (int(value) for value in values)
            if _MIN_SQLITE_INT <= number <= _MAX_SQLITE_INT
        }
    )


def _strings(value: object) -> list[str]:
    try:
        items = cast(object, json.loads(str(value or "[]")))
    except ValueError:
        return []
    return (
        [item for item in cast(list[object], items) if isinstance(item, str)]
        if isinstance(items, list)
        else []
    )


def _version(value: object) -> str:
    # Some Ryuugames titles end in "(VJ01002857)", which the catalog builder
    # stores as a "V…" version. A DLsite product code is never a version.
    text = str(value or "").strip()
    return "" if re.fullmatch(r"(?:RJ|VJ|BJ)\d+", text, re.I) else text


_CATALOG_TABLES = {
    "dlsite": ("dlsite_works", "product_id"),
    "vndb": ("vndb_vns", "vn_id"),
    "ryuugames": ("ryuu_posts", "post_id"),
}


def _current(conn: sqlite3.Connection, source: str, identity: str) -> bool:
    """False only for an ID whose catalog row is marked removed."""
    if source not in _CATALOG_TABLES:
        return True
    table, key = _CATALOG_TABLES[source]
    return (
        conn.execute(
            f"SELECT 1 FROM {table} WHERE {key} = ? AND removed_at IS NOT NULL",
            (identity,),
        ).fetchone()
        is None
    )


def _catalog_page(
    url: str, page: StoreLink | None, supplied: list[StoreLink]
) -> tuple[dict[str, object], list[StoreLink], list[StoreLink]]:
    """The page's catalog entry, all its IDs, and the IDs the page itself states.

    The stated IDs are the page's own link and the IDs its post names (a
    Ryuugames post's DLsite, Steam and VNDB IDs). The catalog's `links`
    expansion adds the rest: duplicate evidence and suggestions, never IDs the
    page supplied.
    """
    if database.get_setting("catalog_enabled") == "0":
        return {}, [], []
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    entry: dict[str, object] = {}
    extra: list[StoreLink] = []
    stated: list[StoreLink] = []
    try:
        with _catalog_reader(path) as conn:
            conn.row_factory = sqlite3.Row
            # WordPress permalinks do not contain the post ID. Use the ID the
            # live page read from its DOM; a permalink can be reused by a newer
            # post, so its stored URL is only the fallback.
            if page is None and "ryuugames.com" in url:
                page = next(
                    (link for link in supplied if link["source"] == "ryuugames"),
                    None,
                )
                if page is None:
                    row = cast(
                        sqlite3.Row | None,
                        conn.execute(
                            "SELECT post_id FROM ryuu_posts WHERE rtrim(url, '/') = ? AND removed_at IS NULL",
                            (url.split("#")[0].split("?")[0].rstrip("/"),),
                        ).fetchone(),
                    )
                    if row is not None:
                        page = link_from_id("ryuugames", str(cast(object, row[0])))
            if page is None:
                return {}, [], []
            extra.append(page)
            source, identity = page["source"], page["id"]
            tables = _CATALOG_TABLES
            # Removed catalog rows keep their identity for a live page, but
            # their stale links must not resolve games any more.
            expand_links = True
            if source in tables:
                table, key = tables[source]
                row = cast(
                    sqlite3.Row | None,
                    conn.execute(
                        f"SELECT * FROM {table} WHERE {key} = ? AND removed_at IS NULL",
                        (identity,),
                    ).fetchone(),
                )
                expand_links = row is not None
                if row is not None:
                    data = {str(key): cast(object, row[key]) for key in row.keys()}
                    if source == "dlsite":
                        jp_title = str(data.get("title") or "")
                        title_en = str(data.get("title_en") or "").strip()
                        circle_en = str(data.get("circle_en") or "").strip()
                        genres = _strings(data.get("genres_en")) or _strings(
                            data.get("genres")
                        )
                        entry = {
                            "title": title_en or jp_title,
                            "original_title": jp_title if title_en else "",
                            "developer": circle_en or data.get("circle") or "",
                            "coverImage": data.get("cover_url") or "",
                            "tags": ", ".join(genres),
                            "version": _version(data.get("version")),
                        }
                    else:
                        entry = {
                            "title": data.get("title") or "",
                            "developer": data.get("circle")
                            or data.get("developer")
                            or ", ".join(_strings(data.get("developers"))),
                            "coverImage": data.get("cover_url") or "",
                            "tags": ", ".join(
                                _strings(data.get("genres") or data.get("tags"))
                            ),
                            "version": _version(data.get("version")),
                        }
                    if source == "ryuugames":
                        for id_field, target in (
                            ("rj_codes", "dlsite"),
                            ("steam_ids", "steam"),
                            ("vndb_ids", "vndb"),
                        ):
                            for value in _strings(data.get(id_field)):
                                # A live post can still name a removed row.
                                if (link := link_from_id(target, value)) and _current(
                                    conn, target, value
                                ):
                                    extra.append(link)
            elif source == "steam":
                # A Steam store page: the catalog's `steam_apps` row, when the
                # snapshot has one, fills the Add dialog (else the page values).
                entry = _steam_page_entry(conn, path, identity)
            stated = list(extra)
            # Only expand the page's own ID. IDs discovered here are never
            # recursively expanded, even when several releases share a VN.
            if expand_links:
                rows = cast(
                    list[tuple[str, str]],
                    conn.execute(
                        "SELECT src_b, id_b FROM links WHERE src_a = ? AND id_a = ? UNION SELECT src_a, id_a FROM links WHERE src_b = ? AND id_b = ?",
                        (source, identity, source, identity),
                    ).fetchall(),
                )
                # Several Anime-Sharing threads can name one work; only the
                # thread the builder placed in a group is the game's thread.
                placed_threads = _placed_animesharing_ids(
                    conn,
                    _sqlite_ids(
                        [value for target, value in rows if target == "animesharing"]
                    ),
                )
                for target, value in rows:
                    if target == "animesharing" and (
                        not str(value).isdecimal() or int(value) not in placed_threads
                    ):
                        continue
                    # Older snapshots also hold links to removed rows.
                    if (link := link_from_id(target, value)) and _current(
                        conn, target, value
                    ):
                        extra.append(link)
    except (sqlite3.Error, OSError, ValueError):
        return {}, [], []
    return entry, extra, stated


def _steam_page_entry(
    conn: sqlite3.Connection, path: Path, app_id: str
) -> dict[str, object]:
    """The Add dialog values of a Steam app from `steam_apps`, or {}."""
    values = _later_site_values(
        conn, "steam", [app_id], _catalog_tables(conn), catalog_tag_names(path), ""
    ).get(app_id.strip())
    if not values:
        return {}
    tags = values.get("tags")
    return {
        "title": values.get("title") or "",
        "developer": values.get("developer") or "",
        "coverImage": values.get("cover_image_path") or "",
        "tags": ", ".join(tags) if isinstance(tags, list) else "",
        "version": "",
    }


# Normalize link orientation, deduplicate rows, and reject ambiguity at either end.
_LC_PARTNERS_SQL = """
WITH pairs(f95_id, lc_id) AS (
    SELECT id_b, id_a FROM links WHERE src_a = 'lc' AND src_b = 'f95' AND origin = 'title'
    UNION
    SELECT id_a, id_b FROM links WHERE src_a = 'f95' AND src_b = 'lc' AND origin = 'title'
), counted AS (
    SELECT *, count(*) OVER (PARTITION BY f95_id) AS f95_count,
              count(*) OVER (PARTITION BY lc_id) AS lc_count
    FROM pairs
)
SELECT counted.f95_id, counted.lc_id, lc.tier
FROM counted
JOIN f95_threads f95 ON f95.thread_id = counted.f95_id AND f95.removed_at IS NULL
JOIN lc_threads lc ON lc.thread_id = counted.lc_id AND lc.removed_at IS NULL
WHERE f95_count = 1 AND lc_count = 1
"""


def lc_partners() -> list[tuple[str, str, str]]:
    """Read all strict (F95 ID, LC ID, tier) partners in one catalog pass."""
    if database.get_setting("catalog_enabled") == "0":
        return []
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    try:
        with _catalog_reader(path) as conn:
            return cast(
                list[tuple[str, str, str]], conn.execute(_LC_PARTNERS_SQL).fetchall()
            )
    except (sqlite3.Error, OSError, ValueError):
        return []


def catalog_installed() -> bool:
    """True when the catalog is on and its file holds LC threads."""
    if database.get_setting("catalog_enabled") == "0":
        return False
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return False
    try:
        with _catalog_reader(path) as conn:
            return (
                conn.execute("SELECT 1 FROM lc_threads LIMIT 1").fetchone() is not None
            )
    except (sqlite3.Error, OSError, ValueError):
        return False


def catalog_readable() -> bool:
    """True when the catalog is on and its file opens with game groups."""
    if database.get_setting("catalog_enabled") == "0":
        return False
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return False
    try:
        with _catalog_reader(path) as conn:
            _ = cast(
                object, conn.execute("SELECT 1 FROM game_groups LIMIT 1").fetchone()
            )
            return True
    except (sqlite3.Error, OSError, ValueError):
        return False


def premium_lc_threads(limit: int = 3) -> list[str]:
    """LC threads the catalog marks Premium, newest update first, for LC Plus detection.

    Rows the builder read from LC's Plus listings come first. Rows imported
    from elsewhere (`origin = 'import'`) only fill the rest: their tier may be
    out of date, which can give "unknown" but never a false Plus, because the
    page itself must show a Plus forum.
    """
    if limit <= 0 or database.get_setting("catalog_enabled") == "0":
        return []
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    try:
        with _catalog_reader(path) as conn:
            rows = cast(
                list[tuple[object]],
                conn.execute(
                    "SELECT thread_id FROM lc_threads WHERE removed_at IS NULL AND lower(tier) = 'premium' "
                    + "ORDER BY COALESCE(origin, '') = 'import', "
                    + "COALESCE(ts, 0) DESC, COALESCE(updated_at, '') DESC, thread_id DESC LIMIT ?",
                    (limit,),
                ).fetchall(),
            )
    except (sqlite3.Error, OSError, ValueError):
        return []
    return [str(thread_id) for (thread_id,) in rows]


def lc_for_f95(thread_id: str) -> tuple[str, str] | None:
    return next(
        ((lc, tier) for f95, lc, tier in lc_partners() if f95 == thread_id), None
    )


def f95_for_lc(thread_id: str) -> str | None:
    return next((f95 for f95, lc, _tier in lc_partners() if lc == thread_id), None)


def lookup_lc_partner(url: object) -> dict[str, str]:
    """Prefill only an unclaimed catalog partner."""
    lc_id = lewdcorner.extract_thread_id(url)
    if lc_id:
        f95 = f95_for_lc(lc_id)
        if f95:
            f95_url = f"https://f95zone.to/threads/{f95}/"
            if not database.find_game_by_f95_url(f95_url):
                return {"f95_url": f95_url}
        return {}
    f95_id = f95zone.extract_thread_id(url)
    if f95_id and lewdcorner.setting_enabled(database.get_setting("lc_enabled")):
        partner = lc_for_f95(f95_id)
        if partner:
            lc, tier = partner
            lc_url = f"https://lewdcorner.com/threads/{lc}/"
            if (
                tier.casefold() != "premium" or database.lc_plus_effective()
            ) and not database.find_game_by_lc_url(lc_url):
                return {"lc_url": lc_url}
    return {}


def _catalog_thread_entries(
    source: str, thread_ids: Sequence[str]
) -> dict[str, dict[str, object]]:
    ids = sorted({value for value in thread_ids if value.isascii() and value.isdigit()})
    if not ids or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    results: dict[str, dict[str, object]] = {}
    try:
        with _catalog_reader(path) as conn:
            conn.row_factory = sqlite3.Row
            tables = {
                name
                for (name,) in cast(
                    list[tuple[str]],
                    conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall(),
                )
            }
            prefix_table = f"{source}_prefix_names"
            names = (
                dict(
                    cast(
                        list[tuple[int, str]],
                        conn.execute(f"SELECT id, name FROM {prefix_table}").fetchall(),
                    )
                )
                if prefix_table in tables
                else {}
            )
            tag_names = (
                dict(
                    cast(
                        list[tuple[int, str]],
                        conn.execute("SELECT id, name FROM f95_tag_names").fetchall(),
                    )
                )
                if source == "f95" and "f95_tag_names" in tables
                else {}
            )
            detail_table = f"{source}_thread_details"
            details = detail_table in tables
            join = (
                f"LEFT JOIN {detail_table} d ON d.thread_id = t.thread_id AND d.status = 'ok'"
                if details
                else ""
            )
            fields = (
                ", d.overview, d.language, d.external_ids" if details else ""
            )  # i18n-ignore: SQL
            if details and source == "lc":
                fields += ", d.developer"
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[sqlite3.Row],
                    conn.execute(
                        f"SELECT t.*{fields} FROM {source}_threads t {join} "
                        + f"WHERE t.removed_at IS NULL AND t.thread_id IN ({marks})",
                        chunk,
                    ).fetchall(),
                )
                for row in rows:
                    data = {str(key): cast(object, row[key]) for key in row.keys()}
                    prefixes = _named_values(data.get("prefixes"), names)
                    if source == "lc":
                        engine, flags = lewdcorner.prefix_details(
                            _named_lc_prefixes(data.get("prefixes"), names)
                        )
                    else:
                        labels = [
                            f95zone.normalize_prefix_label(prefix)
                            for prefix in prefixes
                        ]
                        engine = next(
                            (
                                prefix
                                for prefix, label in zip(prefixes, labels, strict=True)
                                if label not in f95zone.NON_ENGINE_PREFIXES
                            ),
                            "",
                        )
                        flags = f95zone.thread_prefix_flags(prefixes)
                    rating = data.get("rating")
                    entry = {
                        "title": data.get("title") or "",
                        "developer": data.get("developer") or data.get("creator") or "",
                        "version": data.get("version") or "",
                        "ts": data.get("ts"),
                        "coverImage": data.get("cover_url") or "",
                        "tags": ", ".join(_named_values(data.get("tags"), tag_names)),
                        "rating": rating
                        if isinstance(rating, (int, float)) and 0 < rating <= 5
                        else "",
                        "engine": engine,
                        # No named prefix means no prefix data: None keeps the stored states.
                        "thread_completed": flags.completed if prefixes else None,
                        "thread_onhold": flags.onhold if prefixes else None,
                        "thread_abandoned": flags.abandoned if prefixes else None,
                        # When the builder last read the thread, so older catalog
                        # states never replace a newer page or feed read.
                        "thread_states_seen_at": data.get("last_seen")
                        if prefixes
                        else None,
                        "overview": data.get("overview") or "",
                        "language": data.get("language") or "",
                        "external_links": _detail_links(data.get("external_ids")),
                        "links": _detail_store_links(data.get("external_ids")),
                        # "import" for a row the builder copied from another
                        # database; None when it read the thread itself, and
                        # in a catalog without the column.
                        "origin": data.get("origin"),
                    }
                    if source == "lc":
                        entry["tier"] = data.get("tier")
                    results[str(data["thread_id"])] = entry
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return results


def _named_values(raw: object, names: dict[int, str]) -> list[str]:
    try:
        items = cast(object, json.loads(str(raw or "[]")))
    except ValueError:
        return []
    if not isinstance(items, list):
        return []
    values: list[str] = []
    for item in cast(list[object], items):
        if isinstance(item, int) or (
            isinstance(item, str) and item.isascii() and item.isdigit()
        ):
            name = names.get(int(item), "")
        else:
            name = item if isinstance(item, str) else ""
        if name:
            values.append(name)
    return values


def _named_lc_prefixes(raw: object, names: dict[int, str]) -> list[lewdcorner.LcPrefix]:
    """Like `_named_values`, but keeps each LC prefix id next to its name."""
    try:
        items = cast(object, json.loads(str(raw or "[]")))
    except ValueError:
        return []
    if not isinstance(items, list):
        return []
    prefixes: list[lewdcorner.LcPrefix] = []
    for item in cast(list[object], items):
        if isinstance(item, int) or (
            isinstance(item, str) and item.isascii() and item.isdigit()
        ):
            prefix = lewdcorner.lc_prefix(names.get(int(item), ""), int(item))
        else:
            prefix = lewdcorner.lc_prefix(item)
        if prefix:
            prefixes.append(prefix)
    return prefixes


def lc_thread_entries(thread_ids: Sequence[str]) -> dict[str, dict[str, object]]:
    return _catalog_thread_entries("lc", thread_ids)


def lc_thread_tiers(thread_ids: Sequence[str]) -> dict[str, str]:
    """The catalog tier of each LC thread that has one (a small read for library loads)."""
    ids = _sqlite_ids([value for value in thread_ids if value.isascii()])
    if not ids or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    tiers: dict[str, str] = {}
    try:
        with _catalog_reader(path) as conn:
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                rows = cast(
                    list[tuple[object, object]],
                    conn.execute(
                        "SELECT thread_id, tier FROM lc_threads WHERE removed_at IS NULL "
                        + f"AND thread_id IN ({','.join('?' for _ in chunk)})",
                        chunk,
                    ).fetchall(),
                )
                tiers.update(
                    {str(thread_id): str(tier) for thread_id, tier in rows if tier}
                )
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return tiers


def f95_thread_entries(thread_ids: Sequence[str]) -> dict[str, dict[str, object]]:
    return _catalog_thread_entries("f95", thread_ids)


def f95_page_entry(entry: Mapping[str, object]) -> dict[str, object]:
    """An F95 entry as the page and the extension get it: without `origin`,
    which only wLib's own update decisions read."""
    return {key: value for key, value in entry.items() if key != "origin"}


# Thread entry keys the shared selector decides, by resolved field name.
_ENTRY_FIELDS: dict[str, str] = {
    "title": "title",
    "developer": "developer",
    "cover_image_path": "coverImage",
    "engine": "engine",
}


def combined_thread_entry(
    f95: dict[str, object],
    lc: dict[str, object],
    *,
    field_orders: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, object]:
    """One Add Game draft entry from an F95 and an LC catalog thread entry.

    Title, developer, cover and engine come from the shared selector with the
    library's inputs: the global field orders (`field_orders`, read from the
    setting when not given) and no game's own choice, so a draft shows what a
    new library game would choose; the other keys keep their own rules (F95
    first). Values the user typed in the draft are the UI's and stay.
    """
    from core.metadata_preferences import read_field_orders

    from core.sources.selection import Candidate, SelectionInputs, select_fields

    from core.source_choices import sites_off

    off = sites_off()
    if "f95" in off:
        f95 = {}
    if "lc" in off or (
        str(lc.get("tier") or "").casefold() == "premium"
        and not database.lc_plus_effective()
    ):
        lc = {}
    f95 = f95_page_entry(f95)
    entry = {**lc, **{key: value for key, value in f95.items() if value}}
    candidates = [
        Candidate(
            site,
            str(source.get("thread_id") or source.get("id") or ""),
            {name: source.get(key) for name, key in _ENTRY_FIELDS.items()},
        )
        for site, source in (("f95", f95), ("lc", lc))
        if source
    ]
    decisions = select_fields(
        SelectionInputs(
            candidates,
            field_orders=read_field_orders() if field_orders is None else field_orders,
            fields=tuple(_ENTRY_FIELDS),
        )
    )
    for name, key in _ENTRY_FIELDS.items():
        decision = decisions[name]
        if decision.has_candidate:
            entry[key] = decision.value
    # F95 prefix data decides the thread states, also when it says "not set".
    for key in ("thread_completed", "thread_onhold", "thread_abandoned"):
        if f95.get(key) is not None:
            entry[key] = f95[key]
    # The time belongs to the source whose states the entry carries.
    if f95.get("thread_abandoned") is not None:
        entry["thread_states_seen_at"] = f95.get("thread_states_seen_at")
    return entry


def _detail_store_links(raw: object) -> list[StoreLink]:
    links = [link for url in _detail_links(raw) if (link := parse_store_link(url))]
    try:
        ids = cast(object, json.loads(str(raw or "{}")))
    except ValueError:
        return links
    if isinstance(ids, dict):
        for source, entries in cast(dict[str, object], ids).items():
            if not isinstance(entries, list):
                continue
            for entry in cast(list[object], entries):
                identity = (
                    cast(dict[str, object], entry).get("id")
                    if isinstance(entry, dict)
                    else entry
                )
                if identity and (link := link_from_id(source, str(identity))):
                    if not any(
                        (link["source"], link["id"]) == (old["source"], old["id"])
                        for old in links
                    ):
                        links.append(link)
    return links


def resolve_page(url: str, ids: Sequence[str] = ()) -> PageResolution:
    supplied: list[StoreLink] = []
    for value in ids:
        source, separator, identity = value.partition(":")
        if separator and (link := link_from_id(source, identity)):
            supplied.append(link)
    lc_id = lewdcorner.extract_thread_id(url)
    lc_url = url if lc_id else ""
    attach_lc = False
    if lc_id:
        partner = f95_for_lc(lc_id)
        f95_url = f"https://f95zone.to/threads/{partner}/" if partner else ""
        entry = lc_thread_entries([lc_id]).get(lc_id, {})
        expanded = cast(list[StoreLink], entry.get("links", []))
        stated = list(expanded)
        thread_game = database.find_game_by_lc_url(url)
        if thread_game is None and f95_url:
            thread_game = database.find_game_by_f95_url(f95_url)
            if thread_game:
                matched = database.get_game(int(str(thread_game["id"])))
                attach_lc = matched is not None and not matched.get("lc_url")
    else:
        f95_url = url if f95zone.is_thread_url(url) else ""
        page = parse_store_link(url)
        if page is not None:
            supplied.insert(0, page)
        entry, expanded, stated = _catalog_page(url, page, supplied)
        thread_game = database.find_game_by_f95_url(url)

    unique = {(link["source"], link["id"]): link for link in supplied + expanded}
    links = list(unique.values())
    page_ids = list(
        {(link["source"], link["id"]): link for link in supplied + stated}.values()
    )
    matches = (
        [int(str(thread_game["id"]))]
        if thread_game
        else database.find_games_by_links(links, f95_url=f95_url, lc_url=lc_url)
    )
    return {
        "ids": links,
        "page_ids": page_ids,
        "catalog_entry": entry,
        "matches": matches,
        "attach_lc_available": attach_lc,
    }


def f95_thread_cover(thread_id: str) -> str:
    """The catalog's cover for an F95 thread, or "".

    F95 hides every starter-post attachment, the cover included, from guests,
    so a scrape without the signed-in extension has no cover of its own.
    """
    ids = _sqlite_ids([thread_id])
    if not ids:
        return ""
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    try:
        if database.get_setting("catalog_enabled") == "0":
            return ""
        with _catalog_reader(path) as conn:
            row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT cover_url FROM f95_threads WHERE thread_id = ?",
                    (ids[0],),
                ).fetchone(),
            )
    except (sqlite3.Error, OSError, ValueError):
        return ""
    cover = str(row[0] or "").strip() if row else ""
    return cover if cover.startswith("https://") else ""


def _thread_screenshots(table: str, thread_ids: Sequence[str]) -> dict[str, list[str]]:
    """Catalog screenshot lists by thread ID; IDs without a readable row are left out."""
    ids = _sqlite_ids(thread_ids)
    if not ids:
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    found: dict[str, list[str]] = {}
    try:
        if database.get_setting("catalog_enabled") == "0":
            return {}
        with _catalog_reader(path) as conn:
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                rows = cast(
                    list[tuple[object, object]],
                    conn.execute(
                        f"SELECT thread_id, screens FROM {table} WHERE thread_id IN ({','.join('?' for _ in chunk)})",
                        chunk,
                    ).fetchall(),
                )
                for thread_id, screens in rows:
                    found[str(thread_id)] = [
                        url for url in _strings(screens) if url.startswith("https://")
                    ]
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return found


def f95_thread_screenshots(thread_id: str) -> list[str] | None:
    """Return the catalog list, or None when no readable catalog row exists."""
    return _thread_screenshots("f95_threads", [thread_id]).get(thread_id)


def f95_threads_screenshots(thread_ids: Sequence[str]) -> dict[str, list[str]]:
    """The F95 catalog's screenshot lists for many threads (read-only)."""
    return _thread_screenshots("f95_threads", thread_ids)


def lc_thread_screenshots(thread_id: str) -> list[str] | None:
    """The LC catalog's screenshot list, or None when no readable catalog row exists."""
    return _thread_screenshots("lc_threads", [thread_id]).get(thread_id)


def lc_threads_screenshots(thread_ids: Sequence[str]) -> dict[str, list[str]]:
    """The LC catalog's screenshot lists for many threads (read-only)."""
    return _thread_screenshots("lc_threads", thread_ids)


def itch_gallery(game_id: str) -> list[str] | None:
    """Screenshots the optional gallery package holds for an itch.io game, or
    None when no package for the installed core has any. Never a request."""
    from core.catalog_packages import gallery_references

    if (
        database.get_setting("catalog_enabled") == "0"
        or database.get_setting(CATALOG_OPTIONAL_SETTING) != "true"
    ):
        return None
    key = str(game_id).strip().lower()
    refs = gallery_references(str(Path(database.DB_PATH).parent), "itch", [key])
    found = refs.get(key)
    return [ref["url"] for ref in found] if found else None


def optional_gallery_available() -> bool:
    """True when an optional gallery package matches the installed catalog."""
    from core.catalog_packages import gallery_available

    if (
        database.get_setting("catalog_enabled") == "0"
        or database.get_setting(CATALOG_OPTIONAL_SETTING) != "true"
    ):
        return False
    return gallery_available(str(Path(database.DB_PATH).parent))


def f95_thread_ratings(
    thread_ids: Sequence[int],
) -> tuple[str, dict[int, tuple[float, int | None]]]:
    """The catalog's ``built_at`` and its F95 ``(rating, rating_count)`` for each known thread.

    Reads the catalog read-only, in chunks of 500 IDs. Returns ``("", {})``
    when the catalog is off, missing or unreadable. Rows with no rating are
    left out; ``rating_count`` is a positive int or ``None`` (a catalog without
    ``f95_thread_details.rating_count``, non-``ok`` details, or a 0 count all
    give ``None``).
    """
    ids = _bindable_ids(thread_ids)
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    ratings: dict[int, tuple[float, int | None]] = {}
    try:
        if database.get_setting("catalog_enabled") == "0" or not path.is_file():
            return "", {}
        with _catalog_reader(path) as conn:
            row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT value FROM meta WHERE key = ?", (META_BUILT_AT,)
                ).fetchone(),
            )
            built_at = str(row[0] or "").strip() if row else ""
            detail_columns = {
                str(col[1])
                for col in cast(
                    list[tuple[object, ...]],
                    conn.execute("PRAGMA table_info(f95_thread_details)").fetchall(),
                )
                if len(col) > 1 and col[1]
            }
            has_count = "rating_count" in detail_columns
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                placeholders = ",".join("?" for _ in chunk)
                if has_count:
                    rows = cast(
                        list[tuple[object, object, object]],
                        conn.execute(
                            "SELECT t.thread_id, t.rating, d.rating_count "
                            + "FROM f95_threads t "
                            + "LEFT JOIN f95_thread_details d "
                            + "ON d.thread_id = t.thread_id AND d.status = 'ok' "
                            + f"WHERE t.thread_id IN ({placeholders}) AND t.rating IS NOT NULL",
                            chunk,
                        ).fetchall(),
                    )
                    for thread_id, rating, raw_count in rows:
                        if isinstance(thread_id, int) and isinstance(
                            rating, int | float
                        ):
                            count = (
                                raw_count
                                if isinstance(raw_count, int)
                                and not isinstance(raw_count, bool)
                                and raw_count > 0
                                else None
                            )
                            ratings[thread_id] = (float(rating), count)
                else:
                    rows_plain = cast(
                        list[tuple[object, object]],
                        conn.execute(
                            f"SELECT thread_id, rating FROM f95_threads WHERE thread_id IN ({placeholders}) AND rating IS NOT NULL",
                            chunk,
                        ).fetchall(),
                    )
                    for thread_id, rating in rows_plain:
                        if isinstance(thread_id, int) and isinstance(
                            rating, int | float
                        ):
                            ratings[thread_id] = (float(rating), None)
    except (sqlite3.Error, OSError, ValueError):
        return "", {}
    return built_at, ratings


# Order of the developer links a game keeps.
_LINK_KINDS = ("patreon", "subscribestar", "itch", "kofi", "steam", "discord")


def _detail_links(raw: object) -> list[str]:
    try:
        ids = cast(object, json.loads(str(raw or "{}")))
    except ValueError:
        return []
    if not isinstance(ids, dict):
        return []
    by_kind = cast(dict[str, object], ids)
    urls: list[str] = []
    for kind in (*_LINK_KINDS, *sorted(set(by_kind) - set(_LINK_KINDS))):
        entries = by_kind.get(kind)
        if not isinstance(entries, list):
            continue
        for entry in cast(list[object], entries):
            url = (
                cast(dict[str, object], entry).get("url")
                if isinstance(entry, dict)
                else None
            )
            if isinstance(url, str) and url not in urls:
                urls.append(url)
    return urls


def f95_thread_details(thread_ids: Sequence[int]) -> dict[int, dict[str, object]]:
    """First-post details per F95 thread, in the games-table field names.

    Only threads the catalog read successfully are included. Returns {} when
    the catalog is off, missing, unreadable or older than the details table.
    """
    ids = _bindable_ids(thread_ids)
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    details: dict[int, dict[str, object]] = {}
    try:
        if database.get_setting("catalog_enabled") == "0" or not path.is_file():
            return {}
        with _catalog_reader(path) as conn:
            has_table = cast(
                tuple[int] | None,
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'f95_thread_details'"
                ).fetchone(),
            )
            if has_table is None:
                return {}
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[object, ...]],
                    conn.execute(
                        "SELECT thread_id, overview, original_title, aliases, language, external_ids "
                        + f"FROM f95_thread_details WHERE status = 'ok' AND thread_id IN ({placeholders})",
                        chunk,
                    ).fetchall(),
                )
                for thread_id, overview, original, aliases, language, external in rows:
                    if not isinstance(thread_id, int):
                        continue
                    details[thread_id] = {
                        "overview": overview or "",
                        "original_title": original or "",
                        "aliases": _strings(aliases),
                        "language": language or "",
                        "external_links": _detail_links(external),
                    }
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return details


def screenshot_urls(url: str) -> dict[str, str]:
    """Map F95 media hosts to preview and full-size versions."""
    try:
        parts = urlsplit(url)
        if parts.netloc in ("preview.f95zone.to", "attachments.f95zone.to"):
            return {
                host: urlunsplit(parts._replace(netloc=domain))
                for host, domain in (
                    ("thumb", "preview.f95zone.to"),
                    ("full", "attachments.f95zone.to"),
                )
            }
    except ValueError:
        pass
    return {"thumb": url, "full": url}


def _catalog_built_at(conn: sqlite3.Connection) -> str:
    row = cast(
        tuple[object] | None,
        conn.execute(
            "SELECT value FROM meta WHERE key = ?", (META_BUILT_AT,)
        ).fetchone(),
    )
    return str(row[0] or "").strip() if row else ""


def _catalog_tables(conn: sqlite3.Connection) -> set[str]:
    return {
        name
        for (name,) in cast(
            list[tuple[str]],
            conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall(),
        )
    }


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(col[1])
        for col in cast(
            list[tuple[object, ...]],
            conn.execute(f"PRAGMA table_info({table})").fetchall(),
        )
        if len(col) > 1 and col[1]
    }


def _clean_text(value: object) -> str:
    return str(value or "").strip()


def _source_select_columns(
    conn: sqlite3.Connection, table: str, required: str, optional: tuple[str, ...]
) -> str:
    columns = _table_columns(conn, table)
    return ", ".join([required, *(column for column in optional if column in columns)])


# Catalog thread fields read from the detail table (its own `fetched_at`).
_DETAIL_FIELDS = frozenset({"overview", "original_title", "language"})


def _stamp_observed(
    values: SourceValues,
    row_seen: object,
    detail_seen: object = None,
    detail_fields: frozenset[str] | None = None,
) -> None:
    """Record when the catalog builder observed each value (`observed_at`).

    Base fields take the row's `last_seen`; fields from a detail table take
    its `fetched_at`. Unknown times are left out: never the snapshot time.
    """
    row_at = _clean_text(row_seen)
    detail_at = _clean_text(detail_seen)
    observed: dict[str, str] = {}
    for name in values:
        if name in ("rating_count", "values_at", "observed_at"):
            continue
        at = detail_at if detail_fields and name in detail_fields else row_at
        if at:
            observed[name] = at
    if observed:
        values["observed_at"] = observed


def _add_catalog_rating(
    values: SourceValues, rating: object, raw_count: object, *, scale: int = 1
) -> None:
    from core.sources.base import format_rating

    if isinstance(rating, bool) or not isinstance(rating, int | float):
        return
    normalized = rating / scale
    if not 0 < normalized <= 5:
        return
    count = (
        raw_count
        if isinstance(raw_count, int)
        and not isinstance(raw_count, bool)
        and raw_count > 0
        else None
    )
    values["rating"] = format_rating(normalized, count)
    values["rating_count"] = count


# Tag map actions (catalog-tag-map): `tag` gives the F95 tag in the target,
# `keep` the English name (or the target) in lower case; `drop` and `hint`
# give no tag.
_TAG_MAP_DEFAULT_ID = "*"
_TAG_MAP_SITES = ("dlsite", "vndb", "steam", "itch")


@dataclass(frozen=True)
class TagMapRow:
    name: str
    action: str
    target: str


@dataclass
class TagMapSite:
    """The `tag_map` rows of one site, by ID and by lower-case name."""

    default: TagMapRow
    by_id: dict[str, list[TagMapRow]] = field(default_factory=dict)
    by_name: dict[str, list[TagMapRow]] = field(default_factory=dict)


@dataclass
class CatalogTagNames:
    """What the installed catalog gives to name source tags."""

    sites: dict[str, TagMapSite] = field(default_factory=dict)
    # F95 tag names by `tag_key`, so an LC slug gets the F95 spelling.
    f95_names: dict[str, str] = field(default_factory=dict)
    # F95Zone's tag numbers by `tag_key`: its tiles have only the numbers.
    f95_ids: dict[str, list[int]] = field(default_factory=dict)


_tag_names_lock = threading.Lock()
_tag_names_cache: dict[tuple[str, int, int], CatalogTagNames] = {}


def _read_catalog_tag_names(conn: sqlite3.Connection) -> CatalogTagNames:
    tables = _catalog_tables(conn)
    names = CatalogTagNames()
    if "f95_tag_names" in tables:
        for number, raw in cast(
            list[tuple[int, object]],
            conn.execute("SELECT id, name FROM f95_tag_names ORDER BY id").fetchall(),
        ):
            name = _clean_text(raw)
            if name and (key := tag_key(name)):
                _ = names.f95_names.setdefault(key, name)
                names.f95_ids.setdefault(key, []).append(number)
    if "tag_map" not in tables:
        return names
    rows = cast(
        list[tuple[object, object, object, object, object]],
        conn.execute(
            "SELECT site, tag_id, name, action, target FROM tag_map"
        ).fetchall(),
    )
    by_site: dict[str, list[tuple[str, TagMapRow]]] = {}
    for site, tag_id, name, action, target in rows:
        site_key = _clean_text(site).lower()
        if site_key not in _TAG_MAP_SITES:
            continue
        row = TagMapRow(
            _clean_text(name), _clean_text(action).lower(), _clean_text(target)
        )
        by_site.setdefault(site_key, []).append((_clean_text(tag_id).casefold(), row))
    for site_key, site_rows in by_site.items():
        default = next(
            (row for tag_id, row in site_rows if tag_id == _TAG_MAP_DEFAULT_ID), None
        )
        if default is None:
            continue
        mapped = TagMapSite(default)
        for tag_id, row in site_rows:
            if tag_id == _TAG_MAP_DEFAULT_ID:
                continue
            mapped.by_id.setdefault(tag_id, []).append(row)
            if row.name:
                mapped.by_name.setdefault(row.name.casefold(), []).append(row)
        names.sites[site_key] = mapped
    return names


def catalog_tag_names(path: Path | None = None) -> CatalogTagNames:
    """The tag map and F95 tag names of the installed catalog, cached per file.

    No catalog, a disabled or unreadable catalog, or a catalog without a
    `tag_map` table or without a site's `*` row gives no map for that site.
    """
    if path is None:
        if database.get_setting("catalog_enabled") == "0":
            return CatalogTagNames()
        path = Path(database.DB_PATH).parent / CATALOG_FILE
    try:
        stat = path.stat()
    except OSError:
        return CatalogTagNames()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _tag_names_lock:
        cached = _tag_names_cache.get(key)
    if cached is not None:
        return cached
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            names = _read_catalog_tag_names(conn)
    except (sqlite3.Error, OSError, ValueError):
        return CatalogTagNames()
    with _tag_names_lock:
        _tag_names_cache.clear()
        _tag_names_cache[key] = names
    return names


def _source_tag_name(value: str) -> str:
    """A tag name as wLib stores it: tags are a comma list, so no commas."""
    return " ".join(value.replace(",", " ").split())


def _row_tags(row: TagMapRow, english_name: str) -> list[str]:
    if row.action == "tag":
        return [row.target] if row.target else []
    if row.action == "keep":
        name = row.target or row.name or english_name
        return [_source_tag_name(name.lower())] if name else []
    return []


def mapped_source_tags(
    site_map: TagMapSite, ids: Sequence[str], names: Sequence[str]
) -> list[str]:
    """The tags of one DLsite or VNDB entry from its IDs (or its names alone).

    An ID uses its map rows, else the site's `*` row with the entry's name at
    the same place. Without IDs, each name uses the map rows with that name,
    else the `*` row.
    """
    tags: list[str] = []
    if ids:
        for index, raw_id in enumerate(ids):
            name = names[index] if index < len(names) else ""
            rows = site_map.by_id.get(raw_id.strip().casefold())
            for row in rows or [site_map.default]:
                tags.extend(_row_tags(row, name))
    else:
        for name in names:
            rows = site_map.by_name.get(name.casefold())
            for row in rows or [site_map.default]:
                tags.extend(_row_tags(row, name))
    from core.source_tags import clean_tags

    return clean_tags(tags)


def lc_tag_names(
    tags: Iterable[object], names: CatalogTagNames | None = None
) -> list[str]:
    """LC tags as F95 tag names: "big-tits" becomes the F95 tag "big tits".

    A tag without an F95 tag of the same key keeps its name in lower case,
    with hyphens as spaces.
    """
    from core.source_tags import clean_tags

    f95_names = (names or catalog_tag_names()).f95_names
    result: list[str] = []
    for raw in tags:
        text = _clean_text(raw) if isinstance(raw, str) else ""
        if not text:
            continue
        name = f95_names.get(tag_key(text)) or _source_tag_name(
            text.lower().replace("-", " ")
        )
        result.append(name)
    return clean_tags(result)


def source_catalog_values(
    site: str, external_ids: Sequence[str]
) -> dict[str, SourceValues]:
    """Read batched metadata values for one source site from the read-only catalog.

    Returns `{external_id: SourceValues}` with only non-empty fields set and
    `values_at` equal to `meta.built_at`. Removed rows (`removed_at IS NOT NULL`)
    and missing/disabled catalogs return no values.
    """
    site_key = str(site or "").strip().lower()
    if not external_ids or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}

    results: dict[str, SourceValues] = {}
    tag_names = catalog_tag_names(path)
    try:
        with _catalog_reader(path) as conn:
            conn.row_factory = sqlite3.Row
            tables = _catalog_tables(conn)
            built_at = _catalog_built_at(conn)

            if site_key in {"f95", "lc"}:
                table = f"{site_key}_threads"
                if table not in tables:
                    return {}
                ids = _sqlite_ids([str(value) for value in external_ids])
                if not ids:
                    return {}
                prefix_table = f"{site_key}_prefix_names"
                prefix_names = (
                    dict(
                        cast(
                            list[tuple[int, str]],
                            conn.execute(
                                f"SELECT id, name FROM {prefix_table}"
                            ).fetchall(),
                        )
                    )
                    if prefix_table in tables
                    else {}
                )
                detail_table = f"{site_key}_thread_details"
                has_details = detail_table in tables
                detail_cols: set[str] = (
                    _table_columns(conn, detail_table) if has_details else set()
                )
                select_extra: list[str] = []
                if has_details:
                    for col in (
                        "overview",
                        "language",
                        "original_title",
                        "rating_count",
                        "developer",
                        "fetched_at",
                    ):
                        if col in detail_cols:
                            select_extra.append(
                                f"d.{col} AS detail_{col}"
                            )  # i18n-ignore: SQL
                join_sql = (
                    f"LEFT JOIN {detail_table} d ON d.thread_id = t.thread_id AND d.status = 'ok'"
                    if has_details
                    else ""
                )
                extra_sql = (", " + ", ".join(select_extra)) if select_extra else ""
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[sqlite3.Row],
                        conn.execute(
                            f"SELECT t.*{extra_sql} FROM {table} t {join_sql} "
                            + f"WHERE t.removed_at IS NULL AND t.thread_id IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for row in rows:
                        data = {str(key): cast(object, row[key]) for key in row.keys()}
                        values: SourceValues = {}
                        title = _clean_text(data.get("title"))
                        if title:
                            values["title"] = title
                        developer = _clean_text(
                            data.get("detail_developer") or data.get("creator")
                        )
                        if developer:
                            values["developer"] = developer
                        cover = _clean_text(data.get("cover_url"))
                        if cover:
                            values["cover_image_path"] = cover

                        _add_catalog_rating(
                            values,
                            data.get("rating"),
                            data.get("detail_rating_count")
                            if site_key == "f95"
                            else None,
                        )

                        if site_key == "lc":
                            engine, _flags = lewdcorner.prefix_details(
                                _named_lc_prefixes(data.get("prefixes"), prefix_names)
                            )
                        else:
                            prefixes = _named_values(data.get("prefixes"), prefix_names)
                            labels = [
                                f95zone.normalize_prefix_label(prefix)
                                for prefix in prefixes
                            ]
                            engine = next(
                                (
                                    prefix
                                    for prefix, label in zip(
                                        prefixes, labels, strict=True
                                    )
                                    if label not in f95zone.NON_ENGINE_PREFIXES
                                ),
                                "",
                            )
                        if engine:
                            values["engine"] = engine
                        overview = _clean_text(data.get("detail_overview"))
                        if overview:
                            values["overview"] = overview
                        original_title = _clean_text(data.get("detail_original_title"))
                        if original_title:
                            values["original_title"] = original_title
                        language = _clean_text(data.get("detail_language"))
                        if language:
                            values["language"] = language
                        if site_key == "lc":
                            lc_tags = lc_tag_names(
                                _strings(data.get("tags")), tag_names
                            )
                            if lc_tags:
                                values["tags"] = lc_tags
                        _stamp_observed(
                            values,
                            data.get("last_seen"),
                            data.get("detail_fetched_at"),
                            _DETAIL_FIELDS
                            | (
                                frozenset({"developer"})
                                if _clean_text(data.get("detail_developer"))
                                else frozenset[str]()
                            ),
                        )
                        if built_at:
                            values["values_at"] = built_at
                        results[str(data["thread_id"])] = values

            elif site_key == "dlsite":
                if "dlsite_works" not in tables:
                    return {}
                select_columns = _source_select_columns(
                    conn,
                    "dlsite_works",
                    "product_id, title, title_en, circle, circle_en, cover_url",  # i18n-ignore: SQL
                    (
                        "rating",
                        "rating_count",
                        "description",
                        "genre_ids",
                        "genres_en",
                        "last_seen",
                    ),
                )
                dlsite_map = tag_names.sites.get("dlsite")
                ids_str = sorted(
                    {str(v).strip().upper() for v in external_ids if str(v).strip()}
                )
                for offset in range(0, len(ids_str), 500):
                    chunk = ids_str[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[sqlite3.Row],
                        conn.execute(
                            f"SELECT {select_columns} FROM dlsite_works "
                            + f"WHERE removed_at IS NULL AND product_id IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for row in rows:
                        data = {key: cast(object, row[key]) for key in row.keys()}
                        jp_title = _clean_text(data["title"])
                        title_en = _clean_text(data["title_en"])
                        circle = _clean_text(data["circle"])
                        circle_en = _clean_text(data["circle_en"])
                        cover = _clean_text(data["cover_url"])
                        values = {}
                        if title_en or jp_title:
                            values["title"] = title_en or jp_title
                        if title_en and jp_title:
                            values["original_title"] = jp_title
                        if circle_en or circle:
                            values["developer"] = circle_en or circle
                        if cover:
                            values["cover_image_path"] = cover
                        _add_catalog_rating(
                            values, data.get("rating"), data.get("rating_count")
                        )
                        overview = _clean_text(data.get("description"))
                        if overview:
                            values["overview"] = overview
                        genre_ids = _strings(data.get("genre_ids"))
                        genre_names = _strings(data.get("genres_en"))
                        if dlsite_map is not None and (genre_ids or genre_names):
                            values["tags"] = mapped_source_tags(
                                dlsite_map, genre_ids, genre_names
                            )
                        _stamp_observed(values, data.get("last_seen"))
                        if built_at:
                            values["values_at"] = built_at
                        results[str(data["product_id"])] = values

            elif site_key == "vndb":
                if "vndb_vns" not in tables:
                    return {}
                select_columns = _source_select_columns(
                    conn,
                    "vndb_vns",
                    "vn_id, title, alttitle, developers, cover_url",  # i18n-ignore: SQL
                    ("rating", "votecount", "description", "tag_ids", "last_seen"),
                )
                vndb_map = tag_names.sites.get("vndb")
                ids_str = sorted(
                    {str(v).strip().lower() for v in external_ids if str(v).strip()}
                )
                for offset in range(0, len(ids_str), 500):
                    chunk = ids_str[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[sqlite3.Row],
                        conn.execute(
                            f"SELECT {select_columns} FROM vndb_vns "
                            + f"WHERE removed_at IS NULL AND vn_id IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for row in rows:
                        data = {key: cast(object, row[key]) for key in row.keys()}
                        devs = [
                            dev.strip()
                            for dev in _strings(data["developers"])
                            if dev.strip()
                        ]
                        title = _clean_text(data["title"])
                        original_title = _clean_text(data["alttitle"])
                        developer = ", ".join(devs)
                        cover = _clean_text(data["cover_url"])
                        values = {}
                        if title:
                            values["title"] = title
                        if original_title:
                            values["original_title"] = original_title
                        if developer:
                            values["developer"] = developer
                        if cover:
                            values["cover_image_path"] = cover
                        _add_catalog_rating(
                            values, data.get("rating"), data.get("votecount"), scale=20
                        )
                        overview = _clean_text(data.get("description"))
                        if overview:
                            values["overview"] = overview
                        tag_ids = _strings(data.get("tag_ids"))
                        if vndb_map is not None and tag_ids:
                            values["tags"] = mapped_source_tags(vndb_map, tag_ids, [])
                        _stamp_observed(values, data.get("last_seen"))
                        if built_at:
                            values["values_at"] = built_at
                        results[str(data["vn_id"])] = values

            elif site_key == "ryuugames":
                if "ryuu_posts" not in tables:
                    return {}
                select_columns = _source_select_columns(
                    conn,
                    "ryuu_posts",
                    "post_id, title, developer, cover_url",  # i18n-ignore: SQL
                    (
                        "original_title",
                        "language",
                        "description",
                        "featured_cover_url",
                        "last_seen",
                    ),
                )
                ids = _sqlite_ids([str(v) for v in external_ids])
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[sqlite3.Row],
                        conn.execute(
                            f"SELECT {select_columns} FROM ryuu_posts "
                            + f"WHERE removed_at IS NULL AND post_id IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for row in rows:
                        data = {key: cast(object, row[key]) for key in row.keys()}
                        title = _clean_text(data["title"])
                        developer = _clean_text(data["developer"])
                        # The body cover wins; the verified featured image
                        # fills a post without one.
                        cover = _clean_text(data["cover_url"]) or _ryuu_featured(
                            data.get("featured_cover_url")
                        )
                        original_title = _clean_text(data.get("original_title"))
                        language = _clean_text(data.get("language"))
                        overview = _clean_text(data.get("description"))
                        values = {}
                        if title:
                            values["title"] = title
                        if developer:
                            values["developer"] = developer
                        if cover:
                            values["cover_image_path"] = cover
                        if original_title:
                            values["original_title"] = original_title
                        if language:
                            values["language"] = language
                        if overview:
                            values["overview"] = overview
                        _stamp_observed(values, data.get("last_seen"))
                        if built_at:
                            values["values_at"] = built_at
                        results[str(data["post_id"])] = values

            elif site_key in _LATER_SITE_TABLES:
                results.update(
                    _later_site_values(
                        conn, site_key, external_ids, tables, tag_names, built_at
                    )
                )
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return results


# Sites the catalog added in vndb-steam-providers: table and key column.
_LATER_SITE_TABLES: dict[str, tuple[str, str]] = {
    "steam": ("steam_apps", "app_id"),
    "itch": ("itch_games", "id"),
    "animesharing": ("animesharing_threads", "thread_id"),
}


def _id_strings(value: object) -> list[str]:
    """A JSON list of IDs (numbers or text) as text."""
    try:
        items = cast(object, json.loads(str(value or "[]")))
    except ValueError:
        return []
    if not isinstance(items, list):
        return []
    result: list[str] = []
    for item in cast(list[object], items):
        if isinstance(item, bool):
            continue
        if isinstance(item, int | str) and (text := str(item).strip()):
            result.append(text)
    return result


def _placed_animesharing_ids(conn: sqlite3.Connection, ids: Sequence[int]) -> set[int]:
    """The threads the builder placed in a group (one per DLsite or FANZA code)
    or kept as the exact alternative of a placed entry (`listing_relations`)."""
    tables = _catalog_tables(conn)
    queries: list[tuple[str, str]] = []
    if "game_groups" in tables:
        queries.append(("id", "SELECT id FROM game_groups WHERE src = 'animesharing' "))
    if LISTING_RELATIONS_TABLE in tables and set(
        LISTING_RELATION_COLUMNS
    ) <= _table_columns(conn, LISTING_RELATIONS_TABLE):
        queries.append(
            (
                "alt_id",
                f"SELECT alt_id FROM {LISTING_RELATIONS_TABLE} "
                + "WHERE alt_src = 'animesharing' "
                + f"AND relation = '{RELATION_ALTERNATIVE}' ",
            )
        )
    placed: set[int] = set()
    for offset in range(0, len(ids), 500):
        chunk = [str(value) for value in ids[offset : offset + 500]]
        marks = ",".join("?" for _ in chunk)
        for column, query in queries:
            for (raw,) in cast(
                list[tuple[object]],
                conn.execute(query + f"AND {column} IN ({marks})", chunk).fetchall(),
            ):
                text = str(raw)
                if text.isdecimal():
                    placed.add(int(text))
    return placed


def _later_site_values(
    conn: sqlite3.Connection,
    site: str,
    external_ids: Sequence[str],
    tables: set[str],
    tag_names: CatalogTagNames,
    built_at: str,
) -> dict[str, SourceValues]:
    """Catalog values of Steam apps, itch.io games and Anime-Sharing threads.

    Steam: title, developers, cover (portrait capsule, else header), rating
    (percent positive / 20, half up) with the review count, description and
    mapped tags. itch.io: title, author names, cover, description and mapped
    tags. Anime-Sharing: title and maker of a thread placed in a group.
    Columns are checked first, so an older or newer snapshot reads too.
    """
    table, key = _LATER_SITE_TABLES[site]
    if table not in tables:
        return {}
    columns = _table_columns(conn, table)
    if key not in columns or "removed_at" not in columns:
        return {}
    wanted = {
        "steam": (
            "title",
            "developers",
            "cover_url",
            "header_url",
            "description",
            "rating",
            "review_count",
            "tag_ids",
        ),
        "itch": ("title", "developers", "cover_url", "description", "tag_slugs"),
        "animesharing": ("title", "maker"),
    }[site]
    select = ", ".join(
        [key, *(column for column in (*wanted, "last_seen") if column in columns)]
    )
    ids: list[object]
    if site == "itch":
        ids = [
            *sorted({str(v).strip().lower() for v in external_ids if str(v).strip()})
        ]
    else:
        numbers = _sqlite_ids([str(v).strip() for v in external_ids])
        if site == "animesharing":
            placed = _placed_animesharing_ids(conn, numbers)
            numbers = [value for value in numbers if value in placed]
        ids = [*numbers]
    site_map = tag_names.sites.get(site)
    results: dict[str, SourceValues] = {}
    for offset in range(0, len(ids), 500):
        chunk = ids[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT {select} FROM {table} "
                + f"WHERE removed_at IS NULL AND {key} IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            values: SourceValues = {}
            if title := _clean_text(data.get("title")):
                values["title"] = title
            developers = [
                name.strip()
                for name in _strings(data.get("developers"))
                if name.strip()
            ]
            if site == "animesharing":
                developers = (
                    [maker] if (maker := _clean_text(data.get("maker"))) else []
                )
            if developers:
                values["developer"] = ", ".join(dict.fromkeys(developers))
            cover = _clean_text(data.get("cover_url")) or _clean_text(
                data.get("header_url")
            )
            if cover:
                values["cover_image_path"] = cover
            percent = data.get("rating")
            if isinstance(percent, int | float) and not isinstance(percent, bool):
                # Half up in tenths: 97 percent shows as 4.9 (core/steam_store.py).
                tenths = int(float(percent) / 2 + 0.5)
                _add_catalog_rating(values, tenths / 10, data.get("review_count"))
            if overview := _clean_text(data.get("description")):
                values["overview"] = overview
            tag_ids = _id_strings(data.get("tag_ids") or data.get("tag_slugs"))
            if site_map is not None and tag_ids:
                values["tags"] = mapped_source_tags(site_map, tag_ids, [])
            _stamp_observed(values, data.get("last_seen"))
            if built_at:
                values["values_at"] = built_at
            results[str(data[key])] = values
    return results


def catalog_group_keys(
    identities: Sequence[tuple[str, str]],
) -> dict[tuple[str, str], str]:
    """The `game_groups` key (the Discover card key) of each queried identity.

    Returns `{}` when the catalog is off, missing, unreadable or has no
    `game_groups` table; an identity outside the table is left out.
    """
    wanted = sorted(
        {
            (str(src or "").strip().lower(), str(ext_id or "").strip())
            for src, ext_id in identities
            if str(src or "").strip() and str(ext_id or "").strip()
        }
    )
    if not wanted or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}
    by_src: dict[str, list[str]] = {}
    for src, ext_id in wanted:
        by_src.setdefault(src, []).append(ext_id)
    keys: dict[tuple[str, str], str] = {}
    try:
        with _catalog_reader(path) as conn:
            if "game_groups" not in _catalog_tables(conn):
                return {}
            for src, ids in by_src.items():
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    for row_src, row_id, key in cast(
                        list[tuple[str, str, str]],
                        conn.execute(
                            "SELECT src, id, group_key FROM game_groups "
                            + f"WHERE src = ? AND id IN ({marks})",
                            (src, *chunk),
                        ).fetchall(),
                    ):
                        keys[(str(row_src), str(row_id))] = str(key)
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return keys


def catalog_group_partners(
    identities: Sequence[tuple[str, str]],
) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """Return `game_groups` partner `(src, id)` pairs for each queried identity.

    Uses one batched query per source site, then one batched query per group key.
    Returns `{}` when the catalog is off, missing, unreadable, or lacks the
    `game_groups` table (older snapshots).
    """
    if not identities or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}

    by_src: dict[str, list[str]] = {}
    for src, ext_id in identities:
        src_clean = str(src or "").strip().lower()
        id_clean = str(ext_id or "").strip()
        if src_clean and id_clean:
            by_src.setdefault(src_clean, []).append(id_clean)
    if not by_src:
        return {}

    try:
        with _catalog_reader(path) as conn:
            if "game_groups" not in _catalog_tables(conn):
                return {}
            identity_to_group: dict[tuple[str, str], str] = {}
            for src, raw_ids in by_src.items():
                unique_ids = sorted(set(raw_ids))
                for offset in range(0, len(unique_ids), 500):
                    chunk = unique_ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[tuple[str, str, str]],
                        conn.execute(
                            f"SELECT src, id, group_key FROM game_groups WHERE src = ? AND id IN ({marks})",
                            (src, *chunk),
                        ).fetchall(),
                    )
                    for row_src, row_id, group_key in rows:
                        identity_to_group[(row_src, row_id)] = group_key
            if not identity_to_group:
                return {}

            group_keys = sorted(set(identity_to_group.values()))
            members_by_group: dict[str, list[tuple[str, str]]] = {}
            for offset in range(0, len(group_keys), 500):
                chunk = group_keys[offset : offset + 500]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[str, str, str]],
                    conn.execute(
                        f"SELECT group_key, src, id FROM game_groups WHERE group_key IN ({marks}) ORDER BY src, id",
                        chunk,
                    ).fetchall(),
                )
                for group_key, member_src, member_id in rows:
                    members_by_group.setdefault(group_key, []).append(
                        (member_src, member_id)
                    )
    except (sqlite3.Error, OSError, ValueError):
        return {}

    partners: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for identity, group_key in identity_to_group.items():
        group_partners = [
            member
            for member in members_by_group.get(group_key, ())
            if member != identity
        ]
        if group_partners:
            partners[identity] = group_partners
    return partners


# `RelatedListing.relation` of a canonical group member that a queried
# alternative belongs to.
RELATION_CANONICAL = "canonical"


@dataclass(frozen=True)
class RelatedListing:
    """A catalog listing related to a queried identity (`listing_relations`).

    `relation` is `alternative` (another exact listing of the same work),
    `ambiguous` (it names several works: review only) or `canonical` (a
    member of the group whose work the queried alternative lists). `anchor`
    is the group member the relation was published for.
    """

    site: str
    external_id: str
    relation: str
    evidence: str
    language: str
    edition: str
    anchor: tuple[str, str]


def _group_members(
    conn: sqlite3.Connection, identities: Iterable[tuple[str, str]]
) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """Each identity's `game_groups` members, itself included; an identity
    outside the table is a group of its own."""
    wanted = sorted(set(identities))
    members: dict[tuple[str, str], list[tuple[str, str]]] = {
        identity: [identity] for identity in wanted
    }
    if not wanted or "game_groups" not in _catalog_tables(conn):
        return members
    by_src: dict[str, list[str]] = {}
    for src, ext_id in wanted:
        by_src.setdefault(src, []).append(ext_id)
    group_of: dict[tuple[str, str], str] = {}
    for src, ids in by_src.items():
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            for row_src, row_id, key in cast(
                list[tuple[str, str, str]],
                conn.execute(
                    "SELECT src, id, group_key FROM game_groups "
                    + f"WHERE src = ? AND id IN ({marks})",
                    (src, *chunk),
                ).fetchall(),
            ):
                group_of[(str(row_src), str(row_id))] = str(key)
    keys = sorted(set(group_of.values()))
    by_key: dict[str, list[tuple[str, str]]] = {}
    for offset in range(0, len(keys), 500):
        chunk = keys[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        for key, src, ext_id in cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT group_key, src, id FROM game_groups "
                + f"WHERE group_key IN ({marks}) ORDER BY src, id",
                chunk,
            ).fetchall(),
        ):
            by_key.setdefault(str(key), []).append((str(src), str(ext_id)))
    for identity, key in group_of.items():
        members[identity] = by_key.get(key) or [identity]
    return members


def _relation_rows(
    conn: sqlite3.Connection,
    identities: Iterable[tuple[str, str]],
    *,
    by_alternative: bool,
) -> list[dict[str, str]]:
    """`listing_relations` rows whose anchor (or alternative) is one of `identities`."""
    src_col, id_col = ("alt_src", "alt_id") if by_alternative else ("src", "id")
    by_src: dict[str, list[str]] = {}
    for src, ext_id in sorted(set(identities)):
        by_src.setdefault(src, []).append(ext_id)
    select = ", ".join(LISTING_RELATION_COLUMNS)
    rows: list[dict[str, str]] = []
    for src, ids in by_src.items():
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            for row in cast(
                list[tuple[object, ...]],
                conn.execute(
                    f"SELECT {select} FROM {LISTING_RELATIONS_TABLE} "
                    + f"WHERE {src_col} = ? AND {id_col} IN ({marks}) "
                    + "ORDER BY src, id, alt_src, alt_id",
                    (src, *chunk),
                ).fetchall(),
            ):
                rows.append(
                    {
                        name: str(value).strip() if value is not None else ""
                        for name, value in zip(
                            LISTING_RELATION_COLUMNS, row, strict=True
                        )
                    }
                )
    return [
        row
        for row in rows
        if row["relation"] in (RELATION_ALTERNATIVE, RELATION_AMBIGUOUS)
        and row["alt_src"]
        and row["alt_id"]
    ]


def _related(
    row: dict[str, str], site: str, external_id: str, relation: str
) -> RelatedListing:
    # Language and edition describe the alternative, never its anchor
    # or the anchor's other group members on a reverse lookup.
    forward = (site, external_id) == (row["alt_src"], row["alt_id"])
    return RelatedListing(
        site=site,
        external_id=external_id,
        relation=relation,
        evidence=row["evidence"],
        language=row["language"] if forward else "",
        edition=row["edition"] if forward else "",
        anchor=(row["src"], row["id"]),
    )


def _add_related(
    found: dict[tuple[str, str], RelatedListing],
    own_group: set[tuple[str, str]],
    listing: RelatedListing,
) -> None:
    node = (listing.site, listing.external_id)
    if node in own_group:
        return
    current = found.get(node)
    # An exact relation wins over an ambiguous one for the same listing.
    if current is None or (
        current.relation == RELATION_AMBIGUOUS
        and listing.relation != RELATION_AMBIGUOUS
    ):
        found[node] = listing


def catalog_related_listings(
    identities: Sequence[tuple[str, str]],
) -> dict[tuple[str, str], list[RelatedListing]]:
    """The catalog listings related to each queried identity, in batches.

    For an identity in a group: the alternatives and ambiguous listings of
    every member of its group. For an identity that is itself an alternative:
    the members of its anchor's group (`canonical`) and the anchor's other
    alternatives. For an identity that is only an ambiguous listing: each
    anchor, as `ambiguous`. Never the identity itself or a member of its own
    group (those are `catalog_group_partners()`). Identities are matched
    exactly by site and ID, never by group key. Returns `{}` when the catalog
    is off, missing, unreadable or has no `listing_relations` table.
    """
    if not identities or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}
    wanted = sorted(
        {
            (str(src or "").strip().lower(), str(ext_id or "").strip())
            for src, ext_id in identities
            if str(src or "").strip() and str(ext_id or "").strip()
        }
    )
    if not wanted:
        return {}
    try:
        with _catalog_reader(path) as conn:
            if LISTING_RELATIONS_TABLE not in _catalog_tables(conn):
                return {}
            columns = _table_columns(conn, LISTING_RELATIONS_TABLE)
            if not set(LISTING_RELATION_COLUMNS) <= columns:
                return {}
            members = _group_members(conn, wanted)
            as_alternative = _relation_rows(conn, wanted, by_alternative=True)
            by_listing: dict[tuple[str, str], list[dict[str, str]]] = {}
            for row in as_alternative:
                by_listing.setdefault((row["alt_src"], row["alt_id"]), []).append(row)
            anchors = {
                (row["src"], row["id"])
                for row in as_alternative
                if row["relation"] == RELATION_ALTERNATIVE
            }
            anchor_members = _group_members(conn, anchors)
            all_members = {
                member
                for group in (*members.values(), *anchor_members.values())
                for member in group
            }
            by_anchor: dict[tuple[str, str], list[dict[str, str]]] = {}
            for row in _relation_rows(conn, all_members, by_alternative=False):
                by_anchor.setdefault((row["src"], row["id"]), []).append(row)
    except (sqlite3.Error, OSError, ValueError):
        return {}

    result: dict[tuple[str, str], list[RelatedListing]] = {}
    for identity in wanted:
        own_group = set(members.get(identity) or [identity])
        found: dict[tuple[str, str], RelatedListing] = {}

        for member in sorted(own_group):
            for row in by_anchor.get(member, ()):
                _add_related(
                    found,
                    own_group,
                    _related(row, row["alt_src"], row["alt_id"], row["relation"]),
                )
        for row in by_listing.get(identity, ()):
            anchor = (row["src"], row["id"])
            if row["relation"] != RELATION_ALTERNATIVE:
                _add_related(
                    found,
                    own_group,
                    _related(row, anchor[0], anchor[1], RELATION_AMBIGUOUS),
                )
                continue
            for member in anchor_members.get(anchor) or [anchor]:
                _add_related(
                    found,
                    own_group,
                    _related(row, member[0], member[1], RELATION_CANONICAL),
                )
                for sibling in by_anchor.get(member, ()):
                    _add_related(
                        found,
                        own_group,
                        _related(
                            sibling,
                            sibling["alt_src"],
                            sibling["alt_id"],
                            sibling["relation"],
                        ),
                    )
        if found:
            result[identity] = sorted(
                found.values(), key=lambda item: (item.site, item.external_id)
            )
    return result


def vndb_dev_statuses(vn_ids: Sequence[str]) -> dict[str, int]:
    """VNDB's `devstatus` (0 finished, 1 in development, 2 cancelled) per VN.

    Read from the installed catalog's `vndb_vns.devstatus`. A catalog that
    is off, missing, unreadable or older than the column gives nothing, as
    do removed rows and rows without a status.
    """
    ids = sorted({str(v).strip().lower() for v in vn_ids if str(v).strip()})
    if not ids or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}
    statuses: dict[str, int] = {}
    try:
        with _catalog_reader(path) as conn:
            if "vndb_vns" not in _catalog_tables(conn) or "devstatus" not in (
                _table_columns(conn, "vndb_vns")
            ):
                return {}
            for offset in range(0, len(ids), 500):
                chunk = ids[offset : offset + 500]
                marks = ",".join("?" for _ in chunk)
                for vn_id, status in cast(
                    list[tuple[str, object]],
                    conn.execute(
                        "SELECT vn_id, devstatus FROM vndb_vns "
                        + f"WHERE removed_at IS NULL AND vn_id IN ({marks})",
                        chunk,
                    ).fetchall(),
                ):
                    if isinstance(status, int) and not isinstance(status, bool):
                        statuses[str(vn_id)] = status
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return statuses


_REMOVED_SOURCE_TABLES: dict[str, tuple[str, str]] = {
    "f95": ("f95_threads", "thread_id"),
    "lc": ("lc_threads", "thread_id"),
    "ryuugames": ("ryuu_posts", "post_id"),
    "dlsite": ("dlsite_works", "product_id"),
    "vndb": ("vndb_vns", "vn_id"),
    **_LATER_SITE_TABLES,
}


def unavailable_metadata_sources(
    identities: Sequence[tuple[str, str]],
) -> set[tuple[str, str]]:
    """Exact withdrawn or access-restricted listings, including own links."""
    unavailable = removed_catalog_sources(identities)
    lc_ids = [ext for site, ext in identities if site == "lc"]
    if lc_ids and not database.lc_plus_effective():
        unavailable.update(
            ("lc", ext)
            for ext, tier in lc_thread_tiers(lc_ids).items()
            if tier.casefold() == "premium"
        )
    return unavailable


def removed_catalog_sources(
    identities: Sequence[tuple[str, str]],
) -> set[tuple[str, str]]:
    """Return the `(site, id)` pairs whose catalog row has `removed_at` set.

    Checks all eight providers in one chunked read-only query per table. Returns an empty set when the catalog is off, missing or
    unreadable, and skips tables absent from an older snapshot.
    """
    if not identities or database.get_setting("catalog_enabled") == "0":
        return set()
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return set()

    by_site: dict[str, list[str]] = {}
    for site, ext_id in identities:
        site_clean = str(site or "").strip().lower()
        id_clean = str(ext_id or "").strip()
        if site_clean in _REMOVED_SOURCE_TABLES and id_clean:
            by_site.setdefault(site_clean, []).append(id_clean)
    if not by_site:
        return set()

    removed: set[tuple[str, str]] = set()
    try:
        with _catalog_reader(path) as conn:
            tables = _catalog_tables(conn)
            for site, raw_ids in by_site.items():
                table, key = _REMOVED_SOURCE_TABLES[site]
                if table not in tables or "removed_at" not in _table_columns(
                    conn, table
                ):
                    continue
                ids: Sequence[str | int] = (
                    sorted(set(raw_ids))
                    if site in {"dlsite", "vndb", "itch"}
                    else _sqlite_ids(raw_ids)
                )
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[tuple[object]],
                        conn.execute(
                            f"SELECT {key} FROM {table} "
                            + f"WHERE removed_at IS NOT NULL AND {key} IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for (row_id,) in rows:
                        removed.add((site, str(row_id)))
    except (sqlite3.Error, OSError, ValueError):
        return set()
    return removed


def catalog_source_versions(
    identities: Sequence[tuple[str, str]],
) -> dict[tuple[str, str], str]:
    """Individual versions when a group contains several version checkers."""
    if not identities or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}
    versions: dict[tuple[str, str], str] = {}
    try:
        with _catalog_reader(path) as conn:
            tables = _catalog_tables(conn)
            for site, (table, key) in _REMOVED_SOURCE_TABLES.items():
                ids = _sqlite_ids([value for kind, value in identities if kind == site])
                if (
                    not ids
                    or table not in tables
                    or not {"version", "removed_at"} <= _table_columns(conn, table)
                ):
                    continue
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    rows = cast(
                        list[tuple[int, str]],
                        conn.execute(
                            f"SELECT {key}, version FROM {table} WHERE removed_at IS NULL AND {key} IN ({marks})",
                            chunk,
                        ).fetchall(),
                    )
                    for row_id, version in rows:
                        versions[(site, str(row_id))] = str(version or "").strip()
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return versions


def _ryuu_featured(value: object) -> str:
    """A featured cover the builder kept, checked again: Ryuugames' own upload path."""
    text = _clean_text(value)
    return text if ryuu_cover_allowed(text) else ""


# --- Listing observations (enrich-community-provider-metadata) --------------
#
# Optional community evidence of one listing, read from the local catalog
# only. Every value belongs to that listing (its scope), never to the work or
# the game, and none takes part in field selection, version or update checks,
# entitlement or download decisions. A value the catalog does not hold is
# left out: absent means unknown, never "no".

# Keys an observation may hold, and what they mean:
OBSERVATION_KEYS: tuple[str, ...] = (
    "platforms",  # known platform names (windows, linux, mac, android, ios, web)
    "platform_text",  # the OS line as the listing writes it
    "release_date",  # the release date the listing states (ISO date)
    "thread_updated",  # F95's "Thread Updated" label (ISO date)
    "edited_at",  # when the F95 first post was last edited (UTC)
    "version_date",  # LC's "Latest Update" field (ISO date)
    "censored",  # "yes" or "no", only when stated clearly
    "translator",
    "translation",  # "machine", "fan" or "official": a hint from the listing's text
    "aliases",
    "original_language",  # Ryuugames: the one language marked official
    "official_languages",  # Ryuugames: several languages marked official
    "upload_language",  # Anime-Sharing: the uploader's prefix label
    "title_languages",  # Anime-Sharing: language words in the thread title
    "version",  # Anime-Sharing: the number of an explicit version marker
    "preview_url",  # a qualified list preview, only while remote images may load
    # Store facts (enrich-store-provider-metadata), DLsite and Steam:
    "languages",  # DLsite: languages its verified option codes name
    "language_support",  # Steam: [{language, interface, audio, subtitles}]
    "publishers",  # Steam: publishers, never the developer
    "series",  # DLsite series name or Steam franchises: a store series
    "creators",  # DLsite: credited roles ({role: [names]})
    "editions",  # DLsite: the product numbers of one edition group
    "translation_role",  # DLsite: "original" or "translation" (product link only)
    "translation_of",  # DLsite: the original product number of a translation
    "translations",  # DLsite: product numbers of translations of this work
    "translation_language",
    "review_score",  # Steam review category, 1 through 9
    "review_label",  # Steam's own review label ("Very Positive")
    "review_percent",  # Steam: percent positive, the original scale
    "review_count",
    "release_precision",  # Steam: day, month, quarter or year
    "release_planned",  # Steam: an upcoming app's planned period at that precision
    "coming_soon",  # Steam: True for an upcoming app
    "coming_soon_text",  # Steam's message for an upcoming app
    "original_release_date",  # Steam: the original release (ISO date)
    "early_access",  # Steam: True in early access
    "listing_updated",  # DLsite: the listing's last edit (not a file change)
    "file_date",  # DLsite: the content file's own date
    "file_type",
    "file_size",  # bytes
    "artwork",  # Steam: {role: url} from the optional gallery package
    # VNDB work and release evidence (enrich-vndb-metadata):
    "titles",  # [{lang, title, latin, official, main}]; the chosen title stays
    "platform_codes",  # VNDB's own platform codes, also those not in `platforms`
    "length",  # {category (1-5), minutes, votes}: VNDB's units
    "relations",  # [{vn_id, relation, official}]
    "cover",  # {width, height, content}: VNDB's cover facts
    "screenshot_content",  # {content class: count} from the optional gallery
    "releases",  # every release of the work (optional release package)
    "edition",  # facts of the releases a linked store listing names
    "release_conflicts",  # {field: [{value, release_ids}]} that releases disagree on
    "releases_observed_at",  # when the release generation was read
    "attribution",  # the data's source and license, for display
    "observed_at",  # when the catalog builder read these values
)


def _iso_text(value: object) -> str:
    text = _clean_text(value)
    return (
        text if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?", text) else ""
    )


def _set_text(target: dict[str, object], key: str, value: object) -> None:
    text = _clean_text(value)
    if text:
        target[key] = text


def _set_list(target: dict[str, object], key: str, value: object) -> None:
    items = [item.strip() for item in _strings(value) if item.strip()]
    if items:
        target[key] = list(dict.fromkeys(items))


def _set_date(target: dict[str, object], key: str, value: object) -> None:
    text = _iso_text(value)
    if text:
        target[key] = text


_CENSORED = frozenset({"yes", "no"})
_TRANSLATIONS = frozenset({"machine", "fan", "official"})


def _forum_observations(
    conn: sqlite3.Connection, site: str, ids: Sequence[str], lc_plus: bool
) -> dict[str, dict[str, object]]:
    detail_table = f"{site}_thread_details"
    thread_table = f"{site}_threads"
    tables = _catalog_tables(conn)
    if detail_table not in tables or thread_table not in tables:
        return {}
    numbers = _sqlite_ids(list(ids))
    if not numbers:
        return {}
    thread_columns = _table_columns(conn, thread_table)
    if "removed_at" not in thread_columns:
        return {}
    tier = (
        "t.tier AS tier, " if site == "lc" and "tier" in thread_columns else ""
    )  # i18n-ignore: SQL
    detail_columns = _table_columns(conn, detail_table)
    wanted = (
        "platforms",
        "os_text",
        "os",
        "released_at",
        "thread_updated_at",
        "edited_at",
        "version_date",
        "censored",
        "translator",
        "translation_hint",
        "fetched_at",
    )
    select = ", ".join(f"d.{name}" for name in wanted if name in detail_columns)
    if not select or "status" not in detail_columns:
        return {}
    results: dict[str, dict[str, object]] = {}
    for offset in range(0, len(numbers), 500):
        chunk = numbers[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT d.thread_id AS thread_id, {tier}{select} "
                + f"FROM {detail_table} d JOIN {thread_table} t ON t.thread_id = d.thread_id "
                + f"WHERE d.status = 'ok' AND t.removed_at IS NULL AND d.thread_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            if site == "lc" and data.get("tier") == "Premium" and not lc_plus:
                # A Plus thread's details stay with devices that have LC Plus.
                continue
            observed: dict[str, object] = {}
            _set_list(observed, "platforms", data.get("platforms"))
            if site == "f95":
                _set_text(observed, "platform_text", data.get("os_text"))
            else:
                names = [name for name in _strings(data.get("os")) if name.strip()]
                if names:
                    observed["platform_text"] = ", ".join(names)
            _set_date(observed, "release_date", data.get("released_at"))
            _set_date(observed, "thread_updated", data.get("thread_updated_at"))
            _set_date(observed, "edited_at", data.get("edited_at"))
            _set_date(observed, "version_date", data.get("version_date"))
            if (censored := _clean_text(data.get("censored"))) in _CENSORED:
                observed["censored"] = censored
            _set_text(observed, "translator", data.get("translator"))
            if (hint := _clean_text(data.get("translation_hint"))) in _TRANSLATIONS:
                observed["translation"] = hint
            if observed and (at := _clean_text(data.get("fetched_at"))):
                observed["observed_at"] = at
            if observed:
                results[str(data["thread_id"])] = observed
    return results


def _ryuu_observations(
    conn: sqlite3.Connection, ids: Sequence[str]
) -> dict[str, dict[str, object]]:
    if "ryuu_posts" not in _catalog_tables(conn):
        return {}
    numbers = _sqlite_ids(list(ids))
    columns = _table_columns(conn, "ryuu_posts")
    wanted = (
        "aliases",
        "released_at",
        "original_language",
        "official_languages",
        "translation",
        "last_seen",
    )
    select = ", ".join(name for name in wanted if name in columns)
    if not numbers or "removed_at" not in columns or select in ("", "last_seen"):
        return {}
    results: dict[str, dict[str, object]] = {}
    for offset in range(0, len(numbers), 500):
        chunk = numbers[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT post_id, {select} FROM ryuu_posts "
                + f"WHERE removed_at IS NULL AND post_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            observed: dict[str, object] = {}
            _set_list(observed, "aliases", data.get("aliases"))
            _set_date(observed, "release_date", data.get("released_at"))
            _set_text(observed, "original_language", data.get("original_language"))
            _set_list(observed, "official_languages", data.get("official_languages"))
            if (hint := _clean_text(data.get("translation"))) in _TRANSLATIONS:
                observed["translation"] = hint
            if observed and (at := _clean_text(data.get("last_seen"))):
                observed["observed_at"] = at
            if observed:
                results[str(data["post_id"])] = observed
    return results


def _listing_previews(
    conn: sqlite3.Connection, site: str, ids: Sequence[str]
) -> dict[str, str]:
    """The first allowed preview reference per listing (preview before
    thumbnail); {} without the optional table or an approved host."""
    if LISTING_PREVIEWS_TABLE not in _catalog_tables(conn):
        return {}
    if not set(LISTING_PREVIEW_COLUMNS) <= _table_columns(conn, LISTING_PREVIEWS_TABLE):
        return {}
    found: dict[str, dict[str, str]] = {}
    for offset in range(0, len(ids), 500):
        chunk = list(ids[offset : offset + 500])
        marks = ",".join("?" for _ in chunk)
        for listing_id, variant, url in cast(
            list[tuple[object, object, object]],
            conn.execute(
                f"SELECT id, variant, url FROM {LISTING_PREVIEWS_TABLE} "
                + f"WHERE src = ? AND id IN ({marks})",
                [site, *chunk],
            ).fetchall(),
        ):
            if (
                isinstance(variant, str)
                and isinstance(url, str)
                and variant in PREVIEW_VARIANTS
                and preview_url_allowed(site, url)
            ):
                found.setdefault(str(listing_id), {})[variant] = url
    return {
        listing_id: next(
            urls[variant] for variant in PREVIEW_VARIANTS if variant in urls
        )
        for listing_id, urls in found.items()
    }


def _animesharing_observations(
    conn: sqlite3.Connection, ids: Sequence[str], previews_allowed: bool
) -> dict[str, dict[str, object]]:
    if "animesharing_threads" not in _catalog_tables(conn):
        return {}
    numbers = _sqlite_ids(list(ids))
    columns = _table_columns(conn, "animesharing_threads")
    if not numbers or "removed_at" not in columns:
        return {}
    wanted = ("language", "title_languages", "version", "last_seen")
    select = "".join(f", {name}" for name in wanted if name in columns)
    found: dict[str, dict[str, object]] = {}
    seen: dict[str, str] = {}
    for offset in range(0, len(numbers), 500):
        chunk = numbers[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT thread_id{select} FROM animesharing_threads "
                + f"WHERE removed_at IS NULL AND thread_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            listing_id = str(data["thread_id"])
            observed: dict[str, object] = {}
            _set_text(observed, "upload_language", data.get("language"))
            _set_list(observed, "title_languages", data.get("title_languages"))
            _set_text(observed, "version", data.get("version"))
            found[listing_id] = observed
            seen[listing_id] = _clean_text(data.get("last_seen"))
    if previews_allowed and found:
        for listing_id, url in _listing_previews(
            conn, "animesharing", list(found)
        ).items():
            found[listing_id]["preview_url"] = url
    results: dict[str, dict[str, object]] = {}
    for listing_id, observed in found.items():
        if observed:
            if seen.get(listing_id):
                observed["observed_at"] = seen[listing_id]
            results[listing_id] = observed
    return results


def _json_value(value: object) -> object:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return cast(object, json.loads(value))
    except ValueError:
        return None


def _set_day(target: dict[str, object], key: str, value: object) -> None:
    """A store date ("2026-12-18 22:08:34" or an ISO date) as its day."""
    match = re.match(
        r"(\d{4}-\d{2}-\d{2})(?:[ T]\d{2}:\d{2}:\d{2}Z?)?$", _clean_text(value)
    )
    if match:
        target[key] = match.group(1)


_DLSITE_OBSERVED = (
    "released_at",
    "languages",
    "series_name",
    "translation_role",
    "translation_original",
    "translation_children",
    "translation_language",
    "creators",
    "platforms",
    "editions",
    "listing_updated_at",
    "file_date",
    "file_type",
    "file_size",
    "last_seen",
)
_DLSITE_PLATFORMS = {"pc": "windows", "android": "android", "ios": "ios"}
_TRANSLATION_ROLES = frozenset({"original", "translation"})


def _dlsite_observations(
    conn: sqlite3.Connection, ids: Sequence[str]
) -> dict[str, dict[str, object]]:
    """DLsite edition evidence. Product links are evidence only: they never
    move a purchase, a group or a user series."""
    if "dlsite_works" not in _catalog_tables(conn):
        return {}
    columns = _table_columns(conn, "dlsite_works")
    present = [name for name in _DLSITE_OBSERVED if name in columns]
    if "removed_at" not in columns or not set(present) - {"released_at", "last_seen"}:
        return {}
    keys = sorted({str(value).strip().upper() for value in ids if str(value).strip()})
    results: dict[str, dict[str, object]] = {}
    for offset in range(0, len(keys), 500):
        chunk = keys[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT product_id, {', '.join(present)} FROM dlsite_works "
                + f"WHERE removed_at IS NULL AND product_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            observed: dict[str, object] = {}
            _set_list(observed, "languages", data.get("languages"))
            if series := _clean_text(data.get("series_name")):
                observed["series"] = [series]
            role = _clean_text(data.get("translation_role"))
            if role in _TRANSLATION_ROLES:
                observed["translation_role"] = role
            _set_text(observed, "translation_of", data.get("translation_original"))
            _set_list(observed, "translations", data.get("translation_children"))
            _set_text(
                observed, "translation_language", data.get("translation_language")
            )
            creators = _json_value(data.get("creators"))
            if isinstance(creators, dict):
                credits: dict[str, list[str]] = {}
                for key, value in cast(dict[object, object], creators).items():
                    names = [
                        name.strip()
                        for name in (
                            cast(list[object], value) if isinstance(value, list) else []
                        )
                        if isinstance(name, str) and name.strip()
                    ]
                    if names:
                        credits[str(key)] = names
                if credits:
                    observed["creators"] = credits
            platforms = [
                _DLSITE_PLATFORMS[name]
                for name in _strings(data.get("platforms"))
                if name in _DLSITE_PLATFORMS
            ]
            if platforms:
                observed["platforms"] = list(dict.fromkeys(platforms))
            editions = _json_value(data.get("editions"))
            if isinstance(editions, list):
                kept: list[dict[str, object]] = []
                for entry in cast(list[object], editions):
                    if not isinstance(entry, dict):
                        continue
                    item = cast(dict[str, object], entry)
                    product = _clean_text(item.get("product_id"))
                    if not product:
                        continue
                    edition: dict[str, object] = {"product_id": product}
                    _set_text(edition, "label", item.get("label"))
                    languages = item.get("languages")
                    if isinstance(languages, list):
                        _set_list(edition, "languages", json.dumps(languages))
                    kept.append(edition)
                if len(kept) > 1:
                    observed["editions"] = kept
            _set_day(observed, "release_date", data.get("released_at"))
            _set_day(observed, "listing_updated", data.get("listing_updated_at"))
            _set_day(observed, "file_date", data.get("file_date"))
            _set_text(observed, "file_type", data.get("file_type"))
            size = data.get("file_size")
            if isinstance(size, int) and not isinstance(size, bool) and size > 0:
                observed["file_size"] = size
            if observed and (at := _clean_text(data.get("last_seen"))):
                observed["observed_at"] = at
            if observed:
                results[str(data["product_id"])] = observed
    return results


_STEAM_OBSERVED = (
    "released_at",
    "publishers",
    "franchises",
    "rating",
    "review_count",
    "review_label",
    "review_score",
    "release_precision",
    "release_planned",
    "coming_soon",
    "coming_soon_text",
    "original_released_at",
    "early_access",
    "languages",
    "platforms",
    "last_seen",
)
_STEAM_PLATFORMS = frozenset({"windows", "mac", "linux"})
_RELEASE_PRECISIONS = frozenset({"day", "month", "quarter", "year"})


def _steam_language_support(value: object) -> list[dict[str, object]]:
    support: list[dict[str, object]] = []
    if not isinstance(value, list):
        return support
    for entry in cast(list[object], value):
        if not isinstance(entry, dict):
            continue
        item = cast(dict[str, object], entry)
        name = _clean_text(item.get("language"))
        roles = {
            key: item.get(key) is True for key in ("interface", "audio", "subtitles")
        }
        if name and any(roles.values()):
            support.append({"language": name, **roles})
    return support


def _steam_observations(
    conn: sqlite3.Connection, ids: Sequence[str], artwork_allowed: bool
) -> dict[str, dict[str, object]]:
    """Typed Steam store facts. Store data never implies a purchase, a build
    version or a managed installation."""
    if "steam_apps" not in _catalog_tables(conn):
        return {}
    columns = _table_columns(conn, "steam_apps")
    present = [name for name in _STEAM_OBSERVED if name in columns]
    numbers = _sqlite_ids(list(ids))
    if "removed_at" not in columns or not numbers or not present:
        return {}
    results: dict[str, dict[str, object]] = {}
    for offset in range(0, len(numbers), 500):
        chunk = numbers[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT app_id, {', '.join(present)} FROM steam_apps "
                + f"WHERE removed_at IS NULL AND app_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            observed: dict[str, object] = {}
            _set_list(observed, "publishers", data.get("publishers"))
            _set_list(observed, "series", data.get("franchises"))
            support = _steam_language_support(_json_value(data.get("languages")))
            if support:
                observed["language_support"] = support
            platforms = [
                name
                for name in _strings(data.get("platforms"))
                if name in _STEAM_PLATFORMS
            ]
            if platforms:
                observed["platforms"] = platforms
            percent = data.get("rating")
            count = data.get("review_count")
            if (
                isinstance(percent, int | float)
                and not isinstance(percent, bool)
                and isinstance(count, int)
                and count > 0
            ):
                score = data.get("review_score")
                if isinstance(score, int) and 1 <= score <= 9:
                    observed["review_score"] = score
                observed["review_percent"] = round(float(percent))
                observed["review_count"] = count
                _set_text(observed, "review_label", data.get("review_label"))
            _set_day(observed, "release_date", data.get("released_at"))
            precision = _clean_text(data.get("release_precision"))
            if precision in _RELEASE_PRECISIONS:
                observed["release_precision"] = precision
                _set_text(observed, "release_planned", data.get("release_planned"))
            if data.get("coming_soon") == 1:
                observed["coming_soon"] = True
                _set_text(observed, "coming_soon_text", data.get("coming_soon_text"))
            if data.get("early_access") == 1:
                observed["early_access"] = True
            _set_day(
                observed, "original_release_date", data.get("original_released_at")
            )
            if observed and (at := _clean_text(data.get("last_seen"))):
                observed["observed_at"] = at
            if observed:
                results[str(data["app_id"])] = observed
    if artwork_allowed and results:
        art = store_gallery("steam", list(results), GALLERY_ART_ROLES)
        for listing_id, refs in art.items():
            if listing_id in results:
                results[listing_id]["artwork"] = {
                    ref.get("role", ""): ref["url"] for ref in refs if ref.get("role")
                }
    return results


def store_gallery(
    provider: str, listing_ids: Sequence[str], roles: Sequence[str]
) -> dict[str, list[GalleryReference]]:
    """Store and VNDB references of the given roles from the optional
    gallery package, by listing ID; {} when optional data is off or no
    package matches the installed core. Never a request."""
    from core.catalog_packages import gallery_references

    if (
        provider not in ("dlsite", "steam", "vndb", "itch")
        or database.get_setting("catalog_enabled") == "0"
        or database.get_setting(CATALOG_OPTIONAL_SETTING) != "true"
    ):
        return {}
    return gallery_references(
        str(Path(database.DB_PATH).parent), provider, listing_ids, roles
    )


def store_screenshots(provider: str, listing_id: str) -> list[str] | None:
    """A store listing's screenshots (Steam: all-ages and mature, in Steam's
    order; DLsite: samples) from the optional gallery package, or None."""
    refs = store_gallery(
        provider,
        [listing_id],
        (GALLERY_ROLE_SCREENSHOT, GALLERY_ROLE_SCREENSHOT_MATURE),
    )
    key = listing_id.strip().upper() if provider == "dlsite" else listing_id.strip()
    found = refs.get(key)
    return [ref["url"] for ref in found] if found else None


_VNDB_OBSERVED = (
    "aliases",
    "titles",
    "platforms",
    "length",
    "length_minutes",
    "length_votes",
    "relations",
    "cover_url",
    "cover_width",
    "cover_height",
    "cover_sexual",
    "cover_violence",
    "cover_votecount",
    "last_seen",
)
# VNDB platform codes with a wLib platform name; others keep their code.
_VNDB_PLATFORMS = {
    "win": "windows",
    "lin": "linux",
    "mac": "mac",
    "and": "android",
    "ios": "ios",
    "web": "web",
}
VNDB_ATTRIBUTION = "VNDB (vndb.org), Open Database License"  # i18n-ignore: the source's own name and licence
# Release values that can differ between releases of one work.
_RELEASE_CONFLICT_FIELDS = ("engine",)


def _list_of(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def _dicts_of(value: object) -> list[dict[str, object]]:
    return [
        cast(dict[str, object], item)
        for item in _list_of(value)
        if isinstance(item, dict)
    ]


def _vndb_titles(value: object) -> list[dict[str, object]]:
    titles: list[dict[str, object]] = []
    for item in _dicts_of(_json_value(value)):
        lang, title = _clean_text(item.get("lang")), _clean_text(item.get("title"))
        if not lang or not title:
            continue
        entry: dict[str, object] = {"lang": lang, "title": title}
        _set_text(entry, "latin", item.get("latin"))
        official = item.get("official")
        if isinstance(official, bool):
            entry["official"] = official
        entry["main"] = item.get("main") is True
        titles.append(entry)
    return titles


def _vndb_relations(value: object) -> list[dict[str, object]]:
    relations: list[dict[str, object]] = []
    for item in _dicts_of(_json_value(value)):
        vn_id = _clean_text(item.get("vn_id"))
        relation = _clean_text(item.get("relation"))
        if not re.fullmatch(r"v\d+", vn_id) or not relation:
            continue
        entry: dict[str, object] = {"vn_id": vn_id, "relation": relation}
        official = item.get("official")
        if isinstance(official, bool):
            entry["official"] = official
        relations.append(entry)
    return relations


def _positive_int(value: object) -> int | None:
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
        else None
    )


def _vndb_release(
    record: Mapping[str, object], vn_id: str, dlsite_ids: set[str], steam_ids: set[str]
) -> dict[str, object]:
    """One release as the lookup shows it. `compatible` is True when a
    store listing of the same game names this release."""
    release: dict[str, object] = {
        "release_id": _clean_text(record.get("release_id")),
        "title": _clean_text(record.get("title")),
    }
    _set_text(release, "released", record.get("released"))
    rtype = _clean_text(record.get("rtype"))
    if rtype in ("trial", "partial", "complete"):
        release["rtype"] = rtype
    minage = record.get("minage")
    if isinstance(minage, int) and not isinstance(minage, bool):
        release["minage"] = minage
    for flag in ("patch", "official", "freeware", "uncensored", "has_ero"):
        value = record.get(flag)
        if isinstance(value, bool):
            release[flag] = value
    _set_text(release, "engine", record.get("engine"))
    voiced = record.get("voiced")
    if voiced in (1, 2, 3, 4):
        release["voiced"] = voiced
    _set_list(release, "platforms", record.get("platforms"))
    languages: list[dict[str, object]] = []
    for item in _dicts_of(record.get("languages")):
        lang = _clean_text(item.get("lang"))
        if lang:
            entry: dict[str, object] = {"lang": lang, "main": item.get("main") is True}
            mtl = item.get("mtl")
            if isinstance(mtl, bool):
                entry["mtl"] = mtl
            languages.append(entry)
    if languages:
        release["languages"] = languages
    producers = _dicts_of(record.get("producers"))
    for role, key in (("developer", "developers"), ("publisher", "publishers")):
        names = [
            name
            for item in producers
            if item.get(role) is True and (name := _clean_text(item.get("name")))
        ]
        if names:
            release[key] = list(dict.fromkeys(names))
    image_types = [
        kind
        for item in _dicts_of(record.get("images"))
        if (not item.get("vn") or item.get("vn") == vn_id)
        and (kind := _clean_text(item.get("type")))
    ]
    if image_types:
        release["image_types"] = list(dict.fromkeys(image_types))
    stores = {
        str(value).strip().upper() for value in _list_of(record.get("dlsite_ids"))
    }
    apps = {str(value).strip() for value in _list_of(record.get("steam_ids"))}
    release["compatible"] = bool(stores & dlsite_ids or apps & steam_ids)
    return release


def _release_conflicts(
    releases: Sequence[Mapping[str, object]],
) -> dict[str, list[dict[str, object]]]:
    """Fields whose known values differ between releases, each value with
    the releases that state it. Unknown values take no part."""
    conflicts: dict[str, list[dict[str, object]]] = {}
    for name in _RELEASE_CONFLICT_FIELDS:
        by_value: dict[str, list[str]] = {}
        for release in releases:
            value = _clean_text(release.get(name))
            if value:
                by_value.setdefault(value, []).append(str(release.get("release_id")))
        if len(by_value) > 1:
            conflicts[name] = [
                {"value": value, "release_ids": ids}
                for value, ids in sorted(by_value.items())
            ]
    return conflicts


def _release_edition(releases: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Facts of the compatible releases (those a linked store listing names),
    each only when those releases agree. Empty without such a release."""
    chosen = [release for release in releases if release.get("compatible") is True]
    if not chosen:
        return {}
    edition: dict[str, object] = {
        "release_ids": [str(release.get("release_id")) for release in chosen]
    }
    for name in _RELEASE_CONFLICT_FIELDS:
        values = {
            value for release in chosen if (value := _clean_text(release.get(name)))
        }
        if len(values) == 1 and all(
            _clean_text(release.get(name)) for release in chosen
        ):
            edition[name] = values.pop()
    return edition


def _vndb_observations(
    conn: sqlite3.Connection,
    ids: Sequence[str],
    store_ids: Mapping[str, Sequence[str]],
    optional_allowed: bool,
) -> dict[str, dict[str, object]]:
    """VNDB work observations from the core, and release evidence and
    screenshot classes from the optional packages. Each release keeps its
    own scope: a release fact becomes an edition fact only for a release a
    linked DLsite or Steam listing of the same game names."""
    if "vndb_vns" not in _catalog_tables(conn):
        return {}
    columns = _table_columns(conn, "vndb_vns")
    present = [name for name in _VNDB_OBSERVED if name in columns]
    keys = sorted({str(value).strip().lower() for value in ids if str(value).strip()})
    if "removed_at" not in columns or not keys:
        return {}
    results: dict[str, dict[str, object]] = {}
    for offset in range(0, len(keys), 500):
        chunk = keys[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        selected = ", ".join(["vn_id", *present])
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"SELECT {selected} FROM vndb_vns "
                + f"WHERE removed_at IS NULL AND vn_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for row in rows:
            data = {name: cast(object, row[name]) for name in row.keys()}
            results[str(data["vn_id"])] = _vndb_work(data)
    if optional_allowed and results:
        _add_vndb_packages(results, sorted(results), store_ids)
    for vn_id in list(results):
        if results[vn_id]:
            results[vn_id]["attribution"] = VNDB_ATTRIBUTION
        else:
            del results[vn_id]
    return results


def _vndb_work(data: Mapping[str, object]) -> dict[str, object]:
    """The core observations of one VN; an older snapshot gives none."""
    observed: dict[str, object] = {}
    _set_list(observed, "aliases", data.get("aliases"))
    if titles := _vndb_titles(data.get("titles")):
        observed["titles"] = titles
    codes = [code.strip() for code in _strings(data.get("platforms")) if code.strip()]
    if codes:
        observed["platform_codes"] = codes
        named = [_VNDB_PLATFORMS[code] for code in codes if code in _VNDB_PLATFORMS]
        if named:
            observed["platforms"] = list(dict.fromkeys(named))
    length: dict[str, object] = {}
    category = data.get("length")
    if isinstance(category, int) and 1 <= category <= 5:
        length["category"] = category
    if minutes := _positive_int(data.get("length_minutes")):
        length["minutes"] = minutes
        votes = data.get("length_votes")
        if isinstance(votes, int) and votes >= 0:
            length["votes"] = votes
    if length:
        observed["length"] = length
    if relations := _vndb_relations(data.get("relations")):
        observed["relations"] = relations
    if _clean_text(data.get("cover_url")) and "cover_votecount" in data:
        cover: dict[str, object] = {
            "content": vndb_image_content(
                data.get("cover_sexual"),
                data.get("cover_violence"),
                data.get("cover_votecount"),
            )
        }
        width = _positive_int(data.get("cover_width"))
        height = _positive_int(data.get("cover_height"))
        if width and height:
            cover["width"], cover["height"] = width, height
        observed["cover"] = cover
    if observed and (at := _clean_text(data.get("last_seen"))):
        observed["observed_at"] = at
    return observed


def _add_vndb_packages(
    results: dict[str, dict[str, object]],
    vn_ids: Sequence[str],
    store_ids: Mapping[str, Sequence[str]],
) -> None:
    """Screenshot classes and release evidence from the optional packages.
    A missing package adds nothing; the core observations stay."""
    from core.catalog_packages import release_evidence

    shots = store_gallery(
        "vndb",
        vn_ids,
        (
            GALLERY_ROLE_SCREENSHOT,
            GALLERY_ROLE_SCREENSHOT_MATURE,
            GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
        ),
    )
    for vn_id, refs in shots.items():
        counts: dict[str, int] = {}
        for ref in refs:
            content = ref.get("content", VNDB_CONTENT_UNCLASSIFIED)
            counts[content] = counts.get(content, 0) + 1
        if counts and vn_id in results:
            results[vn_id]["screenshot_content"] = counts
    evidence, observed_at = release_evidence(
        str(Path(database.DB_PATH).parent), "vndb", vn_ids
    )
    dlsite_ids = {str(value).strip().upper() for value in store_ids.get("dlsite", ())}
    steam_ids = {str(value).strip() for value in store_ids.get("steam", ())}
    for vn_id, records in evidence.items():
        if vn_id not in results:
            continue
        releases = [
            _vndb_release(record, vn_id, dlsite_ids, steam_ids) for record in records
        ]
        releases = [release for release in releases if release.get("release_id")]
        if not releases:
            continue
        observed = results[vn_id]
        observed["releases"] = releases
        if edition := _release_edition(releases):
            observed["edition"] = edition
        if conflicts := _release_conflicts(releases):
            observed["release_conflicts"] = conflicts
        if observed_at:
            observed["releases_observed_at"] = observed_at


def catalog_listing_observations(
    identities: Sequence[tuple[str, str]],
    *,
    lc_plus: bool | None = None,
    active_stores: set[tuple[str, str]] | None = None,
) -> dict[tuple[str, str], dict[str, object]]:
    """Optional community observations per listing (`OBSERVATION_KEYS`).

    F95 and LC first-post labels, Ryuugames INFO observations and
    Anime-Sharing title evidence, read in batches from the local catalog.
    Sites turned off give nothing, an LC Plus thread gives nothing without LC
    Plus, and a preview reference is given only when it passes the approved
    hosts again and remote images may load (not under Local only). Never
    sends a request. Returns `{}` when the catalog is off, missing or
    unreadable; an older snapshot without the columns gives `{}` for them.
    """
    from core.source_choices import current_policy

    if not identities or database.get_setting("catalog_enabled") == "0":
        return {}
    path = Path(database.DB_PATH).parent / CATALOG_FILE
    if not path.is_file():
        return {}
    policy = current_policy()
    by_site: dict[str, list[str]] = {}
    for site, external_id in identities:
        key = str(site or "").strip().lower()
        ext = str(external_id or "").strip()
        if key and ext and policy.site_enabled(key):
            _ = by_site.setdefault(key, [])
            if ext not in by_site[key]:
                by_site[key].append(ext)
    if "lc" in by_site and not lewdcorner.setting_enabled(
        database.get_setting("lc_enabled")
    ):
        del by_site["lc"]
    if not by_site:
        return {}
    plus = (
        database.lc_plus_effective()
        if lc_plus is None and "lc" in by_site
        else bool(lc_plus)
    )
    results: dict[tuple[str, str], dict[str, object]] = {}
    try:
        with _catalog_reader(path) as conn:
            conn.row_factory = sqlite3.Row
            for site, ids in by_site.items():
                if site in ("f95", "lc"):
                    found = _forum_observations(conn, site, ids, plus)
                elif site == "ryuugames":
                    found = _ryuu_observations(conn, ids)
                elif site == "animesharing":
                    found = _animesharing_observations(
                        conn, ids, policy.automatic_game_network_allowed
                    )
                elif site == "dlsite":
                    found = _dlsite_observations(conn, ids)
                elif site == "steam":
                    found = _steam_observations(
                        conn, ids, policy.automatic_game_network_allowed
                    )
                elif site == "vndb":
                    found = _vndb_observations(
                        conn,
                        ids,
                        {
                            store: [
                                value
                                for value in by_site.get(store, [])
                                if active_stores is None
                                or (store, value) in active_stores
                            ]
                            for store in ("dlsite", "steam")
                        },
                        database.get_setting(CATALOG_OPTIONAL_SETTING) == "true",
                    )
                else:
                    continue
                for listing_id, observed in found.items():
                    results[(site, listing_id)] = observed
    except (sqlite3.Error, OSError, ValueError):
        return {}
    return results
