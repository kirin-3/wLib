# SPDX-License-Identifier: GPL-3.0-or-later
"""The two builder databases: `catalog.sqlite` (published) and `state.sqlite` (private)."""

import json
import os
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NamedTuple, cast

from core.catalog_format import META_SCHEMA_VERSION, SCHEMA_VERSION

CATALOG_FILE = "catalog.sqlite"
STATE_FILE = "state.sqlite"
# Request lanes: `fresh` checks for changes, `background` sweeps and backfills.
LANE_FRESH = "fresh"
LANE_BACKGROUND = "background"
# kv key (per pacer key) of a pause's end time and reason.
PAUSE_KEY = "paused_until"
# `origin` of rows and details copied from an Atlas database.
IMPORT_ORIGIN = "import"
# `origin` of links from Japanese aliases, the weakest kind.
ALIAS_ORIGIN = "alias"
# Version of the developer-ID kinds kept from first posts. Details stored with
# an older version are read again (2 added DLsite and FANZA work IDs).
IDS_VERSION = 2
# A GLOB pattern for text with kana or CJK ideographs.
JAPANESE_GLOB = "*[\u3040-\u30ff\u3400-\u9fff]*"
# Version of the images taken from LC thread pages. Plus threads, and Free
# threads without a cover, whose page was read before it (`screens_version`
# lower) are read once again.
SCREENS_VERSION = 1

# `origin` is set on rows imported from elsewhere (NULL when the source
# itself listed it). Imported rows are never marked removed; the first time
# the source lists one, it becomes an ordinary row.
_SEEN_COLUMNS = """
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    removed_at TEXT,
    origin TEXT
"""

# Optional first-post labels (enrich-community-provider-metadata). Rows read
# before they existed keep NULL ("unknown") until the thread's next normal
# read; adding them sends no page back to the queue.
F95_LABEL_COLUMNS: dict[str, str] = {
    # OS line as written, and its known platform names (forum_fields.PLATFORMS).
    "os_text": "TEXT",
    "platforms": "TEXT NOT NULL DEFAULT '[]'",
    # "Release Date" as written and as an ISO date: the release the post states.
    "release_text": "TEXT",
    "released_at": "TEXT",
    # "Thread Updated" as written and as an ISO date: the uploader's label.
    "thread_updated_text": "TEXT",
    "thread_updated_at": "TEXT",
    # When the first post was last edited (UTC), from its "Last edited" time.
    "edited_at": "TEXT",
    # "Censored" as written, and 'yes' / 'no' when the text is clear.
    "censored_text": "TEXT",
    "censored": "TEXT",
    "translator": "TEXT",
    # 'machine', 'fan' or 'official' from the language or translator text: a hint.
    "translation_hint": "TEXT",
}
LC_LABEL_COLUMNS: dict[str, str] = {
    "platforms": "TEXT NOT NULL DEFAULT '[]'",
    # The "Latest Update" field (`dateversionrelease`) as shown and as an ISO date.
    "version_date_text": "TEXT",
    "version_date": "TEXT",
    # The `warning` custom field: its label and value as shown. Fixtures label
    # it "Allow others to update?", so it is not read as a content warning.
    "warning_label": "TEXT",
    "warning_text": "TEXT",
    "translation_hint": "TEXT",
}


# Optional DLsite edition evidence (enrich-store-provider-metadata). Batch
# columns come from `product/info/ajax`, the others from `product.json`
# (sources/dlsite_details.py). NULL means not read yet, never "none".
DLSITE_EVIDENCE_COLUMNS: dict[str, str] = {
    # Every option code as written, and the languages the verified codes name.
    "options": "TEXT",
    "languages": "TEXT",
    # DLsite's series ("title") ID and name; never a user series.
    "series_id": "TEXT",
    "series_name": "TEXT",
    # Translation links between product numbers: evidence, not group identity.
    "translation_role": "TEXT",
    "translation_original": "TEXT",
    "translation_parent": "TEXT",
    "translation_children": "TEXT",
    "translation_language": "TEXT",
    # From product.json: credited roles ({role: [names]}), platforms, the
    # editions of one edition group ([{product_id, label, languages, order}]).
    "creators": "TEXT",
    "platforms": "TEXT",
    "editions": "TEXT",
    # Listing edit time (`update_date`), and the content file's own date,
    # type and size. A listing edit alone is no file revision.
    "listing_updated_at": "TEXT",
    "file_date": "TEXT",
    "file_type": "TEXT",
    "file_size": "INTEGER",
    # The language of the read short description ('en', 'ja', 'ko', 'zh' or
    # 'und'), and when the full details were read (the enrichment queue).
    "description_language": "TEXT",
    "details_checked_at": "TEXT",
}


# Optional Steam store facts (enrich-store-provider-metadata). The first
# GetItems pass fills the review, franchise, release and asset columns; the
# second pass, for kept apps only, fills `languages` and `platforms`.
STEAM_FACT_COLUMNS: dict[str, str] = {
    # Steam's review scale (1-9) and its label, beside `rating` (percent).
    "review_score": "INTEGER",
    "review_label": "TEXT",
    "franchises": "TEXT",
    # `assets.last_modified`: the revision staged artwork is bound to.
    "asset_revision": "TEXT",
    # 'day', 'month', 'quarter' or 'year'; the planned period of an upcoming
    # app at that precision; its store message. `released_at` holds only a
    # real (or fully shown planned) day, never a placeholder.
    "release_precision": "TEXT",
    "release_planned": "TEXT",
    "coming_soon": "INTEGER",
    "coming_soon_text": "TEXT",
    "original_released_at": "TEXT",
    "early_access": "INTEGER",
    # [{language, interface, audio, subtitles}] and ["windows", "mac", "linux"].
    "languages": "TEXT",
    "platforms": "TEXT",
    "extras_checked_at": "TEXT",
}


# VNDB work observations (enrich-vndb-metadata), filled by the `vn` pages.
# JSON lists keep VNDB's roles; NULL means not read yet or not given, never
# "none". Cover scores are VNDB's vote averages (0 to 2) and vote count.
VNDB_WORK_COLUMNS: dict[str, str] = {
    "aliases": "TEXT",
    # [{lang, title, latin, official, main}]; `title` keeps the chosen title.
    "titles": "TEXT",
    # ["ja", "en"]: the languages the work is available in, as VNDB's codes.
    # `olang` stays the original language.
    "languages": "TEXT",
    "platforms": "TEXT",
    # VNDB's 1-5 length category, the average play time and its votes.
    "length": "INTEGER",
    "length_minutes": "INTEGER",
    "length_votes": "INTEGER",
    # [{vn_id, relation, official}], VNDB's relation names.
    "relations": "TEXT",
    "cover_width": "INTEGER",
    "cover_height": "INTEGER",
    "cover_sexual": "REAL",
    "cover_violence": "REAL",
    "cover_votecount": "INTEGER",
    # The digest staged screenshots are bound to (optional gallery package).
    "asset_revision": "TEXT",
}


def _column_sql(columns: Mapping[str, str]) -> str:
    return ",\n    ".join(f"{name} {kind}" for name, kind in columns.items())


_F95_LABEL_COLUMNS = _column_sql(F95_LABEL_COLUMNS)
_LC_LABEL_COLUMNS = _column_sql(LC_LABEL_COLUMNS)

CATALOG_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS f95_threads (
    thread_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    creator TEXT,
    version TEXT,
    updated_at TEXT,
    ts INTEGER,
    views INTEGER,
    likes INTEGER,
    rating REAL,
    prefixes TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    cover_url TEXT,
    screens TEXT,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
CREATE TABLE IF NOT EXISTS dlsite_works (
    product_id TEXT PRIMARY KEY,
    site TEXT,
    title TEXT NOT NULL,
    title_en TEXT,
    circle_id TEXT,
    circle TEXT,
    circle_en TEXT,
    work_type TEXT,
    age_category INTEGER,
    genres TEXT NOT NULL DEFAULT '[]',
    genres_en TEXT,
    released_at TEXT,
    cover_url TEXT,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
CREATE TABLE IF NOT EXISTS ryuu_posts (
    post_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    raw_title TEXT NOT NULL,
    developer TEXT,
    version TEXT,
    categories TEXT NOT NULL DEFAULT '[]',
    rj_codes TEXT NOT NULL DEFAULT '[]',
    steam_ids TEXT NOT NULL DEFAULT '[]',
    vndb_ids TEXT NOT NULL DEFAULT '[]',
    published_at TEXT,
    updated_at TEXT,
    cover_url TEXT,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
CREATE TABLE IF NOT EXISTS vndb_vns (
    vn_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    alttitle TEXT,
    developers TEXT NOT NULL DEFAULT '[]',
    released TEXT,
    olang TEXT,
    tags TEXT NOT NULL DEFAULT '[]',
    cover_url TEXT,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
CREATE TABLE IF NOT EXISTS vndb_releases (
    release_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    released TEXT,
    vn_ids TEXT NOT NULL DEFAULT '[]',
    dlsite_ids TEXT NOT NULL DEFAULT '[]',
    steam_ids TEXT NOT NULL DEFAULT '[]',
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
-- Steam games: adult apps (content descriptor 3) and apps other entries name.
-- `rating` is the percent of positive reviews; `tag_ids` and `descriptor_ids`
-- are Steam's numeric IDs.
CREATE TABLE IF NOT EXISTS steam_apps (
    app_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    developers TEXT NOT NULL DEFAULT '[]',
    publishers TEXT NOT NULL DEFAULT '[]',
    released_at TEXT,
    cover_url TEXT,
    header_url TEXT,
    description TEXT,
    rating REAL,
    review_count INTEGER,
    tag_ids TEXT NOT NULL DEFAULT '[]',
    descriptor_ids TEXT NOT NULL DEFAULT '[]',
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
-- itch.io games: the NSFW browse feed and the games F95 and LC posts name.
-- `id` is `creator/game` in lower case, as `post_ids` states it.
CREATE TABLE IF NOT EXISTS itch_games (
    id TEXT PRIMARY KEY,
    itch_id INTEGER,
    title TEXT NOT NULL,
    developers TEXT NOT NULL DEFAULT '[]',
    cover_url TEXT,
    description TEXT,
    tag_slugs TEXT NOT NULL DEFAULT '[]',
    platforms TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT,
    created_at TEXT,
    nsfw INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
-- Anime-Sharing "Hentai Games" threads, read from the list pages only.
-- Codes come from the title; threads without a code are not stored.
CREATE TABLE IF NOT EXISTS animesharing_threads (
    thread_id INTEGER PRIMARY KEY,
    raw_title TEXT NOT NULL,
    title TEXT NOT NULL,
    maker TEXT,
    posted_on TEXT,
    language TEXT,
    dlsite_codes TEXT NOT NULL DEFAULT '[]',
    fanza_codes TEXT NOT NULL DEFAULT '[]',
    version_text TEXT,
    last_post_at TEXT,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
CREATE TABLE IF NOT EXISTS links (
    src_a TEXT NOT NULL,
    id_a TEXT NOT NULL,
    src_b TEXT NOT NULL,
    id_b TEXT NOT NULL,
    origin TEXT NOT NULL,
    PRIMARY KEY (src_a, id_a, src_b, id_b, origin)
);
CREATE INDEX IF NOT EXISTS links_b ON links (src_b, id_b);
CREATE TABLE IF NOT EXISTS f95_tag_names (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tag_map (
    site TEXT NOT NULL,
    tag_id TEXT NOT NULL,
    name TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    PRIMARY KEY (site, tag_id, action, target)
);
CREATE TABLE IF NOT EXISTS f95_prefix_names (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT
);
-- First-post details of F95 threads; `thread_ts` is the feed `ts` when the
-- page was read, so a newer `ts` in f95_threads means the thread changed.
-- `kept_after_failure` means this row's details came from an earlier read.
CREATE TABLE IF NOT EXISTS f95_thread_details (
    thread_id INTEGER PRIMARY KEY,
    thread_ts INTEGER,
    fetched_at TEXT NOT NULL,
    status TEXT NOT NULL,
    overview TEXT,
    rating_count INTEGER,
    rating_count_attempted INTEGER NOT NULL DEFAULT 0,
    original_title TEXT,
    aliases TEXT NOT NULL DEFAULT '[]',
    language TEXT,
    languages TEXT NOT NULL DEFAULT '[]',
    external_ids TEXT NOT NULL DEFAULT '{{}}',
    kept_after_failure INTEGER NOT NULL DEFAULT 0,
    ids_version INTEGER NOT NULL DEFAULT 0,
    {_F95_LABEL_COLUMNS}
);
-- LewdCorner threads from the latest-updates feed (or an Atlas import).
-- `tier` is 'Premium' for a LewdCorner Plus thread and 'Free' otherwise.
CREATE TABLE IF NOT EXISTS lc_threads (
    thread_id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    creator TEXT,
    version TEXT,
    updated_at TEXT,
    ts INTEGER,
    node_id INTEGER,
    tier TEXT NOT NULL DEFAULT 'Free',
    prefixes TEXT NOT NULL DEFAULT '[]',
    tags TEXT NOT NULL DEFAULT '[]',
    platforms TEXT NOT NULL DEFAULT '[]',
    cover_url TEXT,
    screens TEXT NOT NULL DEFAULT '[]',
    views INTEGER,
    likes INTEGER,
    rating REAL,
    url TEXT NOT NULL,
    {_SEEN_COLUMNS}
);
-- LC prefix names by ID. Never cleared: the feed names prefixes inline, and
-- LC uses some names on two IDs.
CREATE TABLE IF NOT EXISTS lc_prefix_names (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
-- First-post details of LC threads, like f95_thread_details. `release_text`
-- is the release date as shown; `released_at` is its ISO date when it parses.
-- `origin = 'import'` marks values copied from Atlas, which the crawler
-- replaces; `thread_ts` NULL means LC's own page was never read.
CREATE TABLE IF NOT EXISTS lc_thread_details (
    thread_id INTEGER PRIMARY KEY,
    thread_ts INTEGER,
    fetched_at TEXT NOT NULL,
    status TEXT NOT NULL,
    overview TEXT,
    developer TEXT,
    release_text TEXT,
    released_at TEXT,
    language TEXT,
    languages TEXT NOT NULL DEFAULT '[]',
    os TEXT NOT NULL DEFAULT '[]',
    external_ids TEXT NOT NULL DEFAULT '{{}}',
    origin TEXT,
    kept_after_failure INTEGER NOT NULL DEFAULT 0,
    ids_version INTEGER NOT NULL DEFAULT 0,
    screens_version INTEGER NOT NULL DEFAULT 0,
    {_LC_LABEL_COLUMNS}
);
-- One row per current catalog entry: the group of entries that are the
-- same game across sites (see catalog_server/groups.py). Rebuilt each run.
CREATE TABLE IF NOT EXISTS game_groups (
    src TEXT NOT NULL,
    id TEXT NOT NULL,
    group_key TEXT NOT NULL,
    PRIMARY KEY (src, id)
);
CREATE INDEX IF NOT EXISTS game_groups_key ON game_groups (group_key);
-- Exact listings of a group member's work outside its group (older
-- Anime-Sharing threads, forum threads that state one work). Rebuilt with
-- game_groups; see core/catalog_format.py.
CREATE TABLE IF NOT EXISTS listing_relations (
    src TEXT NOT NULL,
    id TEXT NOT NULL,
    alt_src TEXT NOT NULL,
    alt_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    evidence TEXT NOT NULL,
    language TEXT,
    edition TEXT,
    PRIMARY KEY (src, id, alt_src, alt_id)
);
CREATE INDEX IF NOT EXISTS listing_relations_alt ON listing_relations (alt_src, alt_id);
-- Qualified list preview references (see core/catalog_format.py). Empty
-- while no provider is qualified; thread tables keep their URL-only rule.
CREATE TABLE IF NOT EXISTS listing_previews (
    src TEXT NOT NULL,
    id TEXT NOT NULL,
    variant TEXT NOT NULL,
    url TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (src, id, variant)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS request_log (
    id INTEGER PRIMARY KEY,
    site TEXT NOT NULL,
    at REAL NOT NULL,
    status INTEGER,
    -- `fresh` (changes since the last check) or `background` (sweeps, backfills).
    lane TEXT NOT NULL DEFAULT 'fresh'
);
CREATE INDEX IF NOT EXISTS request_log_site_at ON request_log (site, at);
-- What a site answered when a request failed (never published), so the cause
-- can be looked up later. `status` is NULL without an answer; `headers` is JSON.
CREATE TABLE IF NOT EXISTS request_errors (
    id INTEGER PRIMARY KEY,
    site TEXT NOT NULL,
    at REAL NOT NULL,
    status INTEGER,
    reason TEXT NOT NULL,
    url TEXT NOT NULL,
    headers TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS request_errors_site ON request_errors (site, id);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    published TEXT,
    tag_map TEXT
);
CREATE TABLE IF NOT EXISTS run_sources (
    run_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    requests INTEGER NOT NULL DEFAULT 0,
    detail TEXT,
    PRIMARY KEY (run_id, source)
);
-- DLsite IDs a listing showed that are not adult, so incremental runs treat
-- them as known instead of fetching their details again.
CREATE TABLE IF NOT EXISTS dlsite_skipped (
    product_id TEXT PRIMARY KEY
);
-- Server-side map of DLsite genre IDs to English names (never published).
-- Steam tag names from IStoreService/GetTagList, for the tag map report
-- and the published map's names (never published itself).
CREATE TABLE IF NOT EXISTS steam_tag_names (
    tag_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    checked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dlsite_genres (
    genre_id TEXT PRIMARY KEY,
    name_en TEXT,
    checked_at TEXT
);
-- VNDB's tag tree from the weekly tags dump (never published). `parents`
-- is a JSON list of tag IDs; `meta` marks grouping tags.
CREATE TABLE IF NOT EXISTS vndb_tags (
    tag_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    meta INTEGER NOT NULL,
    applicable INTEGER NOT NULL,
    parents TEXT NOT NULL
);
-- Link pairs from the last `tools.import_links` run (never published; only
-- the links made from them are). Each import replaces the whole list.
CREATE TABLE IF NOT EXISTS imported_links (
    src_a TEXT NOT NULL,
    id_a TEXT NOT NULL,
    src_b TEXT NOT NULL,
    id_b TEXT NOT NULL,
    PRIMARY KEY (src_a, id_a, src_b, id_b)
);
-- What one sweep (`generation`, its `sweep_started_at`) did with each item,
-- per path, e.g. itch.io's `feed` and `named` lanes (never published). One
-- row per item and path holds its last outcome, so a replayed page or batch
-- counts once. A sweep's rows go when the next sweep starts.
CREATE TABLE IF NOT EXISTS sweep_outcomes (
    source TEXT NOT NULL,
    generation TEXT NOT NULL,
    path TEXT NOT NULL,
    item TEXT NOT NULL,
    outcome TEXT NOT NULL,
    at TEXT NOT NULL,
    PRIMARY KEY (source, generation, path, item)
);
-- itch.io screenshot links from a game's data.json, in page order (never
-- published: VACUUM INTO copies all of catalog.sqlite, so they stay here).
-- `revision` is the game's update time when the read happened, else the
-- read time. A later read without screenshots keeps the stored ones.
CREATE TABLE IF NOT EXISTS itch_gallery (
    game_id TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    screenshots TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
-- Store artwork and sample references (DLsite samples, Steam screenshots
-- and asset roles), staged for the optional gallery package and never
-- published in the core. `assets` is a JSON list of [role, url] in page
-- order; `revision` binds them to the core row they were read with.
-- Every release of an eligible VNDB work (enrich-vndb-metadata), for the
-- optional release package; never in the core. `vndb_release_evidence` is
-- the last complete generation; a running pass writes `vndb_release_staging`
-- and replaces the generation only when its last page is read.
CREATE TABLE IF NOT EXISTS vndb_release_evidence (
    release_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vndb_release_staging (
    release_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_gallery (
    provider TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    assets TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (provider, listing_id)
);
-- Plain store text per language (DLsite `intro_s` that is not English):
-- preserved evidence, kept out of the core so its size does not grow.
-- `language` is 'ja', 'ko', 'zh' or 'und' (not known).
CREATE TABLE IF NOT EXISTS provider_texts (
    provider TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    language TEXT NOT NULL,
    text TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    PRIMARY KEY (provider, listing_id, language)
);
CREATE TABLE IF NOT EXISTS source_status (
    source TEXT PRIMARY KEY,
    last_success_at TEXT,
    last_error TEXT,
    last_error_at TEXT,
    sweep_completed_at TEXT
);
"""

# Builder-only detail steps, counted by their details table.
DETAIL_TABLES: dict[str, str] = {
    "f95_threads": "f95_thread_details",
    "lc_threads": "lc_thread_details",
}
# Builder-only steps that fill columns of a source table, counted by a query.
DETAIL_COUNTS: dict[str, str] = {
    "dlsite_details": "SELECT COUNT(*) FROM dlsite_works "
    + "WHERE description_checked_at IS NOT NULL",
}

# Tables each source owns, for removal marking and manifest counts.
SOURCE_TABLES: dict[str, tuple[tuple[str, str], ...]] = {
    "f95": (("f95_threads", "thread_id"),),
    "lc": (("lc_threads", "thread_id"),),
    # The guest Plus listings share lc_threads with the feed; see SOURCE_ROWS.
    "lc_plus": (("lc_threads", "thread_id"),),
    "dlsite": (("dlsite_works", "product_id"),),
    "ryuugames": (("ryuu_posts", "post_id"),),
    "vndb": (("vndb_vns", "vn_id"), ("vndb_releases", "release_id")),
    "steam": (("steam_apps", "app_id"),),
    "itch": (("itch_games", "id"),),
    "animesharing": (("animesharing_threads", "thread_id"),),
}

# The rows of a shared table that each source marks, counts and reports. The
# Plus listings never list Free threads, and the feed lists Plus ones only
# while the builder's account has Plus. So a feed sweep marks only Free
# threads: losing Plus removes nothing.
SOURCE_ROWS: dict[str, str] = {
    "lc": "tier = 'Free'",
    "lc_plus": "tier = 'Premium'",
}


# Parts of a first-post queue: threads whose page changed, and the backfill.
QUEUE_CHANGED = "changed"
QUEUE_BACKFILL = "backfill"


def _queue_kind(rank: str, kind: str | None) -> str:
    """The WHERE part that keeps one kind of a details queue (rank 0 is a
    changed thread); empty for both."""
    if kind is None:
        return ""
    if kind == QUEUE_CHANGED:
        return f"AND ({rank}) = 0 "
    if kind == QUEUE_BACKFILL:
        return f"AND ({rank}) != 0 "
    raise ValueError(f"unknown queue kind: {kind}")


# A DLsite work first seen this recently is new for the description queue.
DLSITE_DETAILS_NEW_DAYS = 7
# Game-group sites whose entries already give the game an overview, so a
# DLsite work grouped with one of them needs no DLsite description.
DLSITE_DETAILS_COVERED_BY: tuple[str, ...] = ("f95", "lc", "vndb", "ryuugames")


class LcListingState(NamedTuple):
    """What the guest Plus listing needs to know of a stored LC thread."""

    ts: int | None
    tier: str
    origin: str | None
    has_cover: bool
    has_forum: bool


@dataclass(frozen=True)
class VndbTag:
    """One tag of VNDB's tag tree, as kept in `state.sqlite`."""

    tag_id: str
    name: str
    category: str
    meta: bool
    applicable: bool
    parents: tuple[str, ...]


# Current rows that the source's own sweeps did not see since a given time.
_MISSING = "WHERE removed_at IS NULL AND origin IS NULL AND last_seen < ?"


def _owned(source: str) -> str:
    """An SQL condition (starting with AND) for the rows `source` owns, or ''."""
    condition = SOURCE_ROWS.get(source)
    return f" AND {condition}" if condition else ""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _json(value: object) -> object:
    return json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value


def _label_values(
    columns: Mapping[str, str], details: Mapping[str, object]
) -> dict[str, object]:
    """The optional label columns of one read; lists as JSON, a missing value
    as NULL (a list column as `[]`)."""
    values: dict[str, object] = {}
    for name, kind in columns.items():
        value = details.get(name)
        if "DEFAULT '[]'" in kind:
            values[name] = json.dumps(
                value if isinstance(value, list) else [], ensure_ascii=False
            )
        else:
            values[name] = value if isinstance(value, str) and value else None
    return values


def _rows(cursor: sqlite3.Cursor) -> list[tuple[object, ...]]:
    return cast(list[tuple[object, ...]], cursor.fetchall())


class CatalogStore:
    def __init__(self, path: str) -> None:
        self.path: str = path
        self.conn: sqlite3.Connection = sqlite3.connect(path)
        _ = self.conn.execute("PRAGMA journal_mode=WAL")
        _ = self.conn.executescript(CATALOG_SCHEMA)
        self._add_origin_columns()
        columns = {
            str(row[1])
            for row in _rows(self.conn.execute("PRAGMA table_info(f95_threads)"))
        }
        if "screens" not in columns:
            with self.conn:
                _ = self.conn.execute("ALTER TABLE f95_threads ADD COLUMN screens TEXT")
        details = {
            str(row[1])
            for row in _rows(self.conn.execute("PRAGMA table_info(f95_thread_details)"))
        }
        if "rating_count" not in details:
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE f95_thread_details ADD COLUMN rating_count INTEGER"
                )
        if "languages" not in details:
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE f95_thread_details ADD COLUMN languages TEXT NOT NULL DEFAULT '[]'"
                )
                # Rows from before the column have the older external_ids form; read them again.
                _ = self.conn.execute("DELETE FROM f95_thread_details")
        lc_details = {
            str(row[1])
            for row in _rows(self.conn.execute("PRAGMA table_info(lc_thread_details)"))
        }
        if "origin" not in lc_details:
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE lc_thread_details ADD COLUMN origin TEXT"
                )
        with self.conn:
            for table, columns in (
                ("f95_thread_details", details),
                ("lc_thread_details", lc_details),
            ):
                if "kept_after_failure" not in columns:
                    _ = self.conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN kept_after_failure INTEGER NOT NULL DEFAULT 0"
                    )
        with self.conn:
            for table, columns in (
                ("f95_thread_details", details),
                ("lc_thread_details", lc_details),
            ):
                if "ids_version" not in columns:
                    # Rows read before DLsite and FANZA IDs were kept start at 0,
                    # so the details steps read them again.
                    _ = self.conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN ids_version INTEGER NOT NULL DEFAULT 0"
                    )
        if "screens_version" not in lc_details:
            # Plus pages read before their screenshots were kept start at 0,
            # so the fresh details step reads them once again.
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE lc_thread_details ADD COLUMN "
                    + "screens_version INTEGER NOT NULL DEFAULT 0"
                )
        if "rating_count_attempted" not in details:
            # Rows read before review counts existed start at 0, so the queue backfills them.
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE f95_thread_details ADD COLUMN "
                    + "rating_count_attempted INTEGER NOT NULL DEFAULT 0"
                )
        self._add_source_metadata_columns()
        self._add_columns(
            (
                ("f95_thread_details", F95_LABEL_COLUMNS),
                ("lc_thread_details", LC_LABEL_COLUMNS),
            )
        )
        self.set_meta(META_SCHEMA_VERSION, str(SCHEMA_VERSION))

    def _add_columns(self, tables: Iterable[tuple[str, Mapping[str, str]]]) -> None:
        """Add the missing optional columns; existing rows keep NULL or the default."""
        with self.conn:
            for table, additions in tables:
                columns = {
                    str(row[1])
                    for row in _rows(self.conn.execute(f"PRAGMA table_info({table})"))
                }
                for column, definition in additions.items():
                    if column not in columns:
                        _ = self.conn.execute(
                            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                        )

    def _add_source_metadata_columns(self) -> None:
        with self.conn:
            for table, additions in (
                (
                    "dlsite_works",
                    {
                        "title_en": "TEXT",
                        "circle_en": "TEXT",
                        "genres_en": "TEXT",
                        "rating": "REAL",
                        "rating_count": "INTEGER",
                        "genre_ids": "TEXT NOT NULL DEFAULT '[]'",
                        "description": "TEXT",
                        "description_checked_at": "TEXT",
                        **DLSITE_EVIDENCE_COLUMNS,
                    },
                ),
                (
                    "vndb_vns",
                    {
                        "description": "TEXT",
                        "rating": "REAL",
                        "votecount": "INTEGER",
                        "tag_ids": "TEXT NOT NULL DEFAULT '[]'",
                        # 0 finished, 1 in development, 2 cancelled.
                        "devstatus": "INTEGER",
                        **VNDB_WORK_COLUMNS,
                    },
                ),
                (
                    "ryuu_posts",
                    {
                        "original_title": "TEXT",
                        "language": "TEXT",
                        "description": "TEXT",
                        # Allowlisted INFO observations (see sources/ryuugames.py).
                        "aliases": "TEXT NOT NULL DEFAULT '[]'",
                        "release_text": "TEXT",
                        "released_at": "TEXT",
                        "original_language": "TEXT",
                        "official_languages": "TEXT NOT NULL DEFAULT '[]'",
                        "translation": "TEXT",
                        "getchu_ids": "TEXT NOT NULL DEFAULT '[]'",
                        # WordPress featured image: its media ID, the ID last
                        # looked up, and the kept image when the body had none.
                        "featured_media": "INTEGER",
                        "featured_checked": "INTEGER",
                        "featured_cover_url": "TEXT",
                        "featured_checked_at": "TEXT",
                    },
                ),
                ("steam_apps", STEAM_FACT_COLUMNS),
                # The feed's `createDate`; never a release version. The
                # digest of the screenshots read with data.json: the revision
                # the optional gallery is bound to.
                ("itch_games", {"created_at": "TEXT", "asset_revision": "TEXT"}),
                # The explicit version number and the title's language words.
                (
                    "animesharing_threads",
                    {
                        "version": "TEXT",
                        "title_languages": "TEXT NOT NULL DEFAULT '[]'",
                    },
                ),
            ):
                columns = {
                    str(row[1])
                    for row in _rows(self.conn.execute(f"PRAGMA table_info({table})"))
                }
                for column, definition in additions.items():
                    if column not in columns:
                        _ = self.conn.execute(
                            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                        )

    def _add_origin_columns(self) -> None:
        """Catalogs created before `origin` existed get the column added."""
        with self.conn:
            for tables in SOURCE_TABLES.values():
                for table, _key in tables:
                    columns = {
                        str(row[1])
                        for row in _rows(
                            self.conn.execute(f"PRAGMA table_info({table})")
                        )
                    }
                    if "origin" not in columns:
                        _ = self.conn.execute(
                            f"ALTER TABLE {table} ADD COLUMN origin TEXT"
                        )

    def close(self) -> None:
        self.conn.close()

    def set_meta(self, key: str, value: str) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                + "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def upsert(
        self,
        table: str,
        key: str,
        rows: Sequence[Mapping[str, object]],
        now: str,
        origin: str | None = None,
    ) -> int:
        """Insert or update rows; keeps `first_seen` and clears `removed_at`.

        Sources upsert with no origin, which turns imported rows into ordinary ones.
        """
        if not rows:
            return 0
        columns = list(rows[0])
        names = ", ".join([*columns, "first_seen", "last_seen", "removed_at", "origin"])
        marks = ", ".join(["?"] * (len(columns) + 4))
        # A partial post can omit its lead image. Preserve the existing cover
        # until another verified lead image replaces it.
        updates = ", ".join(
            "cover_url = COALESCE(excluded.cover_url, ryuu_posts.cover_url)"
            if table == "ryuu_posts" and column == "cover_url"
            else f"{column} = excluded.{column}"
            for column in columns
            if column != key
        )
        sql = (
            f"INSERT INTO {table} ({names}) VALUES ({marks}) "
            + f"ON CONFLICT({key}) DO UPDATE SET {updates}, "
            + "last_seen = excluded.last_seen, removed_at = NULL, origin = excluded.origin"
        )
        with self.conn:
            _ = self.conn.executemany(
                sql,
                [
                    [_json(row[column]) for column in columns]
                    + [now, now, None, origin]
                    for row in rows
                ],
            )
        return len(rows)

    def existing_keys(self, table: str, key: str, values: Iterable[object]) -> set[str]:
        wanted = [str(value) for value in values]
        if not wanted:
            return set()
        marks = ", ".join(["?"] * len(wanted))
        rows = self.conn.execute(
            f"SELECT {key} FROM {table} WHERE CAST({key} AS TEXT) IN ({marks})",
            wanted,
        )
        return {str(row[0]) for row in _rows(rows)}

    def touch(self, table: str, key: str, values: Iterable[object], now: str) -> None:
        """Record that a listing still shows these rows without refetching them."""
        wanted = [str(value) for value in values]
        if not wanted:
            return
        marks = ", ".join(["?"] * len(wanted))
        with self.conn:
            _ = self.conn.execute(
                f"UPDATE {table} SET last_seen = ?, removed_at = NULL, origin = NULL "
                + f"WHERE CAST({key} AS TEXT) IN ({marks})",
                [now, *wanted],
            )

    def mark_removed(self, source: str, sweep_started_at: str, now: str) -> int:
        """Mark rows a completed sweep did not see; reappearing rows are cleared by upsert.

        Imported rows are skipped: the source never listing them is expected.
        """
        marked = 0
        with self.conn:
            for table, _key in SOURCE_TABLES[source]:
                marked += self.conn.execute(
                    f"UPDATE {table} SET removed_at = ? {_MISSING}{_owned(source)}",
                    (now, sweep_started_at),
                ).rowcount
        return marked

    def count_missing(self, source: str, sweep_started_at: str) -> int:
        """How many rows `mark_removed` would mark."""
        missing = 0
        for table, _key in SOURCE_TABLES[source]:
            row = cast(
                tuple[int],
                self.conn.execute(
                    f"SELECT COUNT(*) FROM {table} {_MISSING}{_owned(source)}",
                    (sweep_started_at,),
                ).fetchone(),
            )
            missing += row[0]
        return missing

    def missing_keys(self, source: str, sweep_started_at: str) -> set[str]:
        """The keys of the rows `mark_removed` would mark."""
        return {
            str(value)
            for table, key in SOURCE_TABLES[source]
            for (value,) in cast(
                list[tuple[object]],
                self.conn.execute(
                    f"SELECT {key} FROM {table} {_MISSING}{_owned(source)}",
                    (sweep_started_at,),
                ).fetchall(),
            )
        }

    def dlsite_details_queue(
        self, kind: str, limit: int, *, now: str | None = None
    ) -> list[tuple[str, str]]:
        """DLsite works whose short description was never read, as (product ID, work URL).

        Only current works, without the smartphone editions (`appx`), and
        without works whose game group also holds an entry of a
        `DLSITE_DETAILS_COVERED_BY` site. The groups are read here each
        time, so the queue follows the latest `rebuild_groups()`.
        `QUEUE_CHANGED`: works first seen in the last `DLSITE_DETAILS_NEW_DAYS`
        days, newest first. `QUEUE_BACKFILL`: the others, newest release first.
        """
        cutoff = (
            datetime.strptime(now or utc_now(), "%Y-%m-%dT%H:%M:%SZ")
            - timedelta(days=DLSITE_DETAILS_NEW_DAYS)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        if kind == QUEUE_CHANGED:
            part = "AND w.first_seen >= :cutoff ORDER BY w.first_seen DESC, "
        elif kind == QUEUE_BACKFILL:
            part = "AND w.first_seen < :cutoff ORDER BY w.released_at DESC, "
        else:
            raise ValueError(f"unknown queue kind: {kind}")
        covered = ", ".join(f"'{site}'" for site in DLSITE_DETAILS_COVERED_BY)
        rows = self.conn.execute(
            "SELECT w.product_id, w.url FROM dlsite_works w "
            + "WHERE w.removed_at IS NULL AND w.description_checked_at IS NULL "
            + "AND COALESCE(w.site, '') != 'appx' "
            + "AND NOT EXISTS (SELECT 1 FROM game_groups g "
            + "JOIN game_groups other ON other.group_key = g.group_key "
            + "WHERE g.src = 'dlsite' AND g.id = w.product_id "
            + f"AND other.src IN ({covered})) "
            + part
            + "w.product_id LIMIT :limit",
            {"cutoff": cutoff, "limit": limit},
        )
        return cast(list[tuple[str, str]], rows.fetchall())

    def set_dlsite_description(
        self, product_id: str, description: str | None, now: str
    ) -> int:
        """Store a read short description (None for an empty or non-English one)
        and mark the work read, so the queue leaves it out."""
        with self.conn:
            return self.conn.execute(
                "UPDATE dlsite_works SET description = ?, description_checked_at = ? "
                + "WHERE product_id = ?",
                (description, now, product_id),
            ).rowcount

    def set_dlsite_details(
        self, product_id: str, details: Mapping[str, object], now: str
    ) -> int:
        """Store one product.json read: the legacy description (English only,
        else NULL) and its language, the detail evidence and the read times.

        Both queues then leave the work out. A detail the answer lacks keeps
        the stored value, so a partial answer never clears richer data."""
        columns = (
            "creators",
            "platforms",
            "editions",
            "listing_updated_at",
            "file_date",
            "file_type",
            "file_size",
        )
        values = [
            json.dumps(value, ensure_ascii=False)
            if isinstance(value, (list, dict))
            else value
            for value in (details.get(column) for column in columns)
        ]
        kept = ", ".join(f"{column} = COALESCE(?, {column})" for column in columns)
        with self.conn:
            return self.conn.execute(
                "UPDATE dlsite_works SET description = CASE WHEN ? IS NULL THEN description ELSE ? END, "
                + "description_language = COALESCE(?, description_language), "
                + f"description_checked_at = ?, details_checked_at = ?, {kept} "
                + "WHERE product_id = ?",
                (
                    details.get("description_language"),
                    details.get("description"),
                    details.get("description_language"),
                    now,
                    now,
                    *values,
                    product_id,
                ),
            ).rowcount

    def set_steam_extras(
        self, app_id: int, extras: Mapping[str, object], now: str
    ) -> int:
        """Store the second-pass values of one app; a value the answer lacks
        keeps the stored one."""
        languages = extras.get("languages")
        platforms = extras.get("platforms")
        with self.conn:
            return self.conn.execute(
                "UPDATE steam_apps SET languages = COALESCE(?, languages), "
                + "platforms = COALESCE(?, platforms), extras_checked_at = ? "
                + "WHERE app_id = ?",
                (
                    None
                    if languages is None
                    else json.dumps(languages, ensure_ascii=False),
                    None if platforms is None else json.dumps(platforms),
                    now,
                    app_id,
                ),
            ).rowcount

    def dlsite_enrichment_queue(self, limit: int) -> list[tuple[str, str]]:
        """Placed works whose full details were never read, as (product ID,
        work URL), newest release first.

        A placed work is a current DLsite work in `game_groups`, also one
        whose group another source covers (the ordinary queue skips those).
        Smartphone editions (`appx`) are never read. Works the ordinary
        queue would read first are left to it, so one read serves both."""
        covered = ", ".join(f"'{site}'" for site in DLSITE_DETAILS_COVERED_BY)
        rows = self.conn.execute(
            "SELECT w.product_id, w.url FROM dlsite_works w "
            + "WHERE w.removed_at IS NULL AND w.details_checked_at IS NULL "
            + "AND COALESCE(w.site, '') != 'appx' "
            + "AND EXISTS (SELECT 1 FROM game_groups g "
            + "WHERE g.src = 'dlsite' AND g.id = w.product_id) "
            + "AND (w.description_checked_at IS NOT NULL OR EXISTS ("
            + "SELECT 1 FROM game_groups g JOIN game_groups other "
            + "ON other.group_key = g.group_key "
            + "WHERE g.src = 'dlsite' AND g.id = w.product_id "
            + f"AND other.src IN ({covered}))) "
            + "ORDER BY w.released_at DESC, w.product_id LIMIT ?",
            (limit,),
        )
        return cast(list[tuple[str, str]], rows.fetchall())

    def replace_listing_previews(
        self,
        src: str,
        listing_ids: Sequence[str],
        rows: Sequence[Mapping[str, object]],
        now: str,
    ) -> int:
        """Replace the preview references of the listed `listing_ids` with
        `rows` (`id`, `variant`, `url`); a listing without rows loses its old
        references. Returns how many rows were written."""
        with self.conn:
            for offset in range(0, len(listing_ids), 500):
                chunk = list(listing_ids[offset : offset + 500])
                marks = ", ".join(["?"] * len(chunk))
                _ = self.conn.execute(
                    f"DELETE FROM listing_previews WHERE src = ? AND id IN ({marks})",
                    [src, *chunk],
                )
            _ = self.conn.executemany(
                "INSERT OR REPLACE INTO listing_previews (src, id, variant, url, observed_at) "
                + "VALUES (?, ?, ?, ?, ?)",
                [(src, row["id"], row["variant"], row["url"], now) for row in rows],
            )
        return len(rows)

    def ryuu_featured_queue(self, limit: int) -> list[tuple[int, int]]:
        """Current posts without a body cover whose featured image was not
        looked up for its present media ID, as (post ID, media ID), newest first."""
        return cast(
            list[tuple[int, int]],
            self.conn.execute(
                "SELECT post_id, featured_media FROM ryuu_posts "
                + "WHERE removed_at IS NULL AND cover_url IS NULL "
                + "AND featured_media > 0 "
                + "AND (featured_checked IS NULL OR featured_checked != featured_media) "
                + "ORDER BY post_id DESC LIMIT ?",
                (limit,),
            ).fetchall(),
        )

    def set_ryuu_featured_covers(
        self, checked: Sequence[tuple[int, int]], urls: Mapping[int, str], now: str
    ) -> int:
        """Record the looked-up media IDs and keep the verified images. A post
        whose image was not usable keeps its stored featured cover. Returns
        how many covers were written."""
        written = 0
        with self.conn:
            for post_id, media_id in checked:
                url = urls.get(post_id)
                cursor = self.conn.execute(
                    "UPDATE ryuu_posts SET featured_checked = ?, featured_checked_at = ?, "
                    + "featured_cover_url = COALESCE(?, featured_cover_url) "
                    + "WHERE post_id = ? AND featured_media = ?",
                    (media_id, now, url, post_id, media_id),
                )
                written += cursor.rowcount if url else 0
        return written

    def set_itch_asset_revisions(self, revisions: Mapping[str, str]) -> None:
        """Set `asset_revision` on stored itch.io games; other columns and the
        seen markers stay as they are."""
        with self.conn:
            for game_id, revision in revisions.items():
                _ = self.conn.execute(
                    "UPDATE itch_games SET asset_revision = ? WHERE id = ?",
                    (revision, game_id),
                )

    def f95_newest_ts(self) -> int | None:
        row = cast(
            tuple[int | None],
            self.conn.execute("SELECT MAX(ts) FROM f95_threads").fetchone(),
        )
        return row[0]

    def f95_details_queue(
        self, since_ts: int, limit: int, kind: str | None = None
    ) -> list[tuple[int, int]]:
        """Threads to read: changed ones newest first, then never-read ones most viewed first.

        The backfill also visits successful details with no count attempt.
        After the never-read threads come those read before the current
        `IDS_VERSION` whose first post has a Japanese title and that have no
        DLsite link, then threads with no review count, so imported counts
        wait. Other details read before the current `IDS_VERSION`
        come last. Changed means a feed `ts` newer than the stored details, or a thread
        never read whose `ts` is newer than `since_ts`. `kind` is
        `QUEUE_CHANGED` for only the changed threads, `QUEUE_BACKFILL` for
        only the others, and None for both, in the same order.
        """
        changed = "(t.ts > d.thread_ts OR (d.thread_id IS NULL AND t.ts > :since))"
        # Read before DLsite and FANZA IDs were kept, and not due for any other reason.
        old_ids = (
            "(d.status = 'ok' AND d.ids_version < :ids AND d.rating_count_attempted != 0 "
            + "AND t.ts <= d.thread_ts)"
        )
        # Also read before then, with a Japanese title and no DLsite link yet:
        # the post most likely names a DLsite work the stored details lack.
        lost_link = (
            "(d.status = 'ok' AND d.ids_version < :ids "
            + "AND (d.original_title GLOB :japanese OR d.aliases GLOB :japanese) "
            + "AND NOT EXISTS (SELECT 1 FROM links l WHERE l.src_a = 'f95' "
            + "AND l.id_a = CAST(t.thread_id AS TEXT) AND l.src_b = 'dlsite'))"
        )
        rank = (
            f"CASE WHEN {changed} THEN 0 WHEN d.thread_id IS NULL THEN 1 "
            + f"WHEN {lost_link} THEN 2 WHEN {old_ids} THEN 5 "
            + "WHEN d.rating_count IS NULL THEN 3 ELSE 4 END"
        )
        rows = self.conn.execute(
            "SELECT t.thread_id, t.ts FROM f95_threads t "
            + "LEFT JOIN f95_thread_details d ON d.thread_id = t.thread_id "
            + "WHERE t.removed_at IS NULL AND t.ts IS NOT NULL "
            + "AND (d.thread_id IS NULL OR t.ts > d.thread_ts "
            + "OR (d.status = 'ok' AND d.rating_count_attempted = 0) "
            + "OR (d.status = 'ok' AND d.ids_version < :ids)) "
            + _queue_kind(rank, kind)
            + f"ORDER BY {rank}, "
            + f"CASE WHEN {changed} THEN t.ts ELSE COALESCE(t.views, 0) END DESC, "
            + "t.thread_id LIMIT :limit",
            {
                "since": since_ts,
                "limit": limit,
                "ids": IDS_VERSION,
                "japanese": JAPANESE_GLOB,
            },
        )
        return cast(list[tuple[int, int]], rows.fetchall())

    def requeue_f95_missing_counts(self) -> int:
        """Put successful details that gave no review count back in the backfill; returns how many.

        For pages read before the parser knew F95's "N ratings · a score shows
        from 5 ratings" banner. The next read sets the attempt again, so a
        thread that still has no count waits until it changes."""
        with self.conn:
            cursor = self.conn.execute(
                "UPDATE f95_thread_details SET rating_count_attempted = 0 "
                + "WHERE status = 'ok' AND rating_count IS NULL "
                + "AND rating_count_attempted = 1"
            )
        return cursor.rowcount

    def fill_f95_rating_counts(self, counts: Iterable[tuple[int, int]]) -> int:
        """Fill review counts that F95 has not given yet; returns how many.

        Only successful details without a count change. The count attempt
        stays as it is, so the next read of the thread replaces the value
        with F95's own count."""
        with self.conn:
            changed = 0
            for thread_id, count in counts:
                cursor = self.conn.execute(
                    "UPDATE f95_thread_details SET rating_count = ? WHERE thread_id = ? "
                    + "AND status = 'ok' AND rating_count IS NULL",
                    (count, thread_id),
                )
                changed += cursor.rowcount
        return changed

    def upsert_f95_details(
        self, thread_id: int, thread_ts: int, now: str, details: Mapping[str, object]
    ) -> int:
        """Store what F95's page gave. A page without details (`missing`,
        `unreadable`) keeps stored `ok` details, including the review count,
        and only records the read."""
        with self.conn:
            if details["status"] != "ok":
                kept = self.conn.execute(
                    "UPDATE f95_thread_details SET thread_ts = ?, fetched_at = ?, kept_after_failure = 1, "
                    + "rating_count_attempted = 1, ids_version = ? "
                    + "WHERE thread_id = ? AND status = 'ok'",
                    (thread_ts, now, IDS_VERSION, thread_id),
                )
                if kept.rowcount:
                    return 1
            labels = _label_values(F95_LABEL_COLUMNS, details)
            names = "".join(f", {name}" for name in labels)
            marks = ", ?" * len(labels)
            _ = self.conn.execute(
                "INSERT OR REPLACE INTO f95_thread_details (thread_id, thread_ts, fetched_at, "
                + "status, overview, original_title, aliases, language, languages, external_ids, "
                + f"rating_count, rating_count_attempted, ids_version{names}) "
                + f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?{marks})",
                (
                    thread_id,
                    thread_ts,
                    now,
                    details["status"],
                    details.get("overview"),
                    details.get("original_title"),
                    json.dumps(details.get("aliases") or [], ensure_ascii=False),
                    details.get("language"),
                    json.dumps(details.get("languages") or [], ensure_ascii=False),
                    json.dumps(details.get("external_ids") or {}, ensure_ascii=False),
                    details.get("rating_count") if details["status"] == "ok" else None,
                    IDS_VERSION,
                    *labels.values(),
                ),
            )
        return 1

    def lc_newest_ts(self) -> int | None:
        row = cast(
            tuple[int | None],
            self.conn.execute("SELECT MAX(ts) FROM lc_threads").fetchone(),
        )
        return row[0]

    def lc_details_queue(
        self, since_ts: int, limit: int, kind: str | None = None
    ) -> list[tuple[int, int]]:
        """Like `f95_details_queue`: changed threads newest first, then never-read ones.

        Details imported from Atlas and never checked on LC (`thread_ts` NULL)
        count as never read. Plus threads, and Free threads without a cover,
        whose images were not taken from their page (`screens_version` below
        `SCREENS_VERSION`) and that did not change, read or not, join the
        changed threads (rank 0), after the really changed ones, most viewed
        first. Details read before the current
        `IDS_VERSION` come last. `kind` splits the queue as in
        `f95_details_queue`."""
        read = "d.thread_ts IS NOT NULL"
        # Read on LC before DLsite and FANZA IDs were kept, and not changed since.
        old_ids = (
            f"({read} AND t.ts <= d.thread_ts AND d.status = 'ok' "
            + "AND d.origin IS NULL AND d.ids_version < :ids)"
        )
        # A Plus or coverless thread whose images were never taken from its page
        # and that did not change: never read (no details, or details only from the Atlas
        # import) and not new since `since_ts`, or read and not changed since.
        old_screens = (
            "((t.tier = 'Premium' OR t.cover_url IS NULL) "
            + "AND COALESCE(d.screens_version, 0) < :screens "
            + f"AND ((NOT ({read}) AND t.ts <= :since) "
            # Never NULL: a NULL here would lose the newest-first order.
            + "OR COALESCE(t.ts <= d.thread_ts, 0)))"
        )
        changed = f"({read} OR t.ts > :since)"
        rank = (
            f"CASE WHEN {old_screens} THEN 0 WHEN {old_ids} THEN 2 "
            + f"WHEN {changed} THEN 0 ELSE 1 END"
        )
        rows = self.conn.execute(
            "SELECT t.thread_id, t.ts FROM lc_threads t "
            + "LEFT JOIN lc_thread_details d ON d.thread_id = t.thread_id "
            + "WHERE t.removed_at IS NULL AND t.ts IS NOT NULL "
            + f"AND (NOT ({read}) OR t.ts > d.thread_ts OR {old_ids} OR {old_screens}) "
            + _queue_kind(rank, kind)
            + f"ORDER BY {rank}, CASE WHEN {old_screens} THEN 1 ELSE 0 END, "
            + f"CASE WHEN {changed} AND NOT {old_screens} THEN t.ts "
            + "ELSE COALESCE(t.views, 0) END DESC, "
            + "t.thread_id LIMIT :limit",
            {
                "since": since_ts,
                "limit": limit,
                "ids": IDS_VERSION,
                "screens": SCREENS_VERSION,
            },
        )
        return cast(list[tuple[int, int]], rows.fetchall())

    def upsert_lc_details(
        self,
        thread_id: int,
        thread_ts: int,
        now: str,
        details: Mapping[str, object],
        cover_url: str | None = None,
        screens: Sequence[str] = (),
    ) -> int:
        """Store what LC's page gave. A page without details (`missing`,
        `unreadable`) keeps stored `ok` or imported Atlas values and only
        records the read.

        `cover_url` and `screens` are the first post's images. They fill a
        missing cover and missing screenshots and never replace stored ones.
        Any read of a thread without a cover marks its images as taken
        (`SCREENS_VERSION`), also when the page gave none, so it is not read
        again for them until it changes."""
        with self.conn:
            self._write_lc_details(thread_id, thread_ts, now, details)
            # After the details, whose replaced row resets the version.
            _ = self.conn.execute(
                "UPDATE lc_thread_details SET screens_version = ? WHERE thread_id = ? "
                + "AND thread_id IN (SELECT thread_id FROM lc_threads WHERE cover_url IS NULL)",
                (SCREENS_VERSION, thread_id),
            )
            if cover_url:
                _ = self.conn.execute(
                    "UPDATE lc_threads SET cover_url = ? "
                    + "WHERE thread_id = ? AND cover_url IS NULL",
                    (cover_url, thread_id),
                )
            if screens:
                _ = self.conn.execute(
                    "UPDATE lc_threads SET screens = ? "
                    + "WHERE thread_id = ? AND screens = '[]'",
                    (json.dumps(list(screens), ensure_ascii=False), thread_id),
                )
        return 1

    def upsert_lc_premium_details(
        self,
        thread_id: int,
        thread_ts: int,
        now: str,
        details: Mapping[str, object],
        version: str | None,
        tags: Sequence[str],
        screens: Sequence[str] = (),
    ) -> int:
        """Like `upsert_lc_details`, and in the same transaction the page's
        version, tags and screenshots for a Premium thread. Any read marks the
        screenshots as taken (`SCREENS_VERSION`).

        A page without a version or tags keeps the stored ones, which can be
        the feed's. Both are written only while the thread still has the `ts`
        the page was read for, so a version always belongs to its update date.
        Screenshots are written whatever the `ts`, and an empty list keeps the
        stored one. Free threads keep the feed's version, tags and screenshots."""
        with self.conn:
            self._write_lc_details(thread_id, thread_ts, now, details)
            _ = self.conn.execute(
                "UPDATE lc_thread_details SET screens_version = ? WHERE thread_id = ?",
                (SCREENS_VERSION, thread_id),
            )
            if details["status"] == "ok":
                _ = self.conn.execute(
                    "UPDATE lc_threads SET version = COALESCE(?, version), "
                    + "tags = COALESCE(?, tags) "
                    + "WHERE thread_id = ? AND tier = 'Premium' AND ts = ?",
                    (
                        version or None,
                        json.dumps(list(tags), ensure_ascii=False) if tags else None,
                        thread_id,
                        thread_ts,
                    ),
                )
                if screens:
                    _ = self.conn.execute(
                        "UPDATE lc_threads SET screens = ? "
                        + "WHERE thread_id = ? AND tier = 'Premium'",
                        (json.dumps(list(screens), ensure_ascii=False), thread_id),
                    )
        return 1

    def mark_lc_pages_unread(
        self, thread_ids: Iterable[int], *, any_status: bool = False
    ) -> int:
        """Make the details step read these threads again as never read, when
        their details are imported from Atlas or LC refused the page before
        (or always, with `any_status`)."""
        wanted = list(thread_ids)
        if not wanted:
            return 0
        marks = ", ".join(["?"] * len(wanted))
        condition = (
            ""
            if any_status
            else " AND (origin = ? OR status != 'ok' OR kept_after_failure = 1)"
        )
        with self.conn:
            return self.conn.execute(
                f"UPDATE lc_thread_details SET thread_ts = NULL WHERE thread_id IN ({marks})"
                + condition,
                wanted if any_status else [*wanted, IMPORT_ORIGIN],
            ).rowcount

    def lc_listing_state(self, thread_ids: Iterable[int]) -> dict[int, LcListingState]:
        """The stored LC threads among `thread_ids`, for the Plus listing."""
        wanted = list(thread_ids)
        if not wanted:
            return {}
        marks = ", ".join(["?"] * len(wanted))
        found = cast(
            list[tuple[int, int | None, str, str | None, int, int]],
            self.conn.execute(
                "SELECT thread_id, ts, tier, origin, cover_url IS NOT NULL, "
                + f"node_id IS NOT NULL FROM lc_threads WHERE thread_id IN ({marks})",
                wanted,
            ).fetchall(),
        )
        return {
            thread_id: LcListingState(ts, tier, origin, bool(cover), bool(forum))
            for thread_id, ts, tier, origin, cover, forum in found
        }

    def fill_lc_listing(
        self,
        node_id: int,
        tier: str,
        covers: Iterable[tuple[int, str | None]],
        now: str,
    ) -> int:
        """Record that a guest Plus listing shows these stored threads, whose
        other fields belong to the feed: set the forum, the tier and, when the
        card has one, the cover. `covers` is (thread ID, card cover) pairs."""
        values = [(node_id, tier, cover, now, thread_id) for thread_id, cover in covers]
        with self.conn:
            _ = self.conn.executemany(
                "UPDATE lc_threads SET node_id = ?, tier = ?, "
                + "cover_url = COALESCE(?, cover_url), last_seen = ?, removed_at = NULL "
                + "WHERE thread_id = ?",
                values,
            )
        return len(values)

    def lc_page_targets(
        self, thread_ids: Iterable[int]
    ) -> dict[int, tuple[bool, str | None]]:
        """Whether each of these threads is `Premium`, and its cover URL."""
        wanted = list(thread_ids)
        if not wanted:
            return {}
        marks = ", ".join(["?"] * len(wanted))
        found = cast(
            list[tuple[int, str, str | None]],
            self.conn.execute(
                f"SELECT thread_id, tier, cover_url FROM lc_threads WHERE thread_id IN ({marks})",
                wanted,
            ).fetchall(),
        )
        return {
            thread_id: (tier == "Premium", cover) for thread_id, tier, cover in found
        }

    def _write_lc_details(
        self, thread_id: int, thread_ts: int, now: str, details: Mapping[str, object]
    ) -> None:
        """The writes of `upsert_lc_details`; the caller holds the transaction."""
        if details["status"] != "ok":
            kept = self.conn.execute(
                "UPDATE lc_thread_details SET thread_ts = ?, fetched_at = ?, kept_after_failure = 1, "
                + "ids_version = ? WHERE thread_id = ? AND (origin = ? OR status = 'ok')",
                (thread_ts, now, IDS_VERSION, thread_id, IMPORT_ORIGIN),
            )
            if kept.rowcount:
                return
        labels = _label_values(LC_LABEL_COLUMNS, details)
        names = "".join(f", {name}" for name in labels)
        marks = ", ?" * len(labels)
        _ = self.conn.execute(
            "INSERT OR REPLACE INTO lc_thread_details (thread_id, thread_ts, fetched_at, "
            + "status, overview, developer, release_text, released_at, language, "
            + f"languages, os, external_ids, origin, ids_version{names}) "
            + f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?{marks})",
            (
                thread_id,
                thread_ts,
                now,
                details["status"],
                details.get("overview"),
                details.get("developer"),
                details.get("release_text"),
                details.get("released_at"),
                details.get("language"),
                json.dumps(details.get("languages") or [], ensure_ascii=False),
                json.dumps(details.get("os") or [], ensure_ascii=False),
                json.dumps(details.get("external_ids") or {}, ensure_ascii=False),
                IDS_VERSION,
                *labels.values(),
            ),
        )

    def import_lc_details(
        self, rows: Mapping[int, Mapping[str, object]], now: str
    ) -> tuple[int, int]:
        """Add Atlas details for LC threads whose page was never stored, with
        `origin = 'import'`. Details LC's page gave are never replaced, and an
        imported row keeps its `thread_ts`, so a page read once (for example a
        Plus thread LC refused) is not read again until the thread changes.
        Returns (added, refreshed)."""
        existing = dict(
            cast(
                list[tuple[int, str | None]],
                self.conn.execute(
                    "SELECT thread_id, origin FROM lc_thread_details"
                ).fetchall(),
            )
        )
        threads = {
            row[0]
            for row in cast(
                list[tuple[int]],
                self.conn.execute("SELECT thread_id FROM lc_threads").fetchall(),
            )
        }
        added = refreshed = 0
        with self.conn:
            for thread_id, details in rows.items():
                if thread_id not in threads:
                    continue
                if thread_id in existing and existing[thread_id] != IMPORT_ORIGIN:
                    continue
                values = (
                    now,
                    details.get("overview"),
                    details.get("developer"),
                    details.get("released_at"),
                    details.get("language"),
                    json.dumps(details.get("languages") or [], ensure_ascii=False),
                    json.dumps(details.get("os") or [], ensure_ascii=False),
                    json.dumps(details.get("external_ids") or {}, ensure_ascii=False),
                )
                if thread_id in existing:
                    _ = self.conn.execute(
                        "UPDATE lc_thread_details SET fetched_at = ?, status = 'ok', "
                        + "overview = ?, developer = ?, release_text = NULL, released_at = ?, "
                        + "language = ?, languages = ?, os = ?, external_ids = ? "
                        + "WHERE thread_id = ?",
                        (*values, thread_id),
                    )
                    refreshed += 1
                else:
                    _ = self.conn.execute(
                        "INSERT INTO lc_thread_details (thread_id, thread_ts, fetched_at, "
                        + "status, overview, developer, release_text, released_at, language, "
                        + "languages, os, external_ids, origin) "
                        + "VALUES (?, NULL, ?, 'ok', ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                        (thread_id, *values, IMPORT_ORIGIN),
                    )
                    added += 1
        return added, refreshed

    def upsert_lc_prefix_names(self, names: Mapping[int, str]) -> None:
        """Add or rename LC prefixes; IDs the feed no longer shows keep their name."""
        if not names:
            return
        with self.conn:
            _ = self.conn.executemany(
                "INSERT INTO lc_prefix_names (id, name) VALUES (?, ?) "
                + "ON CONFLICT(id) DO UPDATE SET name = excluded.name",
                names.items(),
            )

    def lc_prefix_ids_by_name(self) -> dict[str, list[int]]:
        """Casefolded prefix name to every ID that has it; LC reuses some names."""
        found: dict[str, list[int]] = {}
        for prefix_id, name in _rows(
            self.conn.execute("SELECT id, name FROM lc_prefix_names ORDER BY id")
        ):
            found.setdefault(str(name).casefold(), []).append(cast(int, prefix_id))
        return found

    def count(self, source: str, *, whole_table: bool = False) -> int:
        """Current rows the source owns; `whole_table` counts every current row
        of its main table, e.g. all LC threads for the manifest."""
        if source in DETAIL_COUNTS:
            row = cast(tuple[int], self.conn.execute(DETAIL_COUNTS[source]).fetchone())
            return row[0]
        if source in DETAIL_TABLES:
            row = cast(
                tuple[int],
                self.conn.execute(
                    f"SELECT COUNT(*) FROM {DETAIL_TABLES[source]}"
                ).fetchone(),
            )
            return row[0]
        table, _key = SOURCE_TABLES[source][0]
        owned = "" if whole_table else _owned(source)
        row = cast(
            tuple[int],
            self.conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE removed_at IS NULL{owned}"
            ).fetchone(),
        )
        return row[0]

    def changes_since(self, source: str, since: str) -> tuple[int, int]:
        """Rows first seen and rows marked removed at or after `since`, in the
        source's main table and of its own rows (the ones `count` uses)."""
        table, _key = SOURCE_TABLES[source][0]
        row = cast(
            tuple[int | None, int | None],
            self.conn.execute(
                f"SELECT SUM(first_seen >= ?), SUM(removed_at >= ?) FROM {table} "
                + f"WHERE 1{_owned(source)}",
                (since, since),
            ).fetchone(),
        )
        return row[0] or 0, row[1] or 0

    def replace_names(
        self,
        tags: Mapping[int, str],
        prefixes: Mapping[int, tuple[str, str | None]],
    ) -> None:
        with self.conn:
            _ = self.conn.execute("DELETE FROM f95_tag_names")
            _ = self.conn.execute("DELETE FROM f95_prefix_names")
            _ = self.conn.executemany(
                "INSERT INTO f95_tag_names (id, name) VALUES (?, ?)", tags.items()
            )
            _ = self.conn.executemany(
                "INSERT INTO f95_prefix_names (id, name, category) VALUES (?, ?, ?)",
                [(key, name, category) for key, (name, category) in prefixes.items()],
            )

    def f95_tag_names(self) -> dict[str, str]:
        """F95 tag names keyed by their case-insensitive spelling."""
        return {
            str(name).casefold(): str(name)
            for (name,) in _rows(
                self.conn.execute("SELECT name FROM f95_tag_names ORDER BY id")
            )
        }

    def replace_tag_map(self, rows: Iterable[tuple[str, str, str, str, str]]) -> int:
        with self.conn:
            _ = self.conn.execute("DELETE FROM tag_map")
            cursor = self.conn.executemany(
                "INSERT INTO tag_map (site, tag_id, name, action, target) "
                + "VALUES (?, ?, ?, ?, ?) ON CONFLICT(site, tag_id, action, target) DO NOTHING",
                rows,
            )
        return cursor.rowcount


# Saved failed answers per site (`request_errors`).
ERRORS_KEPT = 50


@dataclass(frozen=True)
class SavedError:
    site: str
    at: float
    status: int | None
    reason: str
    url: str
    headers: dict[str, str]
    text: str


class StateStore:
    def __init__(self, path: str) -> None:
        self.conn: sqlite3.Connection = sqlite3.connect(path)
        _ = self.conn.execute("PRAGMA journal_mode=WAL")
        _ = self.conn.executescript(STATE_SCHEMA)
        columns = {
            str(row[1]) for row in _rows(self.conn.execute("PRAGMA table_info(runs)"))
        }
        if "tag_map" not in columns:
            with self.conn:
                _ = self.conn.execute("ALTER TABLE runs ADD COLUMN tag_map TEXT")
        log_columns = {
            str(row[1])
            for row in _rows(self.conn.execute("PRAGMA table_info(request_log)"))
        }
        if "lane" not in log_columns:
            # Rows from before the lanes count against the total budget only.
            with self.conn:
                _ = self.conn.execute(
                    "ALTER TABLE request_log ADD COLUMN lane TEXT NOT NULL DEFAULT 'fresh'"
                )

    def close(self) -> None:
        self.conn.close()

    def replace_imported_links(self, pairs: Iterable[tuple[str, str, str, str]]) -> int:
        """Replace the imported link pairs; returns how many are stored."""
        with self.conn:
            _ = self.conn.execute("DELETE FROM imported_links")
            _ = self.conn.executemany(
                "INSERT OR IGNORE INTO imported_links (src_a, id_a, src_b, id_b) "
                + "VALUES (?, ?, ?, ?)",
                pairs,
            )
        row = cast(
            tuple[int],
            self.conn.execute("SELECT COUNT(*) FROM imported_links").fetchone(),
        )
        return row[0]

    def imported_links(self) -> list[tuple[str, str, str, str]]:
        return cast(
            list[tuple[str, str, str, str]],
            self.conn.execute(
                "SELECT src_a, id_a, src_b, id_b FROM imported_links ORDER BY 1, 2, 3, 4"
            ).fetchall(),
        )

    def get(self, source: str, key: str, default: object = None) -> object:
        row = cast(
            tuple[str] | None,
            self.conn.execute(
                "SELECT value FROM kv WHERE source = ? AND key = ?", (source, key)
            ).fetchone(),
        )
        return default if row is None else cast(object, json.loads(row[0]))

    def put(self, source: str, key: str, value: object) -> None:
        with self.conn:
            if value is None:
                _ = self.conn.execute(
                    "DELETE FROM kv WHERE source = ? AND key = ?", (source, key)
                )
                return
            _ = self.conn.execute(
                "INSERT INTO kv (source, key, value) VALUES (?, ?, ?) "
                + "ON CONFLICT(source, key) DO UPDATE SET value = excluded.value",
                (source, key, json.dumps(value)),
            )

    def items(self, source: str) -> dict[str, object]:
        rows = cast(
            list[tuple[str, str]],
            self.conn.execute(
                "SELECT key, value FROM kv WHERE source = ? ORDER BY key", (source,)
            ).fetchall(),
        )
        return {key: cast(object, json.loads(value)) for key, value in rows}

    def record_outcome(
        self,
        source: str,
        generation: str,
        path: str,
        item: str,
        outcome: str,
        at: str,
    ) -> None:
        """Keep `outcome` as the last one of `item` on `path` in this sweep."""
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO sweep_outcomes (source, generation, path, item, outcome, at) "
                + "VALUES (?, ?, ?, ?, ?, ?) "
                + "ON CONFLICT(source, generation, path, item) DO UPDATE SET "
                + "outcome = excluded.outcome, at = excluded.at",
                (source, generation, path, item, outcome, at),
            )

    def outcomes(self, source: str, generation: str, path: str) -> dict[str, str]:
        """The last outcome of each item on `path` in this sweep."""
        rows = cast(
            list[tuple[str, str]],
            self.conn.execute(
                "SELECT item, outcome FROM sweep_outcomes "
                + "WHERE source = ? AND generation = ? AND path = ?",
                (source, generation, path),
            ).fetchall(),
        )
        return dict(rows)

    def outcome_counts(self, source: str, generation: str) -> dict[str, dict[str, int]]:
        """How many items ended with each outcome, by path, in this sweep."""
        counts: dict[str, dict[str, int]] = {}
        for path, outcome, count in cast(
            list[tuple[str, str, int]],
            self.conn.execute(
                "SELECT path, outcome, COUNT(*) FROM sweep_outcomes "
                + "WHERE source = ? AND generation = ? GROUP BY path, outcome",
                (source, generation),
            ).fetchall(),
        ):
            counts.setdefault(path, {})[outcome] = count
        return counts

    def clear_outcomes(self, source: str, keep: str | None = None) -> None:
        """Drop the source's sweep outcomes, except those of generation `keep`."""
        with self.conn:
            _ = self.conn.execute(
                "DELETE FROM sweep_outcomes WHERE source = ? AND generation IS NOT ?",
                (source, keep),
            )

    def put_itch_gallery(
        self, game_id: str, revision: str, screenshots: Sequence[str], at: str
    ) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO itch_gallery (game_id, revision, screenshots, observed_at) "
                + "VALUES (?, ?, ?, ?) ON CONFLICT(game_id) DO UPDATE SET "
                + "revision = excluded.revision, screenshots = excluded.screenshots, "
                + "observed_at = excluded.observed_at",
                (game_id, revision, json.dumps(list(screenshots)), at),
            )

    def put_provider_gallery(
        self,
        provider: str,
        listing_id: str,
        revision: str,
        assets: Sequence[tuple[str, str]],
        at: str,
        facts: Mapping[str, Mapping[str, object]] | None = None,
    ) -> None:
        """Stage one listing's references. An empty list keeps stored ones:
        a partial answer never clears richer evidence. `facts` holds optional
        asset facts by URL (VNDB: dimensions, content votes, release)."""
        if not assets:
            return
        items: list[list[object]] = []
        for role, url in assets:
            known = (facts or {}).get(url)
            items.append([role, url, dict(known)] if known else [role, url])
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO provider_gallery (provider, listing_id, revision, assets, "
                + "observed_at) VALUES (?, ?, ?, ?, ?) "
                + "ON CONFLICT(provider, listing_id) DO UPDATE SET "
                + "revision = excluded.revision, assets = excluded.assets, "
                + "observed_at = excluded.observed_at",
                (
                    provider,
                    listing_id,
                    revision,
                    json.dumps(items, ensure_ascii=False),
                    at,
                ),
            )

    def provider_gallery(
        self, provider: str
    ) -> dict[str, tuple[str, list[tuple[str, str]]]]:
        """Staged references by listing ID, as (revision, [(role, url)])."""
        rows = cast(
            list[tuple[str, str, str]],
            self.conn.execute(
                "SELECT listing_id, revision, assets FROM provider_gallery "
                + "WHERE provider = ? ORDER BY listing_id",
                (provider,),
            ).fetchall(),
        )
        found: dict[str, tuple[str, list[tuple[str, str]]]] = {}
        for listing_id, revision, raw in rows:
            assets: list[tuple[str, str]] = []
            for item in cast(list[object], json.loads(raw)):
                if isinstance(item, list):
                    pair = cast(list[object], item)
                    if len(pair) in (2, 3):
                        assets.append((str(pair[0]), str(pair[1])))
            found[listing_id] = (revision, assets)
        return found

    def provider_gallery_facts(
        self, provider: str
    ) -> dict[str, dict[str, dict[str, object]]]:
        """Staged asset facts by listing ID, then by URL."""
        rows = cast(
            list[tuple[str, str]],
            self.conn.execute(
                "SELECT listing_id, assets FROM provider_gallery WHERE provider = ?",
                (provider,),
            ).fetchall(),
        )
        found: dict[str, dict[str, dict[str, object]]] = {}
        for listing_id, raw in rows:
            for item in cast(list[object], json.loads(raw)):
                if not isinstance(item, list):
                    continue
                entry = cast(list[object], item)
                if len(entry) == 3 and isinstance(entry[2], dict):
                    found.setdefault(listing_id, {})[str(entry[1])] = cast(
                        dict[str, object], entry[2]
                    )
        return found

    # --- VNDB release evidence (enrich-vndb-metadata) ----------------------

    def stage_vndb_releases(
        self, records: Sequence[Mapping[str, object]], at: str
    ) -> int:
        """Add one page of a running evidence pass. A release read on two
        pages (shared by several works) is kept once, the later read winning."""
        with self.conn:
            _ = self.conn.executemany(
                "INSERT INTO vndb_release_staging (release_id, data, observed_at) "
                + "VALUES (?, ?, ?) ON CONFLICT(release_id) DO UPDATE SET "
                + "data = excluded.data, observed_at = excluded.observed_at",
                [
                    (
                        str(record["release_id"]),
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                        at,
                    )
                    for record in records
                ],
            )
        return len(records)

    def clear_vndb_release_staging(self) -> None:
        with self.conn:
            _ = self.conn.execute("DELETE FROM vndb_release_staging")

    def staged_vndb_release_count(self) -> int:
        row = cast(
            tuple[int],
            self.conn.execute("SELECT COUNT(*) FROM vndb_release_staging").fetchone(),
        )
        return row[0]

    def promote_vndb_release_staging(self, generation: Mapping[str, object]) -> int:
        """Commit rows, metadata and completion cursor together. A restart
        before the runner resets the sweep must not replay only its last page."""
        with self.conn:
            _ = self.conn.execute("DELETE FROM vndb_release_evidence")
            count = self.conn.execute(
                "INSERT INTO vndb_release_evidence (release_id, data, observed_at) "
                + "SELECT release_id, data, observed_at FROM vndb_release_staging"
            ).rowcount
            _ = self.conn.execute("DELETE FROM vndb_release_staging")
            _ = self.conn.execute(
                "DELETE FROM kv WHERE source='vndb' AND key='evidence_progress'"
            )
            _ = self.conn.executemany(
                "INSERT OR REPLACE INTO kv (source,key,value) VALUES ('vndb',?,?)",
                [
                    (
                        "evidence_generation",
                        json.dumps({**generation, "releases": count}),
                    ),
                    ("sweep_cursor", json.dumps(["complete", None])),
                ],
            )
        return count

    def vndb_release_evidence(self) -> list[dict[str, object]]:
        """The last complete generation, by release ID."""
        rows = cast(
            list[tuple[str]],
            self.conn.execute(
                "SELECT data FROM vndb_release_evidence ORDER BY release_id"
            ).fetchall(),
        )
        records: list[dict[str, object]] = []
        for (raw,) in rows:
            value = cast(object, json.loads(raw))
            if isinstance(value, dict):
                records.append(cast(dict[str, object], value))
        return records

    def put_provider_text(
        self, provider: str, listing_id: str, language: str, text: str, at: str
    ) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO provider_texts (provider, listing_id, language, text, "
                + "observed_at) VALUES (?, ?, ?, ?, ?) "
                + "ON CONFLICT(provider, listing_id, language) DO UPDATE SET "
                + "text = excluded.text, observed_at = excluded.observed_at",
                (provider, listing_id, language, text, at),
            )

    def provider_texts(self, provider: str, listing_id: str) -> dict[str, str]:
        rows = cast(
            list[tuple[str, str]],
            self.conn.execute(
                "SELECT language, text FROM provider_texts "
                + "WHERE provider = ? AND listing_id = ? ORDER BY language",
                (provider, listing_id),
            ).fetchall(),
        )
        return dict(rows)

    def itch_gallery(self) -> dict[str, tuple[str, list[str]]]:
        """Staged screenshot links by game ID, as (revision, links in page order)."""
        rows = cast(
            list[tuple[str, str, str]],
            self.conn.execute(
                "SELECT game_id, revision, screenshots FROM itch_gallery ORDER BY game_id"
            ).fetchall(),
        )
        return {
            game_id: (
                revision,
                [str(url) for url in cast(list[object], json.loads(urls))],
            )
            for game_id, revision, urls in rows
        }

    # Request log, read by the pacer so budgets hold across runs.
    def log_request(
        self, site: str, at: float, status: int | None, lane: str = LANE_FRESH
    ) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO request_log (site, at, status, lane) VALUES (?, ?, ?, ?)",
                (site, at, status, lane),
            )
            # Keep slightly over a day of history for rolling 24-hour budgets.
            _ = self.conn.execute(
                "DELETE FROM request_log WHERE at < ?", (at - 90000.0,)
            )

    def save_error(
        self,
        site: str,
        at: float,
        status: int | None,
        reason: str,
        url: str,
        headers: Mapping[str, str],
        text: str,
    ) -> None:
        """Store one failed answer; each site keeps its newest `ERRORS_KEPT`."""
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO request_errors "
                + "(site, at, status, reason, url, headers, text) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (site, at, status, reason, url, json.dumps(dict(headers)), text),
            )
            _ = self.conn.execute(
                "DELETE FROM request_errors WHERE site = ? AND id NOT IN "
                + "(SELECT id FROM request_errors WHERE site = ? ORDER BY id DESC LIMIT ?)",
                (site, site, ERRORS_KEPT),
            )

    def errors(self, site: str | None = None, limit: int = 20) -> list[SavedError]:
        """The newest saved errors, newest first."""
        rows = cast(
            list[tuple[str, float, int | None, str, str, str, str]],
            self.conn.execute(
                "SELECT site, at, status, reason, url, headers, text FROM request_errors "
                + "WHERE ? IS NULL OR site = ? ORDER BY id DESC LIMIT ?",
                (site, site, limit),
            ).fetchall(),
        )
        return [
            SavedError(
                name,
                at,
                status,
                reason,
                url,
                cast(dict[str, str], json.loads(headers)),
                text,
            )
            for name, at, status, reason, url, headers, text in rows
        ]

    def request_times(
        self, site: str, since: float, lane: str | None = None
    ) -> list[float]:
        """Request times of `site` from `since` on, oldest first; all lanes when `lane` is None."""
        sql = "SELECT at FROM request_log WHERE site = ? AND at >= ?"
        params: list[object] = [site, since]
        if lane is not None:
            sql += " AND lane = ?"
            params.append(lane)
        rows = cast(
            list[tuple[float]],
            self.conn.execute(sql + " ORDER BY at", params).fetchall(),
        )
        return [row[0] for row in rows]

    def last_request_at(self, site: str) -> float | None:
        row = cast(
            tuple[float | None],
            self.conn.execute(
                "SELECT MAX(at) FROM request_log WHERE site = ?", (site,)
            ).fetchone(),
        )
        return row[0]

    # Pauses after a rate limit, kept so a restarted builder does not retry early.
    def set_pause(self, site: str, until: float, reason: str) -> None:
        self.put(site, PAUSE_KEY, {"until": until, "reason": reason})

    def pause(self, site: str, now: float) -> tuple[float, str] | None:
        """The end time and reason of `site`'s pause, or None when it is not paused at `now`."""
        value = self.get(site, PAUSE_KEY)
        if not isinstance(value, dict):
            return None
        entry = cast(dict[str, object], value)
        until = entry.get("until")
        reason = entry.get("reason")
        if not isinstance(until, (int, float)) or until <= now:
            return None
        return float(until), str(reason or "paused")

    def pauses(self, now: float) -> dict[str, tuple[float, str]]:
        """Every pause still active at `now`, by pacer key."""
        rows = cast(
            list[tuple[str]],
            self.conn.execute(
                "SELECT source FROM kv WHERE key = ? ORDER BY source", (PAUSE_KEY,)
            ).fetchall(),
        )
        found: dict[str, tuple[float, str]] = {}
        for (site,) in rows:
            pause = self.pause(site, now)
            if pause is not None:
                found[site] = pause
        return found

    # Run history.
    def start_run(self, now: str) -> int:
        with self.conn:
            cursor = self.conn.execute(
                "INSERT INTO runs (started_at) VALUES (?)", (now,)
            )
        return int(cursor.lastrowid or 0)

    def finish_run(
        self,
        run_id: int,
        now: str,
        published: str | None,
        *,
        tag_map: dict[str, object] | None = None,
    ) -> None:
        with self.conn:
            _ = self.conn.execute(
                "UPDATE runs SET finished_at = ?, published = ?, tag_map = ? WHERE id = ?",
                (
                    now,
                    published,
                    json.dumps(tag_map) if tag_map is not None else None,
                    run_id,
                ),
            )

    def record_source(
        self,
        run_id: int,
        source: str,
        status: str,
        rows: int,
        requests: int,
        detail: str | None,
        now: str,
    ) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO run_sources (run_id, source, status, rows, requests, detail) "
                + "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(run_id, source) DO UPDATE SET "
                # A daemon cycle adds up its steps; a problem stays until the
                # publish reports it, and a later `ok` step does not hide it.
                + "status = CASE WHEN excluded.status = 'ok' THEN status "
                + "ELSE excluded.status END, rows = rows + excluded.rows, "
                + "requests = requests + excluded.requests, "
                + "detail = CASE WHEN excluded.status = 'ok' THEN detail "
                + "ELSE excluded.detail END",
                (run_id, source, status, rows, requests, detail),
            )
            _ = self.conn.execute(
                "INSERT INTO source_status (source) VALUES (?) ON CONFLICT DO NOTHING",
                (source,),
            )
            if status == "error":
                _ = self.conn.execute(
                    "UPDATE source_status SET last_error = ?, last_error_at = ? "
                    + "WHERE source = ?",
                    (detail, now, source),
                )
            else:
                # A rate-limited run still collected data up to the limit.
                _ = self.conn.execute(
                    "UPDATE source_status SET last_success_at = ?, last_error = NULL, "
                    + "last_error_at = NULL WHERE source = ?",
                    (now, source),
                )

    def skipped_dlsite(self, ids: Iterable[str]) -> set[str]:
        wanted = list(ids)
        if not wanted:
            return set()
        marks = ", ".join(["?"] * len(wanted))
        rows = self.conn.execute(
            f"SELECT product_id FROM dlsite_skipped WHERE product_id IN ({marks})",
            wanted,
        )
        return {str(row[0]) for row in _rows(rows)}

    def add_skipped_dlsite(self, ids: Iterable[str]) -> None:
        with self.conn:
            _ = self.conn.executemany(
                "INSERT OR IGNORE INTO dlsite_skipped (product_id) VALUES (?)",
                [(value,) for value in ids],
            )

    def replace_vndb_tags(self, tags: Iterable[VndbTag]) -> int:
        """Replace the VNDB tag tree in one transaction; returns the tag count."""
        with self.conn:
            _ = self.conn.execute("DELETE FROM vndb_tags")
            cursor = self.conn.executemany(
                "INSERT OR REPLACE INTO vndb_tags "
                + "(tag_id, name, category, meta, applicable, parents) "
                + "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        tag.tag_id,
                        tag.name,
                        tag.category,
                        int(tag.meta),
                        int(tag.applicable),
                        json.dumps(list(tag.parents)),
                    )
                    for tag in tags
                ],
            )
        return cursor.rowcount

    def vndb_tags(self) -> dict[str, VndbTag]:
        """The stored VNDB tag tree by tag ID; empty before the first dump."""
        found = cast(
            list[tuple[str, str, str, int, int, str]],
            self.conn.execute(
                "SELECT tag_id, name, category, meta, applicable, parents "
                + "FROM vndb_tags"
            ).fetchall(),
        )
        tags: dict[str, VndbTag] = {}
        for tag_id, name, category, meta, applicable, parents in found:
            raw = cast(object, json.loads(parents))
            tags[tag_id] = VndbTag(
                tag_id,
                name,
                category,
                bool(meta),
                bool(applicable),
                tuple(str(parent) for parent in cast(list[object], raw))
                if isinstance(raw, list)
                else (),
            )
        return tags

    def replace_steam_tag_names(self, names: Mapping[str, str], now: str) -> None:
        """Store Steam's tag list; an empty list keeps the stored names."""
        if not names:
            return
        with self.conn:
            _ = self.conn.execute("DELETE FROM steam_tag_names")
            _ = self.conn.executemany(
                "INSERT INTO steam_tag_names (tag_id, name, checked_at) VALUES (?, ?, ?)",
                [(tag_id, name, now) for tag_id, name in sorted(names.items())],
            )

    def steam_tag_names(self) -> dict[str, str]:
        return {
            str(tag_id): str(name)
            for tag_id, name in _rows(
                self.conn.execute("SELECT tag_id, name FROM steam_tag_names")
            )
        }

    def steam_tag_names_checked_at(self) -> str | None:
        row = cast(
            tuple[str | None],
            self.conn.execute("SELECT MAX(checked_at) FROM steam_tag_names").fetchone(),
        )
        return row[0]

    def has_dlsite_genres(self) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM dlsite_genres LIMIT 1").fetchone()
            is not None
        )

    def dlsite_genre_names(
        self, genre_ids: Iterable[str] | None = None
    ) -> dict[str, str]:
        if genre_ids is None:
            found = _rows(
                self.conn.execute("SELECT genre_id, name_en FROM dlsite_genres")
            )
        else:
            wanted = list(dict.fromkeys(str(gid) for gid in genre_ids))
            if not wanted:
                return {}
            marks = ", ".join(["?"] * len(wanted))
            found = _rows(
                self.conn.execute(
                    f"SELECT genre_id, name_en FROM dlsite_genres WHERE genre_id IN ({marks})",
                    wanted,
                )
            )
        return {
            str(genre_id): str(name_en)
            for genre_id, name_en in found
            if name_en is not None
        }

    def upsert_dlsite_genres(self, genres: Mapping[str, str], now: str) -> None:
        if not genres:
            return
        with self.conn:
            _ = self.conn.executemany(
                "INSERT INTO dlsite_genres (genre_id, name_en, checked_at) "
                + "VALUES (?, ?, ?) ON CONFLICT(genre_id) DO UPDATE SET "
                + "name_en = excluded.name_en, checked_at = excluded.checked_at",
                [(str(genre_id), name_en, now) for genre_id, name_en in genres.items()],
            )

    def unknown_dlsite_genres(self, genre_ids: Iterable[str]) -> list[str]:
        wanted = list(dict.fromkeys(str(gid) for gid in genre_ids))
        if not wanted:
            return []
        known = set(self.dlsite_genre_names(wanted))
        return [gid for gid in wanted if gid not in known]

    def mark_sweep_completed(self, source: str, now: str) -> None:
        with self.conn:
            _ = self.conn.execute(
                "INSERT INTO source_status (source, sweep_completed_at) VALUES (?, ?) "
                + "ON CONFLICT(source) DO UPDATE SET sweep_completed_at = excluded.sweep_completed_at",
                (source, now),
            )

    def source_status(self, source: str) -> dict[str, str | None]:
        row = cast(
            tuple[str | None, str | None, str | None, str | None] | None,
            self.conn.execute(
                "SELECT last_success_at, last_error, last_error_at, sweep_completed_at "
                + "FROM source_status WHERE source = ?",
                (source,),
            ).fetchone(),
        )
        keys = ("last_success_at", "last_error", "last_error_at", "sweep_completed_at")
        if row is None:
            return dict.fromkeys(keys)
        return dict(zip(keys, row, strict=True))

    def run_record(self, run_id: int) -> dict[str, object] | None:
        """One run as `recent_runs` gives it, or None."""
        found = self._runs(
            "SELECT id, started_at, finished_at, published, tag_map FROM runs "
            + "WHERE id = ?",
            (run_id,),
        )
        return found[0] if found else None

    def last_published_run(self) -> dict[str, object] | None:
        found = self._runs(
            "SELECT id, started_at, finished_at, published, tag_map FROM runs "
            + "WHERE published IS NOT NULL ORDER BY id DESC LIMIT 1",
            (),
        )
        return found[0] if found else None

    def recent_runs(self, limit: int = 5) -> list[dict[str, object]]:
        return self._runs(
            "SELECT id, started_at, finished_at, published, tag_map FROM runs "
            + "ORDER BY id DESC LIMIT ?",
            (limit,),
        )

    def _runs(self, sql: str, params: tuple[object, ...]) -> list[dict[str, object]]:
        runs = _rows(self.conn.execute(sql, params))
        result: list[dict[str, object]] = []
        for run_id, started_at, finished_at, published, tag_map in runs:
            sources = _rows(
                self.conn.execute(
                    "SELECT source, status, rows, requests, detail FROM run_sources "
                    + "WHERE run_id = ? ORDER BY source",
                    (run_id,),
                )
            )
            result.append(
                {
                    "id": run_id,
                    "started_at": started_at,
                    "finished_at": finished_at,
                    "published": published,
                    "tag_map": cast(object, json.loads(tag_map))
                    if isinstance(tag_map, str)
                    else None,
                    "sources": [
                        {
                            "source": source,
                            "status": status,
                            "rows": rows,
                            "requests": requests,
                            "detail": detail,
                        }
                        for source, status, rows, requests, detail in sources
                    ],
                }
            )
        return result


def open_stores(data_dir: str) -> tuple[CatalogStore, StateStore]:
    os.makedirs(data_dir, exist_ok=True)
    return (
        CatalogStore(os.path.join(data_dir, CATALOG_FILE)),
        StateStore(os.path.join(data_dir, STATE_FILE)),
    )
