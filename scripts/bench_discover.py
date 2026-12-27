# SPDX-License-Identifier: GPL-3.0-or-later
"""Time the Discover index build and first-page queries on a catalog.

Copies the catalog into a temporary folder (the original is never opened for
writing), builds the index there, and times each sort and a few searches and
filters. Exits 1 when a query takes longer than the target.

`--generate N` measures the deterministic source-rich catalog of
`scripts/bench_dataset.py` (N library games and their listings plus
`CATALOG_EXTRA` threads per game, `--seed`, default `DATASET_SEED`) instead
of a real one, so two machines or two trees measure the same input.
`--runs K` repeats the whole measurement K times and reports the median and
range of each time (verify-multisource-metadata-integration).

`--hidden` measures every query with a Hidden list of 1,000 games, 200
developers and the 20 most frequent tags, taken from the index.

"For you" is measured with a made-up library of 2,000 games of the index, with a
new order each time.

    python scripts/bench_discover.py [catalog.db] [--library wlib.db] [--hidden]
    python scripts/bench_discover.py --generate 1000 --runs 5 --json out.json
"""

from __future__ import annotations

import argparse
import json
import lzma
import random
import shutil
import statistics
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import catalog_discover, discover_hidden, discover_taste  # noqa: E402
from core.recommendations import LibraryGame  # noqa: E402

TARGET_MS = 500.0
DEFAULT_CATALOG = Path.home() / ".local/share/wLib/catalog.db"
DEFAULT_LIBRARY = Path.home() / ".local/share/wLib/wlib.db"

QUERIES: list[tuple[str, dict[str, object]]] = [
    *(
        (f"sort {sort}", {"sort": sort})
        for sort in catalog_discover.SORTS
        if sort != catalog_discover.FOR_YOU
    ),
    ("search 'the'", {"search": "the"}),
    ("search 'sister'", {"search": "sister"}),
    ("search two words", {"search": "my sister"}),
    ("search Japanese", {"search": "妹"}),
    ("search no match", {"search": "zzqxjv"}),
    ("tags include 2", {"include_tags": ["big tits", "sandbox"], "sort": "rating"}),
    ("tags exclude", {"exclude_tags": ["netorare"]}),
    ("include F95", {"include_sites": ["f95"], "sort": "title"}),
    ("exclude VNDB", {"exclude_sites": ["vndb"]}),
    (
        "completed Ren'Py 4.0+",
        {"statuses": ["completed"], "engines": ["Ren'Py"], "min_rating": 4.0},
    ),
    ("language", {"languages": ["English"]}),
    ("language, rare", {"languages": ["Hungarian"], "sort": "title"}),
    (
        "3 languages or unknown",
        {
            "languages": ["English", "German", "Turkish"],
            "unknown_language": True,
            "sort": "rating",
        },
    ),
    ("hide my games", {"hide_library": True}),
    ("new games", {}),
    ("new games, added", {"sort": catalog_discover.ADDED}),
    ("page 200", {"offset": 120 * 200}),
]


class Args(argparse.Namespace):
    catalog: str = str(DEFAULT_CATALOG)
    library: str = str(DEFAULT_LIBRARY)
    generate: int = 0
    seed: int = 1
    runs: int = 1
    hidden: bool = False
    json: str = ""


def generated_catalog(folder: Path, games: int, seed: int) -> Path:
    """The published core of the deterministic source-rich dataset."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bench_dataset import make_bucket, rich_games

    bucket = make_bucket(folder / "dataset", rich_games(games, seed), seed)
    snapshot = next((bucket / "v1" / "snapshots").glob("*.xz"))
    target = folder / "generated-catalog.db"
    _ = target.write_bytes(lzma.decompress(snapshot.read_bytes()))
    return target


def hidden_list(index: Path) -> discover_hidden.HiddenList:
    """1,000 games spread over the index, 200 developers and 20 frequent tags."""
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM games ORDER BY key").fetchall()
        developers = conn.execute(
            "SELECT name FROM developer_names ORDER BY count DESC, dev LIMIT 200"
        ).fetchall()
        tags = conn.execute(
            "SELECT name FROM tags ORDER BY count DESC, key LIMIT 20"
        ).fetchall()
    step = max(1, len(rows) // 1000)
    return discover_hidden.normalize(
        {
            "games": [
                {
                    "title": row["title"],
                    "ids": catalog_discover.own_listing_ids(dict(row)),
                }
                for row in rows[::step][:1000]
            ],
            "developers": [name for (name,) in developers],
            "tags": [name for (name,) in tags],
        }
    )


def made_up_library(index: Path, count: int = 2000) -> list[LibraryGame]:
    """Tagged F95 games of the index: a fifth are favorites, a quarter played."""
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT f95_id, title, tags, developer FROM games "
            + "WHERE tags != '' AND f95_id IS NOT NULL ORDER BY key"
        ).fetchall()
    rng = random.Random(3)
    played = datetime.now(UTC).isoformat()
    return [
        LibraryGame(
            id=number + 1,
            title=title,
            tags=tags.strip("|").replace("|", ", "),
            developer=developer,
            favorite=number % 5 == 0,
            playtime=rng.randrange(200_000) if number % 4 == 0 else 0,
            last_played=played,
            f95_url=f"https://f95zone.to/threads/{thread}/",
        )
        for number, (thread, title, tags, developer) in enumerate(
            rng.sample(rows, min(count, len(rows)))
        )
    ]


def seen_date(index: Path) -> str:
    """A seen date that leaves about the 10,000 latest games new."""
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute(
            "SELECT added_at FROM games ORDER BY added_at DESC LIMIT 1 OFFSET 10000"
        ).fetchone()
    return str(row[0]) if row and row[0] else "0001"


def measure(
    catalog: Path, library: str, folder: Path, with_hidden: bool = False
) -> tuple[dict[str, float], int]:
    """One pass: index build, every query and the filters, in ms; slow count."""
    index = folder / catalog_discover.INDEX_FILE
    if index.exists():
        index.unlink()
    result = catalog_discover.build_index(catalog, index, catalog_sha256="bench")
    print(
        f"build: {result.games} games from {result.entries} entries, "
        + f"{result.seconds:.2f} s, {result.size / 1024 / 1024:.1f} MiB"
    )
    times: dict[str, float] = {"build": result.seconds * 1000}
    identities: list[catalog_discover.LibraryIdentity] = []
    if Path(library).is_file():
        uri = Path(library).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            identities = catalog_discover.library_identities(conn)
    print(f"library identities: {len(identities)}")
    hidden: discover_hidden.HiddenList | None = None
    stored = ""
    if with_hidden:
        hidden = hidden_list(index)
        stored = discover_hidden.encode(hidden)
        print(
            f"hidden: {len(hidden['games'])} games, {len(hidden['developers'])} "
            + f"developers, {len(hidden['tags'])} tags match "
            + f"{catalog_discover.hidden_match_count(index, hidden)} games"
        )
    seen = seen_date(index)
    slow = 0
    for name, params in QUERIES:
        query = catalog_discover.parse_query(params)
        if name.startswith("new games"):
            query.added_after = seen
        started = time.perf_counter()
        # The app reads the stored list for each query.
        hidden = discover_hidden.stored(stored) if stored else None
        page = catalog_discover.search(index, query, identities, hidden=hidden)
        elapsed = (time.perf_counter() - started) * 1000
        times[name] = elapsed
        slow += elapsed > TARGET_MS
        flag = "  SLOW" if elapsed > TARGET_MS else ""
        print(f"{elapsed:8.1f} ms  {name:26} total {page['total']}{flag}")
    games = made_up_library(index)
    started = time.perf_counter()
    page = catalog_discover.search(
        index,
        catalog_discover.parse_query({"sort": catalog_discover.FOR_YOU}),
        catalog_discover.signal_identities(games),
        hidden=hidden,
        ranking=catalog_discover.rank_for_you(index, games, discover_taste.empty()),
    )
    elapsed = (time.perf_counter() - started) * 1000
    times["sort for_you"] = elapsed
    slow += elapsed > TARGET_MS
    flag = "  SLOW" if elapsed > TARGET_MS else ""
    print(f"{elapsed:8.1f} ms  {'sort for_you':26} total {page['total']}{flag}")
    started = time.perf_counter()
    _ = catalog_discover.filters(index)
    times["filters"] = (time.perf_counter() - started) * 1000
    print(f"{times['filters']:8.1f} ms  filters")
    return times, slow


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0] if __doc__ else None
    )
    _ = parser.add_argument("catalog", nargs="?", default=str(DEFAULT_CATALOG))
    _ = parser.add_argument("--library", default=str(DEFAULT_LIBRARY))
    _ = parser.add_argument(
        "--generate",
        type=int,
        default=0,
        metavar="N",
        help="measure the generated source-rich catalog of N library games",
    )
    _ = parser.add_argument("--seed", type=int, default=1)
    _ = parser.add_argument("--runs", type=int, default=1)
    _ = parser.add_argument(
        "--hidden", action="store_true", help="measure with a large Hidden list"
    )
    _ = parser.add_argument("--json", default="")
    args = parser.parse_args(argv, namespace=Args())
    if args.runs < 1:
        parser.error("--runs must be 1 or more")
    with tempfile.TemporaryDirectory(prefix="wlib-bench-discover-") as raw:
        folder = Path(raw)
        catalog = folder / "catalog.db"
        if args.generate:
            source = generated_catalog(folder, args.generate, args.seed)
            library = ""
        else:
            source = Path(args.catalog)
            library = args.library
        _ = shutil.copyfile(source, catalog)
        passes: list[dict[str, float]] = []
        slow = 0
        for run in range(args.runs):
            if args.runs > 1:
                print(f"--- run {run + 1}/{args.runs}")
            times, run_slow = measure(catalog, library, folder, args.hidden)
            passes.append(times)
            slow += run_slow
    summary = {
        name: {
            "median_ms": round(statistics.median(p[name] for p in passes), 1),
            "min_ms": round(min(p[name] for p in passes), 1),
            "max_ms": round(max(p[name] for p in passes), 1),
        }
        for name in passes[0]
    }
    if args.runs > 1:
        print(f"\nmedian and range over {args.runs} runs:")
        for name, value in summary.items():
            print(
                f"{value['median_ms']:8.1f} ms  {name:26} "
                + f"({value['min_ms']:.1f}-{value['max_ms']:.1f})"
            )
    if args.json:
        _ = Path(args.json).write_text(
            json.dumps(
                {
                    "catalog": "generated" if args.generate else "given",
                    "games": args.generate or None,
                    "seed": args.seed if args.generate else None,
                    "runs": args.runs,
                    "results": summary,
                },
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
    return 1 if slow else 0


if __name__ == "__main__":
    sys.exit(main())
