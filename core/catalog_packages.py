# SPDX-License-Identifier: GPL-3.0-or-later
"""Read optional catalog packages, lazily and only for the installed core.

Nothing here indexes a package or makes a request. A package is read only
when its sidecar binds it to the installed core snapshot, and a reference is
returned only for the exact provider and listing ID, and only while the core
still describes that listing at the revision the reference was read at.
"""

import json
import os
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from core.catalog import CATALOG_FILE, active_package_path
from core.catalog_format import (
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLES,
    MAX_GALLERY_IMAGES,
    META_RELEASES_OBSERVED_AT,
    PACKAGE_KIND_GALLERY,
    PACKAGE_KIND_RELEASES,
    gallery_url_allowed,
    vndb_image_content,
)

_CHUNK = 500


class GalleryReference(TypedDict):
    url: str
    # Attribution: the listing page the reference was read from.
    provider: str
    listing_id: str
    # Store providers only: the asset role (`screenshot`, `screenshot_mature`,
    # `header`, `library_hero`, ...). itch.io references are all screenshots.
    role: NotRequired[str]
    # VNDB only, each when known: dimensions, VNDB's content votes, the
    # content class they give (`vndb_image_content`) and the release shown.
    width: NotRequired[int]
    height: NotRequired[int]
    sexual: NotRequired[float]
    violence: NotRequired[float]
    votecount: NotRequired[int]
    content: NotRequired[str]
    release_id: NotRequired[str]


# The core row and column each provider's references are bound to, and how a
# listing ID is written there. A reference counts only while the core row has
# the revision it was read at.
_REVISIONS: dict[str, tuple[str, str, str]] = {
    # itch.io: the digest of the screenshots (not the feed date, which a game
    # read only from a forum post lacks).
    "itch": ("itch_games", "id", "asset_revision"),
    "dlsite": ("dlsite_works", "product_id", "details_checked_at"),
    "steam": ("steam_apps", "app_id", "asset_revision"),
    "vndb": ("vndb_vns", "vn_id", "asset_revision"),
}


def _listing_key(provider: str, value: object) -> str:
    text = str(value).strip()
    if provider in ("itch", "vndb"):
        return text.lower()
    if provider == "dlsite":
        return text.upper()
    return text


def _connect(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(os.path.abspath(path)).as_uri()}?mode=ro", uri=True)


def _core_revisions(
    core_path: str, provider: str, ids: Sequence[str]
) -> dict[str, str]:
    """The live core rows' revisions for these listing IDs; {} when the core
    lacks the columns (an older snapshot)."""
    table, key, column = _REVISIONS[provider]
    found: dict[str, str] = {}
    with closing(_connect(core_path)) as conn:
        columns = {
            str(row[1])
            for row in cast(
                list[tuple[object, ...]],
                conn.execute(f"PRAGMA table_info({table})").fetchall(),
            )
        }
        if not {key, column, "removed_at"} <= columns:
            return {}
        for offset in range(0, len(ids), _CHUNK):
            chunk = list(ids[offset : offset + _CHUNK])
            marks = ",".join("?" for _ in chunk)
            for listing_id, revision in cast(
                list[tuple[object, object]],
                conn.execute(
                    f"SELECT {key}, {column} FROM {table} "
                    + f"WHERE removed_at IS NULL AND {key} IN ({marks})",
                    chunk,
                ).fetchall(),
            ):
                if revision is not None and str(revision):
                    found[str(listing_id)] = str(revision)
    return found


_FactRow = tuple[object, object, object, object, object, object]


def _add_facts(reference: GalleryReference, row: _FactRow | None) -> None:
    """Known facts only: a missing score leaves the image "unclassified"."""
    width, height, sexual, violence, votecount, release_id = row or (None,) * 6
    if isinstance(width, int) and isinstance(height, int) and width > 0 < height:
        reference["width"], reference["height"] = width, height
    if isinstance(sexual, (int, float)):
        reference["sexual"] = float(sexual)
    if isinstance(violence, (int, float)):
        reference["violence"] = float(violence)
    if isinstance(votecount, int):
        reference["votecount"] = votecount
    if isinstance(release_id, str) and release_id:
        reference["release_id"] = release_id
    reference["content"] = vndb_image_content(sexual, violence, votecount)


def release_evidence_available(data_dir: str) -> bool:
    """True when a release package for the installed core can be read."""
    return bool(active_package_path(data_dir, PACKAGE_KIND_RELEASES))


def release_evidence(
    data_dir: str, provider: str, listing_ids: Sequence[str]
) -> tuple[dict[str, list[dict[str, object]]], str]:
    """Release records by listing ID, each with the listing's own release
    type (`rtype`), oldest release first, and when the generation was read.
    ({}, "") when no release package matches the installed core."""
    if provider != "vndb":
        return {}, ""
    ids = sorted(
        {_listing_key(provider, value) for value in listing_ids if str(value).strip()}
    )
    package = active_package_path(data_dir, PACKAGE_KIND_RELEASES)
    if not ids or not package:
        return {}, ""
    found: dict[str, list[dict[str, object]]] = {}
    observed_at = ""
    try:
        with closing(_connect(package)) as conn:
            row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT value FROM meta WHERE key = ?",
                    (META_RELEASES_OBSERVED_AT,),
                ).fetchone(),
            )
            if row is not None and isinstance(row[0], str):
                observed_at = row[0]
            for offset in range(0, len(ids), _CHUNK):
                chunk = ids[offset : offset + _CHUNK]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[str, str, object, str]],
                    conn.execute(
                        "SELECT l.listing_id, l.release_id, l.rtype, e.data "
                        + "FROM release_listings l JOIN release_evidence e "
                        + "ON e.provider = l.provider AND e.release_id = l.release_id "
                        + f"WHERE l.provider = ? AND l.listing_id IN ({marks})",
                        [provider, *chunk],
                    ).fetchall(),
                )
                for listing_id, release_id, rtype, data in rows:
                    record = cast(object, json.loads(data))
                    if not isinstance(record, dict):
                        continue
                    item = cast(dict[str, object], record)
                    if item.get("release_id") != release_id:
                        continue
                    item["rtype"] = rtype if isinstance(rtype, str) else None
                    found.setdefault(str(listing_id), []).append(item)
    except (sqlite3.Error, OSError, ValueError):
        return {}, ""
    if active_package_path(data_dir, PACKAGE_KIND_RELEASES) != package:
        return {}, ""
    for records in found.values():
        records.sort(
            key=lambda item: (
                str(item.get("released") or "9999"),
                str(item.get("release_id")),
            )
        )
    return found, observed_at


def gallery_available(data_dir: str) -> bool:
    """True when a gallery package for the installed core can be read."""
    return bool(active_package_path(data_dir, PACKAGE_KIND_GALLERY))


def gallery_references(
    data_dir: str,
    provider: str,
    listing_ids: Sequence[str],
    roles: Sequence[str] = (GALLERY_ROLE_SCREENSHOT,),
) -> dict[str, list[GalleryReference]]:
    """Ordered references of the given roles by listing ID; listings without
    any are left out. Returns {} when no package matches the installed core.
    Store references carry their role; itch.io ones keep their older shape."""
    if provider not in _REVISIONS:
        return {}
    wanted_roles = [role for role in roles if role in GALLERY_ROLES]
    ids = sorted(
        {_listing_key(provider, value) for value in listing_ids if str(value).strip()}
    )
    package = active_package_path(data_dir, PACKAGE_KIND_GALLERY)
    if not ids or not package or not wanted_roles:
        return {}
    try:
        current = _core_revisions(os.path.join(data_dir, CATALOG_FILE), provider, ids)
        if not current:
            return {}
        found: dict[str, list[GalleryReference]] = {}
        role_marks = ",".join("?" for _ in wanted_roles)
        with closing(_connect(package)) as conn:
            # Join only requested references. A shared image may illustrate
            # different releases for different works.
            facts = provider == "vndb" and any(
                row[1] == "listing_id"
                for row in cast(
                    list[tuple[object, ...]],
                    conn.execute("PRAGMA table_info(gallery_asset_facts)").fetchall(),
                )
            )
            columns = (
                "f.width, f.height, f.sexual, f.violence, f.votecount, f.release_id"  # i18n-ignore: SQL
                if facts
                else "NULL,NULL,NULL,NULL,NULL,NULL"
            )
            join = (
                "LEFT JOIN gallery_asset_facts f ON f.asset_id = a.asset_id AND f.listing_id = l.listing_id "
                if facts
                else ""
            )
            wanted = sorted(current)
            for offset in range(0, len(wanted), _CHUNK):
                chunk = wanted[offset : offset + _CHUNK]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[str, str, str, str, *_FactRow]],
                    conn.execute(
                        f"SELECT l.listing_id, l.revision, a.url, a.role, {columns} "
                        + "FROM gallery_listings l "
                        + "JOIN gallery_assets a ON a.asset_id = l.asset_id "
                        + join
                        + "WHERE l.provider = ? AND a.provider = l.provider "
                        + f"AND a.role IN ({role_marks}) "
                        + f"AND l.listing_id IN ({marks}) "
                        + "ORDER BY l.listing_id, l.position",
                        [provider, *wanted_roles, *chunk],
                    ).fetchall(),
                )
                for row in rows:
                    listing_id, revision, url, role = row[:4]
                    # A newer core describes another revision: the
                    # references no longer belong to this listing.
                    if current.get(listing_id) != revision:
                        continue
                    if not gallery_url_allowed(provider, str(url)):
                        continue
                    refs = found.setdefault(listing_id, [])
                    if len(refs) < MAX_GALLERY_IMAGES:
                        reference: GalleryReference = {
                            "url": str(url),
                            "provider": provider,
                            "listing_id": listing_id,
                        }
                        if provider != "itch":
                            reference["role"] = str(role)
                        if provider == "vndb":
                            _add_facts(reference, row[4:])
                        refs.append(reference)
    except (sqlite3.Error, OSError, ValueError):
        return {}
    # The package may have been withdrawn or replaced while SQLite held
    # the previous file open. Do not return that generation to the view.
    return (
        found if active_package_path(data_dir, PACKAGE_KIND_GALLERY) == package else {}
    )
