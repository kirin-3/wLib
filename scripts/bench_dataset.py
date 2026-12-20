# SPDX-License-Identifier: GPL-3.0-or-later
"""The deterministic source-rich benchmark dataset.

One seed and size give the same catalog snapshot, optional gallery package
and library on every machine (verify-multisource-metadata-integration):

- the catalog: F95 and LC threads, DLsite works (some with a second
  edition), VNDB novels, Steam apps and itch.io games, with the links and
  groups this tree's builder makes, published with a gallery package to a
  local bucket folder;
- the library: games that use those listings, with LC threads, own links,
  per-game preferences and locks on a share of them, and version rows.

Only `make_bucket()` needs this tree's builder (`catalog_server`). The
library seeding and the catalog install run with any wLib tree's `core`
(the pre-milestone reference included): a column or helper that tree lacks
is skipped, and the skip is reported. No function reads the user's data or
sends a request; the install reads the bucket folder through an opener.
"""

from __future__ import annotations

import json
import random
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_URL = "https://bench.invalid/v1/manifest.json"
BUILT_AT = "2026-12-18T00:00:00Z"
NOW = "2026-12-18T00:00:00Z"
WORDS = (
    "Summer",
    "Night",
    "Academy",
    "Secret",
    "Island",
    "Dream",
    "Shadow",
    "Crimson",
    "Village",
    "Office",
    "Legacy",
    "Hearts",
    "Witch",
    "Kingdom",
    "Station",
    "Garden",
    "Mansion",
    "Signal",
)
TAGS = (
    "romance",
    "sandbox",
    "corruption",
    "harem",
    "humor",
    "animated",
    "fantasy",
    "sci-fi",
    "dating sim",
    "rpg",
    "management",
    "multiple endings",
)
# Share of library games with each kind of listing or preference.
LC_SHARE = 0.3
DLSITE_SHARE = 0.4
EDITION_SHARE = 0.25  # of the DLsite games: a second edition
VNDB_SHARE = 0.25
STEAM_SHARE = 0.15
ITCH_SHARE = 0.15
PREFERENCE_SHARE = 0.2
# Catalog rows beyond the library, per library game (Discover size).
CATALOG_EXTRA = 4


@dataclass(frozen=True)
class RichGame:
    """One library game of the dataset and the catalog listings it uses."""

    index: int
    title: str
    developer: str
    f95_id: int
    lc_id: int | None
    dlsite: tuple[str, ...]
    vndb: str | None
    steam: int | None
    itch: str | None
    f95_version: str
    lc_version: str
    preferences: dict[str, str] = field(default_factory=dict)


def rich_games(count: int, seed: int) -> list[RichGame]:
    """The same count and seed always give the same games."""
    rng = random.Random(seed * 7919 + 1)
    games: list[RichGame] = []
    for index in range(count):
        title = " ".join(rng.sample(WORDS, rng.randint(2, 3))) + f" {index:05d}"
        dlsite: tuple[str, ...] = ()
        if rng.random() < DLSITE_SHARE:
            first = f"RJ{2_000_000 + index:08d}"
            dlsite = (first,)
            if rng.random() < EDITION_SHARE:
                dlsite = (first, f"RJ{3_000_000 + index:08d}")
        major = rng.randint(0, 9)
        f95_version = f"0.{major}.{rng.randint(0, 9)}"
        preferences: dict[str, str] = {}
        if rng.random() < PREFERENCE_SHARE:
            preferences = {
                "tracking_policy": json.dumps(
                    {"version": {"mode": "preferred", "sources": ["lc", "f95"]}},
                    separators=(",", ":"),
                ),
                "download_policy": json.dumps(
                    {"order": ["dlsite", "f95"]}, separators=(",", ":")
                ),
                "metadata_field_choices": json.dumps(
                    {"developer": "f95"}, separators=(",", ":")
                ),
                "locked_fields": json.dumps(["title"]),
                "gallery_choice": json.dumps(
                    {"mode": "combine", "sources": ["f95", "itch"]},
                    separators=(",", ":"),
                ),
                "tag_policy": json.dumps(
                    {"mode": "selected", "sources": ["f95", "dlsite"]},
                    separators=(",", ":"),
                ),
            }
            if len(dlsite) == 2:
                preferences["source_listings"] = json.dumps(
                    {"dlsite": dlsite[1]}, separators=(",", ":")
                )
        games.append(
            RichGame(
                index=index,
                title=title,
                developer=f"Studio {rng.randint(1, 300):03d}",
                f95_id=300_000 + index,
                lc_id=400_000 + index if rng.random() < LC_SHARE else None,
                dlsite=dlsite,
                vndb=f"v{50_000 + index}" if rng.random() < VNDB_SHARE else None,
                steam=1_500_000 + index if rng.random() < STEAM_SHARE else None,
                itch=f"studio{index % 97}/game-{index}"
                if rng.random() < ITCH_SHARE
                else None,
                f95_version=f95_version,
                lc_version=f"0.{major}.{rng.randint(0, 9)}",
                preferences=preferences,
            )
        )
    return games


def _tags(rng: random.Random) -> list[str]:
    return sorted(rng.sample(TAGS, rng.randint(2, 6)))


def make_bucket(work: Path, games: Sequence[RichGame], seed: int) -> Path:
    """Build and publish the catalog with this tree's builder; return the bucket.

    The bucket holds the core snapshot and an itch.io gallery package for it,
    as the production bucket does.
    """
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from catalog_server.groups import rebuild_groups
    from catalog_server.links import rebuild_links
    from catalog_server.packages import GalleryListing, build_gallery_package
    from catalog_server.publish import publish
    from catalog_server.snapshot import build_snapshot
    from catalog_server.store import CatalogStore

    rng = random.Random(seed * 104729 + 3)
    work.mkdir(parents=True, exist_ok=True)
    store = CatalogStore(str(work / "catalog.sqlite"))
    extra = len(games) * CATALOG_EXTRA
    f95_rows: list[dict[str, object]] = []
    for game in games:
        f95_rows.append(
            {
                "thread_id": game.f95_id,
                "title": game.title,
                "creator": game.developer,
                "version": game.f95_version,
                "rating": round(rng.uniform(2.5, 5.0), 1),
                "tags": _tags(rng),
                "url": f"https://f95zone.to/threads/{game.f95_id}/",
                "ts": 1_700_000_000 + game.index,
            }
        )
    for index in range(extra):
        thread = 900_000 + index
        f95_rows.append(
            {
                "thread_id": thread,
                "title": " ".join(rng.sample(WORDS, 2)) + f" Extra {index:06d}",
                "creator": f"Studio {rng.randint(1, 300):03d}",
                "version": f"0.{rng.randint(0, 9)}",
                "rating": round(rng.uniform(1.0, 5.0), 1),
                "tags": _tags(rng),
                "url": f"https://f95zone.to/threads/{thread}/",
                "ts": 1_600_000_000 + index,
            }
        )
    store.upsert("f95_threads", "thread_id", f95_rows, NOW)
    lc_rows = [
        {
            "thread_id": game.lc_id,
            "title": game.title,
            "creator": game.developer,
            "version": game.lc_version,
            "tags": _tags(rng),
            "url": f"https://lewdcorner.com/threads/{game.lc_id}/",
            "ts": 1_700_000_000 + game.index,
        }
        for game in games
        if game.lc_id is not None
    ]
    store.upsert("lc_threads", "thread_id", lc_rows, NOW)
    works: list[dict[str, object]] = []
    vns: list[dict[str, object]] = []
    apps: list[dict[str, object]] = []
    itch: list[dict[str, object]] = []
    listings: list[GalleryListing] = []
    for game in games:
        external: dict[str, list[dict[str, str]]] = {}
        for code in game.dlsite:
            works.append(
                {
                    "product_id": code,
                    "site": "maniax",
                    "title": game.title,
                    "circle": game.developer,
                    "genres": _tags(rng),
                    "url": f"https://www.dlsite.com/maniax/work/=/product_id/{code}.html",
                }
            )
        if game.dlsite:
            # Only the first edition is named by the thread.
            external["dlsite"] = [{"id": game.dlsite[0], "url": "d"}]
        if game.vndb is not None:
            vns.append(
                {
                    "vn_id": game.vndb,
                    "title": game.title,
                    "developers": [game.developer],
                    "url": f"https://vndb.org/{game.vndb}",
                }
            )
            external["vndb"] = [{"id": game.vndb, "url": "v"}]
        if game.steam is not None:
            apps.append(
                {
                    "app_id": game.steam,
                    "title": game.title,
                    "developers": [game.developer],
                    "rating": round(rng.uniform(50, 99), 0),
                    "review_count": rng.randint(10, 5000),
                    "url": f"https://store.steampowered.com/app/{game.steam}/",
                }
            )
            external["steam"] = [{"id": str(game.steam), "url": "s"}]
        if game.itch is not None:
            revision = f"2026-12-{1 + game.index % 17:02d}T10:00:00Z"
            itch.append(
                {
                    "id": game.itch,
                    "title": game.title,
                    "developers": [game.developer],
                    "tag_slugs": ["romance"],
                    "platforms": ["windows", "linux"],
                    "updated_at": revision,
                    # The revision the gallery package binds to.
                    "asset_revision": revision,
                    "url": f"https://{game.itch.split('/')[0]}.itch.io/",
                }
            )
            external["itch"] = [{"id": game.itch, "url": "i"}]
            listings.append(
                GalleryListing(
                    "itch",
                    game.itch,
                    revision,
                    tuple(
                        f"https://img.itch.zone/bench/{game.index}-{shot}.png"
                        for shot in range(rng.randint(3, 8))
                    ),
                )
            )
        if external:
            _ = store.upsert_f95_details(
                game.f95_id, 1, NOW, {"status": "ok", "external_ids": external}
            )
    store.upsert("dlsite_works", "product_id", works, NOW)
    store.upsert("vndb_vns", "vn_id", vns, NOW)
    store.upsert("steam_apps", "app_id", apps, NOW)
    store.upsert("itch_games", "id", itch, NOW)
    rebuild_links(store)
    rebuild_groups(store)
    try:
        snapshot = build_snapshot(store, str(work / "out"), BUILT_AT)
    finally:
        store.close()
    package = build_gallery_package(listings, str(work / "packages"))
    bucket = work / "bucket"
    storage = _DirStorage(bucket)
    _ = publish(
        storage,
        snapshot,
        {"f95": {"count": len(f95_rows), "updated_at": NOW}},
        packages=[package] if package is not None else [],
    )
    return bucket


class _DirStorage:
    """A bucket in a local folder, for the builder's `publish()`."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root

    def put_file(
        self, key: str, path: str, content_type: str, cache_control: str
    ) -> None:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(Path(path).read_bytes())

    def put_bytes(
        self, key: str, data: bytes, content_type: str, cache_control: str
    ) -> None:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        _ = target.write_bytes(data)

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file()
            and path.relative_to(self.root).as_posix().startswith(prefix)
        )

    def delete(self, key: str) -> None:
        (self.root / key).unlink()

    def get_bytes(self, key: str) -> bytes | None:
        path = self.root / key
        return path.read_bytes() if path.is_file() else None


class _Body:
    def __init__(self, data: bytes) -> None:
        self._data: bytes = data
        self._at: int = 0

    def read(self, amt: int | None = None, /) -> bytes:
        end = len(self._data) if amt is None else self._at + amt
        chunk = self._data[self._at : end]
        self._at += len(chunk)
        return chunk

    def close(self) -> None:
        pass


@dataclass
class BucketOpener:
    """Serves the bucket folder for `CatalogClient`; counts the bytes."""

    root: Path
    transferred: int = 0
    requests: list[str] = field(default_factory=list)

    def __call__(self, url: str, headers: Mapping[str, str]) -> _Body:
        _ = headers
        key = url.split("://", 1)[1].split("/", 1)[1]
        data = (self.root / key).read_bytes()
        self.requests.append(key)
        self.transferred += len(data)
        return _Body(data)


def install_catalog(
    data_dir: Path, bucket: Path, *, optional: bool
) -> dict[str, object]:
    """Install the bucket's catalog with the imported tree's client.

    `optional` also installs the gallery package when the tree supports it;
    a tree without optional data reports `optional_supported: False`.
    """
    import inspect
    import os

    from core.catalog import CatalogClient

    os.environ["WLIB_CATALOG_MANIFEST_URL"] = MANIFEST_URL
    opener = BucketOpener(bucket)
    kwargs: dict[str, object] = {"app_version": "bench", "opener": opener}
    supported = "optional_enabled" in inspect.signature(CatalogClient).parameters
    if optional and supported:
        kwargs["optional_enabled"] = lambda: True
    client = CatalogClient(str(data_dir), **kwargs)  # pyright: ignore[reportArgumentType]
    result = client.check(force=True)
    if result.get("updated") is not True:
        raise RuntimeError(f"the catalog did not install: {result}")
    return {
        "optional_supported": supported,
        "optional_installed": bool(
            optional and supported and any("packages/" in r for r in opener.requests)
        ),
        "transferred_bytes": opener.transferred,
        "requests": len(opener.requests),
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {
        str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def seed_library(games: Sequence[RichGame]) -> dict[str, object]:
    """Add the games with the imported tree's `core`; report what it skipped."""
    from core import database

    database.init_db()
    with closing(database.get_connection()) as conn:
        columns = _columns(conn, "games")
    skipped: set[str] = set()
    parse = None
    try:
        from core.store_links import parse_store_link

        parse = parse_store_link
    except ImportError:
        skipped.add("links")
    record_version = None
    try:
        from core.sources import state as source_state

        record_version = getattr(source_state, "record_version", None)
    except ImportError:
        pass
    if record_version is None:
        skipped.add("version rows")
    for game in games:
        game_id = database.add_game(
            game.title,
            "",
            f"https://f95zone.to/threads/{game.f95_id}/",
            "0.1",
            developer=game.developer,
        )
        if game_id is None:
            raise RuntimeError(f"add_game refused {game.title}")
        fields: dict[str, object] = {}
        if game.lc_id is not None:
            fields.update(
                lc_url=f"https://lewdcorner.com/threads/{game.lc_id}/", lc_mode="on"
            )
        fields.update(game.preferences)
        missing = {name for name in fields if name not in columns}
        skipped |= missing
        wanted = {k: v for k, v in fields.items() if k in columns}
        if wanted:
            with closing(database.get_connection()) as conn:
                _ = conn.execute(
                    f"UPDATE games SET {', '.join(f'{k} = ?' for k in wanted)} "
                    + "WHERE id = ?",
                    [*wanted.values(), game_id],
                )
                conn.commit()
        urls = [
            *(
                f"https://www.dlsite.com/maniax/work/=/product_id/{code}.html"
                for code in game.dlsite
            ),
            *([f"https://vndb.org/{game.vndb}"] if game.vndb else []),
            *(
                [f"https://store.steampowered.com/app/{game.steam}/"]
                if game.steam
                else []
            ),
            *(
                [f"https://{game.itch.split('/')[0]}.itch.io/{game.itch.split('/')[1]}"]
                if game.itch
                else []
            ),
        ]
        if parse is not None and urls:
            parsed = [parse(url) for url in urls]
            links = [link for link in parsed if link is not None]
            skipped |= {"unparsed links"} if len(links) != len(urls) else set()
            if links:
                database.replace_game_links(game_id, "user", links)
        if record_version is not None:
            versions = [("f95", str(game.f95_id), game.f95_version)]
            if game.lc_id is not None:
                versions.append(("lc", str(game.lc_id), game.lc_version))
            with closing(database.get_connection()) as conn, conn:
                _ = conn.execute("BEGIN IMMEDIATE")
                for site, ext, version in versions:
                    _ = record_version(
                        game_id, site, ext, version, at=NOW, connection=conn
                    )
    return {"games": len(games), "skipped": sorted(skipped)}


def folder_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def summary(games: Sequence[RichGame]) -> dict[str, int]:
    """Counts that describe the dataset in reports."""
    return {
        "games": len(games),
        "lc_threads": sum(1 for g in games if g.lc_id is not None),
        "dlsite_games": sum(1 for g in games if g.dlsite),
        "dlsite_second_editions": sum(1 for g in games if len(g.dlsite) == 2),
        "vndb": sum(1 for g in games if g.vndb),
        "steam": sum(1 for g in games if g.steam),
        "itch": sum(1 for g in games if g.itch),
        "with_preferences": sum(1 for g in games if g.preferences),
        "catalog_extra_threads": len(games) * CATALOG_EXTRA,
    }


def load_games(path: Path) -> list[RichGame]:
    raw = cast(list[dict[str, object]], json.loads(path.read_text(encoding="utf-8")))
    return [
        RichGame(
            **{
                **item,
                "dlsite": tuple(cast(list[str], item["dlsite"])),
                "preferences": cast(dict[str, str], item["preferences"]),
            }
        )  # pyright: ignore[reportArgumentType]
        for item in raw
    ]


def save_games(path: Path, games: Sequence[RichGame]) -> None:
    from dataclasses import asdict

    _ = path.write_text(
        json.dumps([asdict(game) for game in games], indent=1), encoding="utf-8"
    )
