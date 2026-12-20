# SPDX-License-Identifier: GPL-3.0-or-later
"""Build optional enrichment packages beside the core snapshot.

A package is a small SQLite database, xz-compressed and named after its own
SHA-256. It holds data most apps never show (itch.io screenshots, DLsite
samples, Steam and VNDB screenshots and artwork roles, VNDB release
evidence), so the core snapshot does not grow for every user. The package
has no build time in it: the same content gives the same file, and a later
manifest can declare those bytes again for its new core.
"""

import hashlib
import json
import logging
import lzma
import os
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from core.catalog_format import (
    GALLERY_ASSET_FACTS_TABLE,
    GALLERY_PACKAGE_SCHEMA,
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLES,
    MAX_GALLERY_IMAGES,
    MAX_PACKAGE_BYTES,
    MAX_PACKAGE_UNCOMPRESSED_BYTES,
    META_PACKAGE_FORMAT,
    META_PACKAGE_KIND,
    META_RELEASES_OBSERVED_AT,
    PACKAGE_FORMAT_VERSION,
    PACKAGE_KIND_GALLERY,
    PACKAGE_KIND_RELEASES,
    RELEASE_PACKAGE_SCHEMA,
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
    # Optional facts of each URL, same order (VNDB: dimensions, content
    # votes, release); empty or None means none known.
    facts: tuple[Mapping[str, object] | None, ...] = ()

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
            "SELECT id, asset_revision FROM itch_games "
            + "WHERE removed_at IS NULL AND asset_revision IS NOT NULL"
        ).fetchall(),
    )
    return {str(game_id): str(updated_at) for game_id, updated_at in rows}


def gallery_listings(catalog: CatalogStore, state: StateStore) -> list[GalleryListing]:
    """The staged itch.io screenshots that still describe the core's listing.

    A staged entry joins only the live core row with the same ID and the same
    revision (the core's `asset_revision`: the digest of the screenshots the
    last data.json read found). Orphaned, removed and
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
    # VNDB: a digest of the screenshots read with the VN page.
    "vndb": ("vndb_vns", "vn_id", "asset_revision"),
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
        staged_facts = state.provider_gallery_facts(provider)
        for listing_id, (revision, assets) in sorted(
            state.provider_gallery(provider).items()
        ):
            known = staged_facts.get(listing_id, {})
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
                        tuple(known.get(url) for _role, url in kept) if known else (),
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
        if any(any(listing.facts) for listing in listings):
            _ = conn.executescript(GALLERY_ASSET_FACTS_TABLE)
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
                    if position < len(listing.facts) and (
                        facts := listing.facts[position]
                    ):
                        _insert_facts(conn, asset_id, listing.listing_id, facts)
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


def _fact_number(facts: Mapping[str, object], key: str) -> object:
    value = facts.get(key)
    return (
        value
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else None
    )


def _insert_facts(
    conn: sqlite3.Connection,
    asset_id: int,
    listing_id: str,
    facts: Mapping[str, object],
) -> None:
    release = facts.get("release_id")
    _ = conn.execute(
        "INSERT INTO gallery_asset_facts (asset_id, listing_id, width, height, sexual, "
        + "violence, votecount, release_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            asset_id,
            listing_id,
            _fact_number(facts, "width"),
            _fact_number(facts, "height"),
            _fact_number(facts, "sexual"),
            _fact_number(facts, "violence"),
            _fact_number(facts, "votecount"),
            release if isinstance(release, str) else None,
        ),
    )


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


def _publish_package(
    kind: str, out_dir: str, write: Callable[[str], tuple[int, int, int]]
) -> Package | None:
    """Write a package with `write(raw_path)` -> (rows, assets, references),
    compress it and name it after its digest; None when readers would refuse
    its size."""
    os.makedirs(out_dir, exist_ok=True)
    raw_path = os.path.join(out_dir, "package.tmp.sqlite")
    xz_tmp = os.path.join(out_dir, "package.tmp.sqlite.xz")
    for path in (raw_path, xz_tmp):
        if os.path.exists(path):
            os.remove(path)
    try:
        rows, assets, references = write(raw_path)
        uncompressed_size = os.path.getsize(raw_path)
        size, sha256 = _compress(raw_path, xz_tmp)
    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)
    if size > MAX_PACKAGE_BYTES or uncompressed_size > MAX_PACKAGE_UNCOMPRESSED_BYTES:
        os.remove(xz_tmp)
        log.error(
            "%s package too large (%d bytes, %d installed); not published",
            kind,
            size,
            uncompressed_size,
        )
        return None
    name = package_name(kind, sha256)
    path = os.path.join(out_dir, name)
    os.replace(xz_tmp, path)
    return Package(
        kind, path, name, size, sha256, uncompressed_size, rows, assets, references
    )


def build_gallery_package(
    listings: Sequence[GalleryListing], out_dir: str
) -> Package | None:
    """Write the gallery package, or None when there is nothing to publish or
    it would exceed what readers accept."""
    if not listings:
        return None

    def write(raw_path: str) -> tuple[int, int, int]:
        assets, references = _write_gallery_db(raw_path, listings)
        return len(listings), assets, references

    return _publish_package(PACKAGE_KIND_GALLERY, out_dir, write)


@dataclass(frozen=True)
class ReleaseEvidence:
    """The release package content: JSON records by release ID, and the
    (listing ID, release ID, release type) rows of the current core's VNs."""

    records: dict[str, str]
    listings: list[tuple[str, str, str | None]]
    observed_at: str


def vndb_release_evidence(
    catalog: CatalogStore, state: StateStore
) -> ReleaseEvidence | None:
    """The last complete evidence generation, limited to VNs the core lists.
    None when evidence is switched off (the rollback) or none is complete."""
    from .sources.vndb import EVIDENCE_GENERATION_KEY, evidence_enabled

    generation = state.get("vndb", EVIDENCE_GENERATION_KEY)
    if not evidence_enabled() or not isinstance(generation, dict):
        return None
    observed_at = cast(dict[str, object], generation).get("completed_at")
    if not isinstance(observed_at, str):
        return None
    current = {
        str(row[0])
        for row in cast(
            list[tuple[object]],
            catalog.conn.execute(
                "SELECT vn_id FROM vndb_vns WHERE removed_at IS NULL"
            ).fetchall(),
        )
    }
    records: dict[str, str] = {}
    by_listing: dict[str, list[tuple[str, str, str | None]]] = {}
    for record in state.vndb_release_evidence():
        release_id = record.get("release_id")
        vns = record.get("vns")
        if not isinstance(release_id, str) or not isinstance(vns, list):
            continue
        kept = False
        for entry in cast(list[object], vns):
            if not isinstance(entry, dict):
                continue
            link = cast(dict[str, object], entry)
            vn_id, rtype = link.get("vn_id"), link.get("rtype")
            if isinstance(vn_id, str) and vn_id in current:
                by_listing.setdefault(vn_id, []).append(
                    (vn_id, release_id, rtype if isinstance(rtype, str) else None)
                )
                kept = True
        if kept:
            records[release_id] = json.dumps(
                record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
    listings: list[tuple[str, str, str | None]] = []
    for vn_id in sorted(by_listing):
        # Keep every release, including older linked editions.
        rows = sorted(by_listing[vn_id], key=lambda row: int(row[1][1:]))
        listings.extend(rows)
    if not records:
        return None
    return ReleaseEvidence(records, listings, observed_at)


def _write_release_db(path: str, evidence: ReleaseEvidence) -> tuple[int, int, int]:
    conn = sqlite3.connect(path)
    try:
        _ = conn.execute("PRAGMA journal_mode=OFF")
        _ = conn.executescript(RELEASE_PACKAGE_SCHEMA)
        with conn:
            _ = conn.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [
                    (META_PACKAGE_KIND, PACKAGE_KIND_RELEASES),
                    (META_PACKAGE_FORMAT, str(PACKAGE_FORMAT_VERSION)),
                    (META_RELEASES_OBSERVED_AT, evidence.observed_at),
                ],
            )
            _ = conn.executemany(
                "INSERT INTO release_evidence (provider, release_id, data) "
                + "VALUES ('vndb', ?, ?)",
                sorted(evidence.records.items()),
            )
            _ = conn.executemany(
                "INSERT INTO release_listings (provider, listing_id, release_id, "
                + "rtype) VALUES ('vndb', ?, ?, ?)",
                evidence.listings,
            )
        _ = conn.execute("VACUUM")
    finally:
        conn.close()
    listings = len({vn_id for vn_id, _release, _rtype in evidence.listings})
    return listings, len(evidence.records), len(evidence.listings)


def build_release_package(
    evidence: ReleaseEvidence | None, out_dir: str
) -> Package | None:
    """Write the release evidence package, or None with nothing to publish."""
    if evidence is None:
        return None
    return _publish_package(
        PACKAGE_KIND_RELEASES,
        out_dir,
        lambda raw_path: _write_release_db(raw_path, evidence),
    )


def build_packages(
    catalog: CatalogStore, state: StateStore, out_dir: str
) -> list[Package]:
    """Every optional package for this core. A failure leaves it out: the core
    publishes without optional data."""
    packages: list[Package] = []
    try:
        gallery = build_gallery_package(
            [
                *gallery_listings(catalog, state),
                *store_gallery_listings(catalog, state),
            ],
            out_dir,
        )
        if gallery is not None:
            packages.append(gallery)
    except Exception:  # noqa: BLE001 - optional data must not block the core
        log.exception("building the gallery package failed; publishing without it")
    try:
        releases = build_release_package(vndb_release_evidence(catalog, state), out_dir)
        if releases is not None:
            packages.append(releases)
    except Exception:  # noqa: BLE001 - optional data must not block the core
        log.exception("building the release package failed; publishing without it")
    return packages
