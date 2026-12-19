# SPDX-License-Identifier: GPL-3.0-or-later
"""What the catalog builder and the app must agree on.

Imported by both `catalog_server` and `core.catalog`, so it must not import
anything else from the app.
"""

from typing import TypedDict

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS: frozenset[int] = frozenset({1})

# Object keys in the bucket. A breaking schema change publishes under v2/.
MANIFEST_KEY = "v1/manifest.json"
SNAPSHOT_PREFIX = "v1/snapshots/"

SOURCES: tuple[str, ...] = (
    "f95",
    "lc",
    "dlsite",
    "ryuugames",
    "vndb",
    "steam",
    "itch",
    "animesharing",
)

# Manifest fields.
MANIFEST_SCHEMA_VERSION = "schema_version"
MANIFEST_GENERATED_AT = "generated_at"
MANIFEST_SNAPSHOT = "snapshot"
MANIFEST_SOURCES = "sources"
SNAPSHOT_PATH = "path"
SNAPSHOT_SIZE = "size"
SNAPSHOT_SHA256 = "sha256"
SNAPSHOT_UNCOMPRESSED_SIZE = "uncompressed_size"
SOURCE_COUNT = "count"
SOURCE_UPDATED_AT = "updated_at"

# Keys of the snapshot's `meta(key, value)` table.
META_SCHEMA_VERSION = "schema_version"
META_BUILT_AT = "built_at"

# Optional `listing_relations` table (added in schema 1; older snapshots lack
# it and readers fall back to `game_groups` alone). Each row links a canonical
# group member (`src`, `id`) to another exact listing of the same work
# (`alt_src`, `alt_id`) that is not in that group. It never changes
# `game_groups`, so group members, keys and primaries stay as older apps read
# them, and an alternative never gets a Discover card of its own.
LISTING_RELATIONS_TABLE = "listing_relations"
LISTING_RELATION_COLUMNS: tuple[str, ...] = (
    "src",
    "id",
    "alt_src",
    "alt_id",
    "relation",
    "evidence",
    "language",
    "edition",
)
# `relation`: an alternative names exactly one work, the anchor's; an
# ambiguous listing names several works and is shown for review only.
RELATION_ALTERNATIVE = "alternative"
RELATION_AMBIGUOUS = "ambiguous"
LISTING_RELATIONS: frozenset[str] = frozenset(
    {RELATION_ALTERNATIVE, RELATION_AMBIGUOUS}
)
# `evidence`: the work code in an Anime-Sharing thread title, or a store link
# a forum thread's first post states.
EVIDENCE_WORK_CODE = "work_code"
EVIDENCE_STATED_LINK = "stated_link"


class ListingRelation(TypedDict):
    """One `listing_relations` row."""

    src: str
    id: str
    alt_src: str
    alt_id: str
    relation: str
    evidence: str
    language: str | None
    edition: str | None
