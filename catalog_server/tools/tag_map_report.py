# SPDX-License-Identifier: GPL-3.0-or-later
"""Report DLsite genre use and coverage of the repository tag map."""

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

from ..sources.dlsite import ADULT_AGE_CATEGORY, normalize_genre_id
from ..tag_map import MAP_PATH, TagMapEntry, read_tag_map


def _json_list(value: object) -> list[object]:
    if not isinstance(value, str):
        return []
    try:
        items = cast(object, json.loads(value))
    except ValueError:
        return []
    return cast(list[object], items) if isinstance(items, list) else []


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _read_genre_ids(conn: sqlite3.Connection) -> dict[str, str]:
    """Map English names to IDs, leaving ambiguous translations unresolved."""
    entries = cast(
        Iterable[tuple[str, str]],
        conn.execute(
            "SELECT genre_id, name_en FROM dlsite_genres WHERE name_en IS NOT NULL"
        ),
    )
    by_name: dict[str, str] = {}
    for raw_id, name in entries:
        label = name.strip().casefold()
        genre_id = normalize_genre_id(raw_id)
        if label and genre_id and by_name.setdefault(label, genre_id) != genre_id:
            by_name[label] = ""
    return by_name


def _read_genres(
    conn: sqlite3.Connection,
    legacy_ids: dict[str, str] | None,
) -> tuple[Counter[str], dict[str, str], int, int]:
    columns = {
        str(column[1])
        for column in cast(
            Iterable[tuple[object, ...]],
            conn.execute("PRAGMA table_info(dlsite_works)"),
        )
    }
    id_column = "genre_ids" if "genre_ids" in columns else "'[]'"
    english_column = "genres_en" if "genres_en" in columns else "'[]'"
    works = cast(
        Iterable[tuple[object, object, object]],
        conn.execute(
            f"SELECT {id_column}, {english_column}, genres FROM dlsite_works "
            + "WHERE removed_at IS NULL AND site IS NOT 'appx' AND age_category = ?",
            (ADULT_AGE_CATEGORY,),
        ),
    )
    counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    unresolved = 0
    works_without_ids = 0
    for raw_ids, raw_english, raw_names in works:
        genre_ids = [normalize_genre_id(value) for value in _json_list(raw_ids)]
        english = _json_list(raw_english)
        original = _json_list(raw_names)
        if any(genre_ids) and len(genre_ids) in (len(english), len(original)):
            labels = english if len(genre_ids) == len(english) else original
        else:
            works_without_ids += 1
            labels = english or original
            if legacy_ids is not None and english:
                genre_ids = [
                    legacy_ids.get(name.strip().casefold(), "")
                    if isinstance(name, str)
                    else ""
                    for name in english
                ]
            else:
                genre_ids = [""] * len(labels)
        work_genres: set[str] = set()
        unresolved_names: set[str] = set()
        for genre_id, raw_name in zip(genre_ids, labels, strict=True):
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            if genre_id:
                work_genres.add(genre_id)
                if name:
                    _ = names.setdefault(genre_id, name)
            elif name:
                unresolved_names.add(name)
        counts.update(work_genres)
        unresolved += len(unresolved_names)
    return counts, names, unresolved, works_without_ids


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("catalog", type=Path, help="built catalog (catalog.sqlite)")
    _ = parser.add_argument(
        "map", type=Path, nargs="?", default=MAP_PATH, help="tag map TSV"
    )
    _ = parser.add_argument(
        "--state",
        type=Path,
        help="read DLsite genre names from the builder's state.sqlite",
    )
    args = parser.parse_args(argv)
    catalog = cast(Path, args.catalog)
    map_path = cast(Path, args.map)
    state_path = cast(Path | None, args.state)
    try:
        entries, dropped = read_tag_map(map_path)
        legacy_ids = None
        if state_path is not None:
            with closing(_read_only(state_path)) as state:
                legacy_ids = _read_genre_ids(state)
        with closing(_read_only(catalog)) as conn:
            counts, names, unresolved, works_without_ids = _read_genres(
                conn, legacy_ids
            )
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    for problem in dropped:
        print(problem, file=sys.stderr)

    by_id: dict[str, list[TagMapEntry]] = defaultdict(list)
    for entry in entries:
        by_id[entry.genre_id].append(entry)

    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    _ = cast(int, writer.writerow(("genre_id", "name_en", "works", "action", "target")))
    for genre_id in sorted(counts, key=lambda gid: (gid in by_id, -counts[gid], gid)):
        mapped = by_id.get(genre_id, [])
        name = names.get(genre_id) or (mapped[0].note if mapped else "")
        action = mapped[0].action if mapped else ""
        targets = ", ".join(entry.target for entry in mapped if entry.target)
        _ = cast(
            int, writer.writerow((genre_id, name, counts[genre_id], action, targets))
        )
    covered = sum(counts[genre_id] for genre_id in by_id)
    total = counts.total() + unresolved
    percent = 100 * covered / total if total else 0
    print(f"# Coverage: {covered}/{total} genre uses ({percent:.1f}%)")
    if state_path is None and works_without_ids:
        print(
            f"# Works without stored genre IDs: {works_without_ids}. Use --state to look up English genre names."
        )
    elif unresolved:
        print(f"# Genre uses without a resolved ID: {unresolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
