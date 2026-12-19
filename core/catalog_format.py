# SPDX-License-Identifier: GPL-3.0-or-later
"""What the catalog builder and the app must agree on.

Imported by both `catalog_server` and `core.catalog`, so it must not import
anything else from the app.
"""

import re
from typing import TypedDict, cast
from urllib.parse import parse_qsl, unquote, urlsplit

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
# Screenshot references per listing.
PACKAGE_KIND_GALLERY = "gallery"
# Release evidence per listing (enrich-vndb-metadata): every release of an
# eligible VNDB work. Apps without this kind skip its descriptor.
PACKAGE_KIND_RELEASES = "releases"
PACKAGE_KINDS: frozenset[str] = frozenset({PACKAGE_KIND_GALLERY, PACKAGE_KIND_RELEASES})
MAX_PACKAGES = 4
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_PACKAGE_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_GALLERY_IMAGES = 30
MAX_ASSET_URL_LENGTH = 1024
# Hosts a gallery reference may point to, by provider. Older apps know only
# itch.io and ignore references of the other providers.
GALLERY_HOSTS: dict[str, tuple[str, ...]] = {
    "itch": ("itch.zone", "itch.io"),
    "dlsite": ("img.dlsite.jp",),
    "steam": ("steamstatic.com",),
    "vndb": ("t.vndb.org",),
}
GALLERY_ROLE_SCREENSHOT = "screenshot"
# Steam screenshots Steam marks as mature content, and VNDB screenshots
# voted suggestive, explicit or violent: a content class of their own, never
# mixed into the all-ages `screenshot` role.
GALLERY_ROLE_SCREENSHOT_MATURE = "screenshot_mature"
# VNDB screenshots without content votes: not known to be safe.
GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED = "screenshot_unclassified"
# Store artwork roles (Steam's asset names). The core keeps only the library
# capsule (`cover_url`) and header (`header_url`); the package adds the rest.
GALLERY_ART_ROLES: tuple[str, ...] = (
    "header",
    "main_capsule",
    "small_capsule",
    "hero_capsule",
    "library_capsule",
    "library_capsule_2x",
    "library_hero",
)
GALLERY_ROLES: frozenset[str] = frozenset(
    {
        GALLERY_ROLE_SCREENSHOT,
        GALLERY_ROLE_SCREENSHOT_MATURE,
        GALLERY_ROLE_SCREENSHOT_UNCLASSIFIED,
        *GALLERY_ART_ROLES,
    }
)

# VNDB image content classes, from the average of the users' flag votes
# (`sexual` and `violence`, 0 to 2). No votes is "unclassified", never safe.
VNDB_CONTENT_SAFE = "safe"
VNDB_CONTENT_SUGGESTIVE = "suggestive"
VNDB_CONTENT_EXPLICIT = "explicit"
VNDB_CONTENT_VIOLENT = "violent"
VNDB_CONTENT_UNCLASSIFIED = "unclassified"


def vndb_image_content(sexual: object, violence: object, votecount: object) -> str:
    """The content class of one VNDB image, by VNDB's rounded vote levels."""
    if (
        isinstance(votecount, bool)
        or not isinstance(votecount, int)
        or votecount <= 0
        or isinstance(sexual, bool)
        or not isinstance(sexual, (int, float))
        or isinstance(violence, bool)
        or not isinstance(violence, (int, float))
        or not 0 <= sexual <= 2
        or not 0 <= violence <= 2
    ):
        return VNDB_CONTENT_UNCLASSIFIED
    if sexual >= 1.5:
        return VNDB_CONTENT_EXPLICIT
    if sexual >= 0.5:
        return VNDB_CONTENT_SUGGESTIVE
    if violence >= 0.5:
        return VNDB_CONTENT_VIOLENT
    return VNDB_CONTENT_SAFE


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
# Optional facts of a gallery asset (VNDB: dimensions, content votes and the
# release a screenshot shows). Readers that do not know the table ignore it,
# and an asset without a row has no known facts.
GALLERY_ASSET_FACTS_TABLE = """
CREATE TABLE gallery_asset_facts (
    asset_id INTEGER NOT NULL REFERENCES gallery_assets (asset_id),
    listing_id TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    sexual REAL,
    violence REAL,
    votecount INTEGER,
    release_id TEXT,
    PRIMARY KEY (asset_id, listing_id)
) WITHOUT ROWID;
"""

# The release package: one JSON record per release (`release_evidence`) and
# the listings each release belongs to (`release_listings`, VNDB: the VN ID
# and its release type). `meta.observed_at` is when the builder finished
# reading the generation: every record in it is at most that old.
META_RELEASES_OBSERVED_AT = "observed_at"
RELEASE_PACKAGE_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE release_evidence (
    provider TEXT NOT NULL,
    release_id TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (provider, release_id)
) WITHOUT ROWID;
CREATE TABLE release_listings (
    provider TEXT NOT NULL,
    listing_id TEXT NOT NULL,
    release_id TEXT NOT NULL,
    rtype TEXT,
    PRIMARY KEY (provider, listing_id, release_id)
) WITHOUT ROWID;
"""
RELEASE_PACKAGE_TABLES: frozenset[str] = frozenset(
    {"meta", "release_evidence", "release_listings"}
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
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port is not None
        or "\\" in url
        or any(ord(c) < 32 for c in url)
    ):
        return False
    return any(
        host == domain or host.endswith("." + domain)
        for domain in GALLERY_HOSTS.get(provider, ())
    )


# Optional `listing_previews` table (enrich-community-provider-metadata).
# A row is one list preview reference of a listing (`src`, `id`) that passed
# the builder's documented qualification; thread tables keep their own
# URL-only rule. Older snapshots lack the table, and an empty table means no
# provider is qualified. `variant` tells a small list thumbnail from the
# larger preview of the same image.
LISTING_PREVIEWS_TABLE = "listing_previews"
LISTING_PREVIEW_COLUMNS: tuple[str, ...] = (
    "src",
    "id",
    "variant",
    "url",
    "observed_at",
)
PREVIEW_VARIANT_THUMBNAIL = "thumbnail"
PREVIEW_VARIANT_PREVIEW = "preview"
PREVIEW_VARIANTS: tuple[str, ...] = (PREVIEW_VARIANT_PREVIEW, PREVIEW_VARIANT_THUMBNAIL)
# Hosts a preview reference, and every URL nested in it (an image proxy's
# target), may point to, by provider. No host is approved yet: Anime-Sharing
# previews go through a signed proxy to third-party image hosts (see
# docs/catalog.md, "Anime-Sharing preview qualification"), so builder and app
# both refuse every reference until a host is added here.
PREVIEW_HOSTS: dict[str, tuple[str, ...]] = {"animesharing": ()}
# Query keys that make a reference sensitive or short-lived on any hop.
PREVIEW_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {"hash", "token", "sig", "signature", "key", "expires", "auth", "password"}
)
_NESTED_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)


def _host_allowed(host: str, domains: tuple[str, ...]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def ryuu_cover_allowed(url: str) -> bool:
    """Only direct first-party upload paths, in both builder and app."""
    if (
        not url.startswith("https://www.ryuugames.com/wp-content/uploads/")
        or len(url) > 1024
    ):
        return False
    path = unquote(url)
    return (
        not any(c.isspace() or ord(c) < 32 or c in "\\?#%" for c in path)
        and ".." not in path.split("/")
        and not path.endswith("/")
    )


def preview_url_allowed(
    provider: str, url: str, hosts: tuple[str, ...] | None = None
) -> bool:
    """An https reference whose host and every nested hop's host are on the
    provider's approved hosts (`PREVIEW_HOSTS`, or `hosts`), with no
    credentials, port, whitespace, unusual length or sensitive query key on
    any hop. Fails closed: an unknown provider or an empty host list refuses."""
    domains = PREVIEW_HOSTS.get(provider, ()) if hosts is None else hosts
    if not domains or not 0 < len(url) <= MAX_ASSET_URL_LENGTH:
        return False
    if any(c.isspace() for c in url):
        return False
    pending = [url]
    seen: set[str] = set()
    while pending:
        hop = pending.pop()
        if hop in seen:
            continue
        seen.add(hop)
        if len(seen) > 8:
            return False
        try:
            parts = urlsplit(hop)
            host = (parts.hostname or "").lower().rstrip(".")
            port = parts.port
        except ValueError:
            return False
        if (
            parts.scheme.lower() != "https"
            or parts.username is not None
            or parts.password is not None
            or port is not None
            or parts.fragment
            or "\\" in hop
            or any(ord(c) < 32 for c in hop)
        ):
            return False
        if not _host_allowed(host, domains):
            return False
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            if key.casefold() in PREVIEW_SENSITIVE_KEYS:
                return False
            pending.extend(_NESTED_URL_RE.findall(unquote(value)))
        # Nested targets in the path, also percent-encoded more than once.
        path = parts.path
        for _ in range(3):
            pending.extend(_NESTED_URL_RE.findall(path))
            decoded = unquote(path)
            if decoded == path:
                break
            path = decoded
        pending.extend(cast(list[str], _NESTED_URL_RE.findall(unquote(parts.query))))
    return True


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
