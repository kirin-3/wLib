# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure core-only, monolithic and core + package delivery on one input.

    python -m catalog_server.tools.bench_delivery CORE_DB WORK_DIR [--per-game 5.2]
        [--scale-listings 39635 --scale-per-game 6]

CORE_DB is a decompressed snapshot (the app's catalog.db) or a builder
catalog.sqlite; it is copied, never changed. Staged galleries exist only on the
builder, so the gallery is synthetic: every live itch.io game with an update
time gets `--per-game` screenshot links on average, shaped like itch.io image
URLs (random tokens, so they compress like real ones). `--scale-listings`
adds a second, larger scenario for growth. Prints one JSON report.
"""

import argparse
import json
import lzma
import os
import random
import shutil
import sqlite3
import string
import time
from collections.abc import Sequence
from typing import cast

from core.catalog_discover import build_index
from core.catalog_format import GALLERY_PACKAGE_SCHEMA

from ..config import SNAPSHOTS_TO_KEEP, XZ_PRESET
from ..packages import GalleryListing, build_gallery_package

_CHUNK = 1024 * 1024
_TOKEN = string.ascii_letters + string.digits


def _xz(source: str, target: str) -> tuple[int, float]:
    began = time.monotonic()
    compressor = lzma.LZMACompressor(preset=XZ_PRESET)
    with open(source, "rb") as reader, open(target, "wb") as writer:
        while chunk := reader.read(_CHUNK):
            _ = writer.write(compressor.compress(chunk))
        _ = writer.write(compressor.flush())
    return os.path.getsize(target), time.monotonic() - began


def _url(rng: random.Random) -> str:
    token = "".join(rng.choice(_TOKEN) for _ in range(40))
    name = "".join(rng.choice(_TOKEN) for _ in range(6))
    return f"https://img.itch.zone/{token}=/original/{name}.png"


def _listings(
    ids: Sequence[tuple[str, str]], per_game: float, seed: int
) -> list[GalleryListing]:
    rng = random.Random(seed)
    base = int(per_game)
    extra = per_game - base
    listings: list[GalleryListing] = []
    for game_id, revision in ids:
        count = base + (1 if rng.random() < extra else 0)
        if count:
            listings.append(
                GalleryListing(
                    "itch",
                    game_id,
                    revision,
                    tuple(_url(rng) for _ in range(count)),
                )
            )
    return listings


def _itch_ids(core: str) -> list[tuple[str, str]]:
    conn = sqlite3.connect(f"file:{core}?mode=ro", uri=True)
    try:
        return cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT id, updated_at FROM itch_games WHERE removed_at IS NULL "
                + "AND updated_at IS NOT NULL ORDER BY id"
            ).fetchall(),
        )
    finally:
        conn.close()


def _monolithic(core: str, package_db: str, target: str) -> None:
    """The core with the gallery tables inside it: what every client would
    download if the gallery were part of the snapshot."""
    _ = shutil.copyfile(core, target)
    conn = sqlite3.connect(target)
    try:
        _ = conn.execute("ATTACH DATABASE ? AS pkg", (package_db,))
        schema = GALLERY_PACKAGE_SCHEMA.replace(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);", ""
        )
        _ = conn.executescript(schema)
        with conn:
            _ = conn.execute(
                "INSERT INTO gallery_assets SELECT * FROM pkg.gallery_assets"
            )
            _ = conn.execute(
                "INSERT INTO gallery_listings SELECT * FROM pkg.gallery_listings"
            )
        _ = conn.execute("DETACH DATABASE pkg")
        _ = conn.execute("VACUUM")
    finally:
        conn.close()


def _index_seconds(db: str, work: str, name: str) -> float:
    target = os.path.join(work, f"{name}-index.sqlite")
    began = time.monotonic()
    _ = build_index(db, target, catalog_sha256=name)
    seconds = time.monotonic() - began
    os.remove(target)
    return seconds


def _scenario(
    core: str,
    core_xz: int,
    core_raw: int,
    listings: Sequence[GalleryListing],
    work: str,
    name: str,
) -> dict[str, object]:
    folder = os.path.join(work, name)
    os.makedirs(folder, exist_ok=True)
    began = time.monotonic()
    package = build_gallery_package(listings, folder)
    package_seconds = time.monotonic() - began
    if package is None:
        return {"listings": 0}
    package_db = os.path.join(folder, "package.db")
    with lzma.open(package.path) as reader, open(package_db, "wb") as writer:
        shutil.copyfileobj(reader, writer)
    mono_db = os.path.join(folder, "monolithic.db")
    _monolithic(core, package_db, mono_db)
    mono_raw = os.path.getsize(mono_db)
    mono_xz, mono_seconds = _xz(mono_db, mono_db + ".xz")
    mono_index = _index_seconds(mono_db, folder, "monolithic")
    for path in (mono_db, mono_db + ".xz", package_db):
        os.remove(path)
    keep = SNAPSHOTS_TO_KEEP
    return {
        "listings": package.rows,
        "references": package.references,
        "distinct_assets": package.assets,
        "package": {
            "compressed_bytes": package.size,
            "installed_bytes": package.uncompressed_size,
            "build_seconds": round(package_seconds, 2),
            # Client install: compressed download + decompressed copy, then
            # the old package (if any) until the swap.
            "peak_client_disk_bytes": package.size + 2 * package.uncompressed_size,
        },
        "monolithic": {
            "compressed_bytes": mono_xz,
            "installed_bytes": mono_raw,
            "compress_seconds": round(mono_seconds, 2),
            "index_build_seconds": round(mono_index, 2),
            "peak_client_disk_bytes": mono_raw + mono_xz + mono_raw,
            "added_compressed_bytes": mono_xz - core_xz,
            "added_installed_bytes": mono_raw - core_raw,
        },
        "retained_bucket_bytes": {
            # Eight generations of each layout.
            "monolithic": keep * mono_xz,
            # Packages are named by content: unchanged ones are stored once.
            "core_plus_package_unchanged": keep * core_xz + package.size,
            "core_plus_package_changed_every_run": keep * (core_xz + package.size),
        },
        "transfer_per_update": {
            "monolithic_every_client": mono_xz,
            "core_client_option_off": core_xz,
            "core_client_option_on_package_changed": core_xz + package.size,
            "core_client_option_on_package_unchanged": core_xz,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("core")
    _ = parser.add_argument("work")
    _ = parser.add_argument("--per-game", type=float, default=5.2)
    _ = parser.add_argument("--scale-listings", type=int, default=0)
    _ = parser.add_argument("--scale-per-game", type=float, default=6.0)
    _ = parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    work = cast(str, args.work)
    os.makedirs(work, exist_ok=True)
    core = os.path.join(work, "core.db")
    _ = shutil.copyfile(cast(str, args.core), core)
    core_raw = os.path.getsize(core)
    core_xz, core_seconds = _xz(core, core + ".xz")
    core_index = _index_seconds(core, work, "core")
    ids = _itch_ids(core)
    report: dict[str, object] = {
        "core": {
            "compressed_bytes": core_xz,
            "installed_bytes": core_raw,
            "compress_seconds": round(core_seconds, 2),
            "index_build_seconds": round(core_index, 2),
            "peak_client_disk_bytes": core_raw + core_xz + core_raw,
            "retained_bucket_bytes": SNAPSHOTS_TO_KEEP * core_xz,
            "itch_listings_with_revision": len(ids),
        },
        "itch_gallery": _scenario(
            core,
            core_xz,
            core_raw,
            _listings(ids, cast(float, args.per_game), cast(int, args.seed)),
            work,
            "itch",
        ),
    }
    scale = cast(int, args.scale_listings)
    if scale > 0:
        synthetic = [(f"bench/game-{n}", "2026-12-01T00:00:00Z") for n in range(scale)]
        report["scaled_gallery"] = _scenario(
            core,
            core_xz,
            core_raw,
            _listings(
                synthetic, cast(float, args.scale_per_game), cast(int, args.seed)
            ),
            work,
            "scaled",
        )
    os.remove(core)
    os.remove(core + ".xz")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
