# SPDX-License-Identifier: GPL-3.0-or-later
"""What the catalog builder and the app must agree on.

Imported by both `catalog_server` and `core.catalog`, so it must not import
anything else from the app.
"""

import hashlib
import lzma
import re
import struct
from typing import Protocol, TypedDict, cast
from urllib.parse import parse_qsl, unquote, urlsplit

SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS: frozenset[int] = frozenset({1})

# Object keys in the bucket. A breaking schema change publishes under v2/.
MANIFEST_KEY = "v1/manifest.json"
SNAPSHOT_PREFIX = "v1/snapshots/"

# Every listing row has `first_seen TEXT NOT NULL`: the UTC time
# (`2026-12-25T06:00:22Z`) at which the catalog first saw the listing. A later
# read, a removal and a return keep it. Discover works out which games are new
# from it, so a lost builder database must start again from the newest published
# snapshot, which has the dates, and not from zero (docs/catalog.md).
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
# Number of game groups: the cards Discover shows with every site on. The app
# does not read it; wlib.app shows it.
MANIFEST_GAMES = "games"
# Who may use the server, for people and AI agents who read the manifest. The
# app does not read it.
MANIFEST_NOTICE = "notice"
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
# the listing revision (itch.io: the core's `asset_revision` digest) they were read at,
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


# Core patches (support-incremental-catalog-updates) ---------------------
#
# The manifest's optional `core_patches` list (older apps ignore the key)
# holds at most one descriptor today: how to rebuild the manifest's core
# from the core published just before it. A patch never replaces the full
# snapshot, which stays in the manifest for every client.
#
# Digests: `base_sha256` and `target_sha256` are SHA-256 of the
# *decompressed* SQLite files (`catalog.db` on the client), `base_size` and
# `target_size` their exact lengths. `base_core_sha256` and
# `target_core_sha256` are the SHA-256 of the compressed snapshots (the
# manifest's `snapshot.sha256`), so a descriptor is bound to one manifest
# core. `size` and `sha256` describe the patch file as transferred;
# `uncompressed_size` is the exact length of its decoded stream.
MANIFEST_CORE_PATCHES = "core_patches"
PATCH_PREFIX = "v1/patches/"
PATCH_FORMAT = "format"
PATCH_BASE_CORE_SHA256 = "base_core_sha256"
PATCH_BASE_SHA256 = "base_sha256"
PATCH_BASE_SIZE = "base_size"
PATCH_TARGET_CORE_SHA256 = "target_core_sha256"
PATCH_TARGET_SHA256 = "target_sha256"
PATCH_TARGET_SIZE = "target_size"
# A descriptor's path, size, sha256 and uncompressed_size use the SNAPSHOT_* keys.
CORE_PATCH_FORMAT_VERSION = 1
SUPPORTED_CORE_PATCH_FORMATS: frozenset[int] = frozenset({1})
MAX_CORE_PATCHES = 2
# Longest single copy or literal instruction. The encoder splits longer runs,
# so a decoder never buffers more than this for one instruction.
CORE_PATCH_MAX_OP = 16 * 1024 * 1024
# Decoder memory for the xz stream (preset 6 needs about 9 MiB).
CORE_PATCH_XZ_MEMLIMIT = 128 * 1024 * 1024

# Decoded patch stream, all integers big-endian:
#   magic  b"WLIBCP" + format (u16)
#   header base_size (u64), target_size (u64), base sha256 (32 bytes),
#          target sha256 (32 bytes)
#   instructions, written in target order until END:
#     b"C" offset (u64) length (u32): copy base[offset:offset + length]
#     b"L" length (u32) + bytes:      literal target bytes
#     b"E":                           end; nothing may follow
# Every length is 1..CORE_PATCH_MAX_OP; copies stay inside the base; the
# output is exactly target_size bytes.
CORE_PATCH_MAGIC = b"WLIBCP"
_PATCH_HEADER = struct.Struct(">6sHQQ32s32s")
_PATCH_COPY = struct.Struct(">QI")
_PATCH_LITERAL = struct.Struct(">I")
PATCH_OP_COPY = b"C"
PATCH_OP_LITERAL = b"L"
PATCH_OP_END = b"E"


def core_patch_name(sha256: str) -> str:
    """Patch file name: named by its own digest, so it never changes."""
    return f"core-{sha256}.patch.xz"


class CorePatchError(ValueError):
    """A patch that is malformed, oversized or for other bytes."""


class _Readable(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...


class _SeekableReadable(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...

    def seek(self, offset: int, whence: int = 0, /) -> int: ...


class _Sink(Protocol):
    def write(self, data: bytes, /) -> int: ...


def core_patch_header(
    base_size: int, target_size: int, base_sha256: str, target_sha256: str
) -> bytes:
    return _PATCH_HEADER.pack(
        CORE_PATCH_MAGIC,
        CORE_PATCH_FORMAT_VERSION,
        base_size,
        target_size,
        bytes.fromhex(base_sha256),
        bytes.fromhex(target_sha256),
    )


def core_patch_copy(offset: int, length: int) -> bytes:
    return PATCH_OP_COPY + _PATCH_COPY.pack(offset, length)


def core_patch_literal(length: int) -> bytes:
    """The instruction head; the `length` literal bytes follow it."""
    return PATCH_OP_LITERAL + _PATCH_LITERAL.pack(length)


class _BoundedXzReader:
    """Decode an xz stream and refuse more than `limit` decoded bytes,
    trailing data after the stream, or a second stream."""

    def __init__(self, source: _Readable, limit: int) -> None:
        self._source: _Readable = source
        self._limit: int = limit
        self._decoder: lzma.LZMADecompressor = lzma.LZMADecompressor(
            format=lzma.FORMAT_XZ, memlimit=CORE_PATCH_XZ_MEMLIMIT
        )
        self._buffer: bytearray = bytearray()
        self.decoded: int = 0

    def _fill(self, wanted: int) -> None:
        while len(self._buffer) < wanted:
            if self._decoder.eof:
                return
            if self._decoder.needs_input:
                data = self._source.read(_PATCH_READ)
                if not data:
                    raise CorePatchError("The patch stream ends early")
            else:
                data = b""
            try:
                out = self._decoder.decompress(data, max_length=_PATCH_READ)
            except lzma.LZMAError as exc:
                raise CorePatchError("The patch stream could not be decoded") from exc
            self.decoded += len(out)
            if self.decoded > self._limit:
                raise CorePatchError("The patch stream is larger than declared")
            self._buffer += out

    def read_exact(self, size: int) -> bytes:
        self._fill(size)
        if len(self._buffer) < size:
            raise CorePatchError("The patch stream ends early")
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def finish(self) -> None:
        """Nothing may follow END: no decoded bytes, no xz data."""
        self._fill(1)
        if self._buffer or not self._decoder.eof:
            raise CorePatchError("The patch has data after its end")
        if self._decoder.unused_data or self._source.read(1):
            raise CorePatchError("The patch has data after its end")
        if self.decoded != self._limit:
            raise CorePatchError("The patch stream has the wrong length")


_PATCH_READ = 256 * 1024


def apply_core_patch(
    base: _SeekableReadable,
    patch: _Readable,
    out: _Sink,
    *,
    base_size: int,
    base_sha256: str,
    target_size: int,
    target_sha256: str,
    decoded_size: int,
) -> str:
    """Rebuild the target from `base` (the verified old file, read only) and
    the compressed `patch`; write it to `out` and return its SHA-256.

    The caller checks the base digest first. This checks the header against
    the expected sizes and digests, every instruction against its bounds,
    the decoded length against `decoded_size`, and the result's digest.
    """
    reader = _BoundedXzReader(patch, decoded_size)
    try:
        header = _PATCH_HEADER.unpack(reader.read_exact(_PATCH_HEADER.size))
    except struct.error as exc:
        raise CorePatchError("The patch header is damaged") from exc
    magic, version, p_base_size, p_target_size, p_base_sha, p_target_sha = cast(
        tuple[bytes, int, int, int, bytes, bytes], header
    )
    if magic != CORE_PATCH_MAGIC or version not in SUPPORTED_CORE_PATCH_FORMATS:
        raise CorePatchError("The patch format is not supported")
    if (
        p_base_size != base_size
        or p_target_size != target_size
        or p_base_sha.hex() != base_sha256
        or p_target_sha.hex() != target_sha256
    ):
        raise CorePatchError("The patch is for other catalog files")
    hasher = hashlib.sha256()
    written = 0
    while True:
        op = reader.read_exact(1)
        if op == PATCH_OP_END:
            break
        if op == PATCH_OP_COPY:
            offset, length = cast(
                tuple[int, int], _PATCH_COPY.unpack(reader.read_exact(_PATCH_COPY.size))
            )
            if (
                not 0 < length <= CORE_PATCH_MAX_OP
                or offset + length > base_size
                or written + length > target_size
            ):
                raise CorePatchError("The patch copies outside its bounds")
            _ = base.seek(offset)
            left = length
            while left:
                data = base.read(min(left, _PATCH_READ))
                if not data:
                    raise CorePatchError("The base catalog is shorter than expected")
                left -= len(data)
                hasher.update(data)
                _ = out.write(data)
            written += length
        elif op == PATCH_OP_LITERAL:
            (length,) = cast(
                tuple[int],
                _PATCH_LITERAL.unpack(reader.read_exact(_PATCH_LITERAL.size)),
            )
            if not 0 < length <= CORE_PATCH_MAX_OP or written + length > target_size:
                raise CorePatchError("The patch writes outside its bounds")
            left = length
            while left:
                data = reader.read_exact(min(left, _PATCH_READ))
                left -= len(data)
                hasher.update(data)
                _ = out.write(data)
            written += length
        else:
            raise CorePatchError("The patch has an unknown instruction")
    reader.finish()
    if written != target_size:
        raise CorePatchError("The patch rebuilt the wrong length")
    digest = hasher.hexdigest()
    if digest != target_sha256:
        raise CorePatchError("The rebuilt catalog failed its checksum")
    return digest
