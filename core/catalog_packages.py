# SPDX-License-Identifier: GPL-3.0-or-later
"""Read optional catalog packages, lazily and only for the installed core.

Nothing here indexes a package or makes a request. A package is read only
when its sidecar binds it to the installed core snapshot, and a reference is
returned only for the exact provider and listing ID, and only while the core
still describes that listing at the revision the reference was read at.
"""

import os
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import TypedDict, cast

from core.catalog import CATALOG_FILE, active_package_path
from core.catalog_format import (
    GALLERY_ROLE_SCREENSHOT,
    MAX_GALLERY_IMAGES,
    PACKAGE_KIND_GALLERY,
    gallery_url_allowed,
)

_CHUNK = 500


class GalleryReference(TypedDict):
    url: str
    # Attribution: the listing page the reference was read from.
    provider: str
    listing_id: str


def _connect(path: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(os.path.abspath(path)).as_uri()}?mode=ro", uri=True)


def _itch_revisions(core_path: str, ids: Sequence[str]) -> dict[str, str]:
    """The live core rows' `updated_at` for these itch.io IDs."""
    found: dict[str, str] = {}
    with closing(_connect(core_path)) as conn:
        columns = {
            str(row[1])
            for row in cast(
                list[tuple[object, ...]],
                conn.execute("PRAGMA table_info(itch_games)").fetchall(),
            )
        }
        if not {"id", "updated_at", "removed_at"} <= columns:
            return {}
        for offset in range(0, len(ids), _CHUNK):
            chunk = list(ids[offset : offset + _CHUNK])
            marks = ",".join("?" for _ in chunk)
            for game_id, updated_at in cast(
                list[tuple[object, object]],
                conn.execute(
                    "SELECT id, updated_at FROM itch_games "
                    + f"WHERE removed_at IS NULL AND id IN ({marks})",
                    chunk,
                ).fetchall(),
            ):
                if isinstance(updated_at, str) and updated_at:
                    found[str(game_id)] = updated_at
    return found


def gallery_available(data_dir: str) -> bool:
    """True when a gallery package for the installed core can be read."""
    return bool(active_package_path(data_dir, PACKAGE_KIND_GALLERY))


def gallery_references(
    data_dir: str, provider: str, listing_ids: Sequence[str]
) -> dict[str, list[GalleryReference]]:
    """Ordered screenshot references by listing ID; listings without any are
    left out. Returns {} when no package matches the installed core."""
    if provider != "itch":
        return {}
    ids = sorted(
        {str(value).strip().lower() for value in listing_ids if str(value).strip()}
    )
    package = active_package_path(data_dir, PACKAGE_KIND_GALLERY)
    if not ids or not package:
        return {}
    try:
        current = _itch_revisions(os.path.join(data_dir, CATALOG_FILE), ids)
        if not current:
            return {}
        found: dict[str, list[GalleryReference]] = {}
        with closing(_connect(package)) as conn:
            wanted = sorted(current)
            for offset in range(0, len(wanted), _CHUNK):
                chunk = wanted[offset : offset + _CHUNK]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[str, str, str]],
                    conn.execute(
                        "SELECT l.listing_id, l.revision, a.url "
                        + "FROM gallery_listings l "
                        + "JOIN gallery_assets a ON a.asset_id = l.asset_id "
                        + "WHERE l.provider = ? AND a.provider = l.provider "
                        + "AND a.role = ? "
                        + f"AND l.listing_id IN ({marks}) "
                        + "ORDER BY l.listing_id, l.position",
                        [provider, GALLERY_ROLE_SCREENSHOT, *chunk],
                    ).fetchall(),
                )
                for listing_id, revision, url in rows:
                    # A newer core describes another revision: the
                    # references no longer belong to this listing.
                    if current.get(listing_id) != revision:
                        continue
                    if not gallery_url_allowed(provider, str(url)):
                        continue
                    refs = found.setdefault(listing_id, [])
                    if len(refs) < MAX_GALLERY_IMAGES:
                        refs.append(
                            {
                                "url": str(url),
                                "provider": provider,
                                "listing_id": listing_id,
                            }
                        )
    except (sqlite3.Error, OSError, ValueError):
        return {}
    # The package may have been withdrawn or replaced while SQLite held
    # the previous file open. Do not return that generation to the view.
    return (
        found if active_package_path(data_dir, PACKAGE_KIND_GALLERY) == package else {}
    )
