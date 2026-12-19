# SPDX-License-Identifier: GPL-3.0-or-later
"""Build optional enrichment packages beside the core snapshot.

A package is a small SQLite database, xz-compressed and named after its own
SHA-256. It holds data most apps never show (itch.io screenshots, DLsite
samples, Steam screenshots and artwork roles), so the core snapshot does
not grow for every user. The package
has no build time in it: the same content gives the same file, and a later
manifest can declare those bytes again for its new core.
"""

import hashlib
import logging
import lzma
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from core.catalog_format import (
    GALLERY_PACKAGE_SCHEMA,
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLES,
    MAX_GALLERY_IMAGES,
    MAX_PACKAGE_BYTES,
    MAX_PACKAGE_UNCOMPRESSED_BYTES,
    META_PACKAGE_FORMAT,
    META_PACKAGE_KIND,
    PACKAGE_FORMAT_VERSION,
    PACKAGE_KIND_GALLERY,
    gallery_url_allowed,
    package_name,
)

from .config import XZ_PRESET
from .store import CatalogStore, StateStore

log = logging.getLogger("catalog_server.packages")

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class GalleryListing:
    provider: str
    listing_id: str
    revision: str
    urls: tuple[str, ...]
    # The role of each URL, same order; empty means all screenshots.
    roles: tuple[str, ...] = ()

    def assets(self) -> list[tuple[str, str]]:
        roles = self.roles or (GALLERY_ROLE_SCREENSHOT,) * len(self.urls)
        return list(zip(roles, self.urls, strict=True))


@dataclass(frozen=True)
class Package:
    kind: str
    path: str
    name: str
    size: int
    sha256: str
    uncompressed_size: int
    # Listings with at least one reference.
    rows: int
    # Distinct references and listing-to-reference rows.
    assets: int
    references: int


def _current_itch_revisions(catalog: CatalogStore) -> dict[str, str]:
    rows = cast(
        list[tuple[str, str]],
        catalog.conn.execute(
            "SELECT id, updated_at FROM itch_games "
            + "WHERE removed_at IS NULL AND updated_at IS NOT NULL"
        ).fetchall(),
    )
    return {str(game_id): str(updated_at) for game_id, updated_at in rows}


def gallery_listings(catalog: CatalogStore, state: StateStore) -> list[GalleryListing]:
    """The staged itch.io screenshots that still describe the core's listing.

    A staged entry joins only the live core row with the same ID and the same
    revision (the game's `updated_at` when it was read). Orphaned, removed and
    changed games are left out, so their references wait for the next read.
    Only https links on itch.io image hosts go out, each once per listing, in
    page order, at most MAX_GALLERY_IMAGES.
    """
    current = _current_itch_revisions(catalog)
    listings: list[GalleryListing] = []
    for raw_id, (revision, urls) in sorted(state.itch_gallery().items()):
        game_id = raw_id.strip().lower()
        if game_id != raw_id or current.get(game_id) != revision:
            continue
        kept: list[str] = []
        for url in urls:
            if url in kept or not gallery_url_allowed("itch", url):
                continue
            kept.append(url)
            if len(kept) >= MAX_GALLERY_IMAGES:
                break
        if kept:
            listings.append(GalleryListing("itch", game_id, revision, tuple(kept)))
    return listings


# Store providers: the core column that holds the revision staged
# references were read at (DLsite: the details read time; Steam: the asset
# change time). A listing whose core row moved on is left out.
_STORE_REVISIONS: dict[str, tuple[str, str, str]] = {
    "dlsite": ("dlsite_works", "product_id", "details_checked_at"),
    "steam": ("steam_apps", "app_id", "asset_revision"),
}


def _store_revisions(catalog: CatalogStore, provider: str) -> dict[str, str]:
    table, key, column = _STORE_REVISIONS[provider]
    columns = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            catalog.conn.execute(f"PRAGMA table_info({table})").fetchall(),
        )
    }
    if column not in columns:
        return {}
    rows = cast(
        list[tuple[object, object]],
        catalog.conn.execute(
            f"SELECT {key}, {column} FROM {table} "
            + f"WHERE removed_at IS NULL AND {column} IS NOT NULL"
        ).fetchall(),
    )
    return {str(listing_id): str(revision) for listing_id, revision in rows}


def store_gallery_listings(
    catalog: CatalogStore, state: StateStore
) -> list[GalleryListing]:
    """Staged DLsite samples and Steam artwork that still match their core
    row's revision, on the provider's image hosts only, each URL once per
    listing, in staged order, at most MAX_GALLERY_IMAGES."""
    listings: list[GalleryListing] = []
    for provider in _STORE_REVISIONS:
        current = _store_revisions(catalog, provider)
        for listing_id, (revision, assets) in sorted(
            state.provider_gallery(provider).items()
        ):
            if current.get(listing_id) != revision:
                continue
            kept: list[tuple[str, str]] = []
            for role, url in assets:
                if (
                    role not in GALLERY_ROLES
                    or any(url == seen for _role, seen in kept)
                    or not gallery_url_allowed(provider, url)
                ):
                    continue
                kept.append((role, url))
                if len(kept) >= MAX_GALLERY_IMAGES:
                    break
            if kept:
                listings.append(
                    GalleryListing(
                        provider,
                        listing_id,
                        revision,
                        tuple(url for _role, url in kept),
                        tuple(role for role, _url in kept),
                    )
                )
    return listings


def _write_gallery_db(path: str, listings: Sequence[GalleryListing]) -> tuple[int, int]:
    conn = sqlite3.connect(path)
    try:
        _ = conn.execute("PRAGMA journal_mode=OFF")
        _ = conn.executescript(GALLERY_PACKAGE_SCHEMA)
        assets: dict[tuple[str, str, str], int] = {}
        references = 0
        with conn:
            _ = conn.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [
                    (META_PACKAGE_KIND, PACKAGE_KIND_GALLERY),
                    (META_PACKAGE_FORMAT, str(PACKAGE_FORMAT_VERSION)),
                ],
            )
            for listing in listings:
                for position, (role, url) in enumerate(listing.assets()):
                    key = (listing.provider, role, url)
                    asset_id = assets.get(key)
                    if asset_id is None:
                        asset_id = assets[key] = len(assets) + 1
                        _ = conn.execute(
                            "INSERT INTO gallery_assets "
                            + "(asset_id, provider, role, url) VALUES (?, ?, ?, ?)",
                            (asset_id, *key),
                        )
                    _ = conn.execute(
                        "INSERT INTO gallery_listings (provider, listing_id, "
                        + "revision, position, asset_id) VALUES (?, ?, ?, ?, ?)",
                        (
                            listing.provider,
                            listing.listing_id,
                            listing.revision,
                            position,
                            asset_id,
                        ),
                    )
                    references += 1
        _ = conn.execute("VACUUM")
    finally:
        conn.close()
    return len(assets), references


def _compress(raw_path: str, xz_path: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    compressor = lzma.LZMACompressor(preset=XZ_PRESET)
    size = 0
    with open(raw_path, "rb") as source, open(xz_path, "wb") as target:
        while chunk := source.read(_CHUNK):
            data = compressor.compress(chunk)
            digest.update(data)
            size += len(data)
            _ = target.write(data)
        data = compressor.flush()
        digest.update(data)
        size += len(data)
        _ = target.write(data)
    return size, digest.hexdigest()


def build_gallery_package(
    listings: Sequence[GalleryListing], out_dir: str
) -> Package | None:
    """Write the gallery package, or None when there is nothing to publish or
    it would exceed what readers accept."""
    if not listings:
        return None
    os.makedirs(out_dir, exist_ok=True)
    raw_path = os.path.join(out_dir, "package.tmp.sqlite")
    xz_tmp = os.path.join(out_dir, "package.tmp.sqlite.xz")
    for path in (raw_path, xz_tmp):
        if os.path.exists(path):
            os.remove(path)
    try:
        assets, references = _write_gallery_db(raw_path, listings)
        uncompressed_size = os.path.getsize(raw_path)
        size, sha256 = _compress(raw_path, xz_tmp)
    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)
    if size > MAX_PACKAGE_BYTES or uncompressed_size > MAX_PACKAGE_UNCOMPRESSED_BYTES:
        os.remove(xz_tmp)
        log.error(
            "gallery package too large (%d bytes, %d installed); not published",
            size,
            uncompressed_size,
        )
        return None
    name = package_name(PACKAGE_KIND_GALLERY, sha256)
    path = os.path.join(out_dir, name)
    os.replace(xz_tmp, path)
    return Package(
        PACKAGE_KIND_GALLERY,
        path,
        name,
        size,
        sha256,
        uncompressed_size,
        len(listings),
        assets,
        references,
    )


def build_packages(
    catalog: CatalogStore, state: StateStore, out_dir: str
) -> list[Package]:
    """Every optional package for this core. A failure leaves it out: the core
    publishes without optional data."""
    try:
        package = build_gallery_package(
            [
                *gallery_listings(catalog, state),
                *store_gallery_listings(catalog, state),
            ],
            out_dir,
        )
    except Exception:  # noqa: BLE001 - optional data must not block the core
        log.exception("building the gallery package failed; publishing the core only")
        return []
    return [package] if package is not None else []
