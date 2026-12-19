# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the published snapshot: a compacted, xz-compressed copy of catalog.sqlite."""

import hashlib
import lzma
import os
import sqlite3
from dataclasses import dataclass

from core.catalog_format import (
    META_BUILT_AT,
    META_SCHEMA_VERSION,
    SCHEMA_VERSION,
    PREVIEW_VARIANTS,
    preview_url_allowed,
)

from .config import XZ_PRESET
from .store import CatalogStore

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    path: str
    name: str
    size: int
    sha256: str
    uncompressed_size: int
    built_at: str
    # SHA-256 of the decompressed core, and its path when the caller asked
    # to keep it (the base of the next core patch).
    db_sha256: str = ""
    raw_path: str = ""


def snapshot_name(built_at: str) -> str:
    """`2026-10-27T05:12:09Z` → `catalog-20261027T051209Z.sqlite.xz`."""
    return f"catalog-{built_at.replace('-', '').replace(':', '')}.sqlite.xz"


def _filter_previews(conn: sqlite3.Connection) -> None:
    """Recheck the publication policy even if the collector has not run
    since a qualification or host approval was withdrawn."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='listing_previews'"
    ).fetchone():
        return
    from .sources.animesharing import PREVIEW_QUALIFICATION, SITE, preview_hosts

    hosts = preview_hosts(PREVIEW_QUALIFICATION)
    _ = conn.execute("PRAGMA secure_delete=ON")
    if not hosts:
        _ = conn.execute("DELETE FROM listing_previews")
        return

    def permitted(site: str, variant: str, url: str) -> bool:
        return (
            site == SITE
            and variant in PREVIEW_VARIANTS
            and preview_url_allowed(site, url, hosts)
        )

    conn.create_function("permitted_preview", 3, permitted)
    _ = conn.execute(
        "DELETE FROM listing_previews WHERE NOT permitted_preview(src, variant, url)"
    )


def build_snapshot(
    catalog: CatalogStore, out_dir: str, built_at: str, *, keep_raw: bool = False
) -> Snapshot:
    """Build the compressed snapshot. With `keep_raw` the decompressed core
    stays at `Snapshot.raw_path`; the caller removes or keeps it."""
    os.makedirs(out_dir, exist_ok=True)
    raw_path = os.path.join(out_dir, "snapshot.tmp.sqlite")
    name = snapshot_name(built_at)
    xz_path = os.path.join(out_dir, name)
    for path in (raw_path, xz_path):
        if os.path.exists(path):
            os.remove(path)
    # VACUUM INTO gives a consistent, compacted copy while the store stays open.
    _ = catalog.conn.execute("VACUUM INTO ?", (raw_path,))
    conn = sqlite3.connect(raw_path)
    try:
        _ = conn.execute("PRAGMA journal_mode=DELETE")
        with conn:
            _filter_previews(conn)
            _ = conn.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                + "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(META_SCHEMA_VERSION, str(SCHEMA_VERSION)), (META_BUILT_AT, built_at)],
            )
    finally:
        conn.close()

    digest = hashlib.sha256()
    db_digest = hashlib.sha256()
    compressor = lzma.LZMACompressor(preset=XZ_PRESET)
    size = 0
    with open(raw_path, "rb") as source, open(xz_path, "wb") as target:
        while chunk := source.read(_CHUNK):
            db_digest.update(chunk)
            data = compressor.compress(chunk)
            digest.update(data)
            size += len(data)
            _ = target.write(data)
        data = compressor.flush()
        digest.update(data)
        size += len(data)
        _ = target.write(data)
    uncompressed_size = os.path.getsize(raw_path)
    kept = ""
    if keep_raw:
        kept = os.path.join(out_dir, name.removesuffix(".xz"))
        os.replace(raw_path, kept)
    else:
        os.remove(raw_path)
    return Snapshot(
        xz_path,
        name,
        size,
        digest.hexdigest(),
        uncompressed_size,
        built_at,
        db_digest.hexdigest(),
        kept,
    )
