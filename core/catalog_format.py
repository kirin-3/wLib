# SPDX-License-Identifier: GPL-3.0-or-later
"""What the catalog builder and the app must agree on.

Imported by both `catalog_server` and `core.catalog`, so it must not import
anything else from the app.
"""

from typing import TypedDict
from urllib.parse import urlsplit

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
# Readers refuse a larger manifest; the builder drops optional package
# descriptors before it publishes one this large.
MAX_MANIFEST_BYTES = 64 * 1024

# Optional enrichment packages: the manifest's `packages` list (older apps
# ignore the key). Each descriptor binds one package file to the core snapshot
# it was built for (`core_sha256` = that snapshot's SHA256). The core stays
# complete without them. A package file is an xz-compressed SQLite database
# named after its own SHA-256, so a file never changes once published and a
# later manifest can declare the same bytes for a new core.
MANIFEST_PACKAGES = "packages"
PACKAGE_PREFIX = "v1/packages/"
PACKAGE_KIND = "kind"
PACKAGE_FORMAT = "format"
PACKAGE_CORE_SHA256 = "core_sha256"
PACKAGE_ROWS = "rows"
# A descriptor's path, size, sha256 and uncompressed_size use the SNAPSHOT_* keys.
PACKAGE_FORMAT_VERSION = 1
SUPPORTED_PACKAGE_FORMATS: frozenset[int] = frozenset({1})
# Screenshot references per listing. Release evidence is a later kind.
PACKAGE_KIND_GALLERY = "gallery"
PACKAGE_KINDS: frozenset[str] = frozenset({PACKAGE_KIND_GALLERY})
MAX_PACKAGES = 4
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_PACKAGE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_GALLERY_IMAGES = 30
MAX_ASSET_URL_LENGTH = 1024
# Hosts a gallery reference may point to, by provider.
GALLERY_HOSTS: dict[str, tuple[str, ...]] = {"itch": ("itch.zone", "itch.io")}
GALLERY_ROLE_SCREENSHOT = "screenshot"


def package_name(kind: str, sha256: str) -> str:
    """`gallery` + digest → `gallery-<sha256>.sqlite.xz`."""
    return f"{kind}-{sha256}.sqlite.xz"


# Keys of a package's `meta(key, value)` table. No build time, so a package
# with the same content is the same file.
META_PACKAGE_KIND = "package_kind"
META_PACKAGE_FORMAT = "package_format"

# `gallery_assets` holds each image reference once (by provider, role and
# URL). `gallery_listings` gives every listing its own ordered references and
# the listing revision (itch.io: the game's `updated_at`) they were read at,
# so a reader can reject references a newer core no longer describes.
GALLERY_PACKAGE_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE gallery_assets (
    asset_id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    role TEXT NOT NULL,
    url TEXT NOT NULL,
    UNIQUE (provider, role, url)
);
CREATE TABLE gallery_listings (
    provider TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    position INTEGER NOT NULL,
    asset_id INTEGER NOT NULL REFERENCES gallery_assets (asset_id),
    PRIMARY KEY (provider, listing_id, position)
) WITHOUT ROWID;
"""
GALLERY_PACKAGE_TABLES: frozenset[str] = frozenset(
    {"meta", "gallery_assets", "gallery_listings"}
)


def gallery_url_allowed(provider: str, url: str) -> bool:
    """An https reference on one of the provider's image hosts, without
    credentials, whitespace or an unusual length."""
    if not 0 < len(url) <= MAX_ASSET_URL_LENGTH or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or port:
        return False
    return any(
        host == domain or host.endswith("." + domain)
        for domain in GALLERY_HOSTS.get(provider, ())
    )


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
