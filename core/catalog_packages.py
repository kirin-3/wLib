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
from typing import NotRequired, TypedDict, cast

from core.catalog import CATALOG_FILE, active_package_path
from core.catalog_format import (
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLES,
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
    # Store providers only: the asset role (`screenshot`, `screenshot_mature`,
    # `header`, `library_hero`, ...). itch.io references are all screenshots.
    role: NotRequired[str]


# The core row and column each provider's references are bound to, and how a
# listing ID is written there. A reference counts only while the core row has
# the revision it was read at.
_REVISIONS: dict[str, tuple[str, str, str]] = {
    "itch": ("itch_games", "id", "updated_at"),
    "dlsite": ("dlsite_works", "product_id", "details_checked_at"),
    "steam": ("steam_apps", "app_id", "asset_revision"),
}


def _listing_key(provider: str, value: object) -> str:
    text = str(value).strip()
    if provider == "itch":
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
            wanted = sorted(current)
            for offset in range(0, len(wanted), _CHUNK):
                chunk = wanted[offset : offset + _CHUNK]
                marks = ",".join("?" for _ in chunk)
                rows = cast(
                    list[tuple[str, str, str, str]],
                    conn.execute(
                        "SELECT l.listing_id, l.revision, a.url, a.role "
                        + "FROM gallery_listings l "
                        + "JOIN gallery_assets a ON a.asset_id = l.asset_id "
                        + "WHERE l.provider = ? AND a.provider = l.provider "
                        + f"AND a.role IN ({role_marks}) "
                        + f"AND l.listing_id IN ({marks}) "
                        + "ORDER BY l.listing_id, l.position",
                        [provider, *wanted_roles, *chunk],
                    ).fetchall(),
                )
                for listing_id, revision, url, role in rows:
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
                        refs.append(reference)
    except (sqlite3.Error, OSError, ValueError):
        return {}
    # The package may have been withdrawn or replaced while SQLite held
    # the previous file open. Do not return that generation to the view.
    return (
        found if active_package_path(data_dir, PACKAGE_KIND_GALLERY) == package else {}
    )
