# SPDX-License-Identifier: GPL-3.0-or-later
"""Report DLsite genre, Steam, itch.io or VNDB tag use and coverage of the repository tag maps."""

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
from ..store import VndbTag
from ..tag_map import (
    SITES,
    TagMapEntry,
    expand_tree,
    normalize_numeric_tag_id,
    normalize_tag_slug,
    normalize_vndb_tag_id,
    read_tag_map,
    split_unpublishable,
)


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


def _read_vndb_tree(conn: sqlite3.Connection) -> dict[str, VndbTag]:
    """The tag tree from a read-only state; empty when it has none."""
    has_table = cast(
        tuple[int] | None,
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'vndb_tags'"
        ).fetchone(),
    )
    if has_table is None:
        return {}
    found = cast(
        Iterable[tuple[str, str, str, int, int, str]],
        conn.execute(
            "SELECT tag_id, name, category, meta, applicable, parents FROM vndb_tags"
        ),
    )
    return {
        tag_id: VndbTag(
            tag_id,
            name,
            category,
            bool(meta),
            bool(applicable),
            tuple(str(parent) for parent in _json_list(parents)),
        )
        for tag_id, name, category, meta, applicable, parents in found
    }


def _read_vndb_tags(conn: sqlite3.Connection) -> Counter[str]:
    """How many current visual novels use each tag ID (all are 18+)."""
    columns = {
        str(column[1])
        for column in cast(
            Iterable[tuple[object, ...]],
            conn.execute("PRAGMA table_info(vndb_vns)"),
        )
    }
    id_column = "tag_ids" if "tag_ids" in columns else "'[]'"
    counts: Counter[str] = Counter()
    for (raw_ids,) in cast(
        Iterable[tuple[object]],
        conn.execute(f"SELECT {id_column} FROM vndb_vns WHERE removed_at IS NULL"),
    ):
        counts.update(
            {normalize_vndb_tag_id(value) for value in _json_list(raw_ids)} - {""}
        )
    return counts


def _vndb_report(
    catalog: Path, state_path: Path | None, entries: list[TagMapEntry]
) -> tuple[list[tuple[object, ...]], list[str]]:
    """Rows and `#` lines of the VNDB report."""
    tree: dict[str, VndbTag] = {}
    if state_path is not None:
        with closing(_read_only(state_path)) as state:
            tree = _read_vndb_tree(state)
    with closing(_read_only(catalog)) as conn:
        counts = _read_vndb_tags(conn)
    notes: list[str] = []
    if tree:
        entries, dropped = split_unpublishable(entries, tree)
        notes.extend(f"# Not published: {text}" for text in dropped)
        reached = expand_tree(entries, tree)
    else:
        reached = expand_tree(entries, {})
        notes.append(
            "# No VNDB tag tree: names are empty and rows do not reach the tags "
            + "below them. Use --state with a state.sqlite that has the tree."
        )
    rows: list[tuple[object, ...]] = []
    for tag_id in sorted(
        counts, key=lambda tid: (tid in reached, -counts[tid], int(tid[1:]))
    ):
        found = reached.get(tag_id)
        mapped = found.entries if found is not None else ()
        tag = tree.get(tag_id)
        name = tag.name if tag is not None else (mapped[0].note if mapped else "")
        actions = ", ".join(dict.fromkeys(entry.action for entry in mapped))
        targets = ", ".join(entry.target for entry in mapped if entry.target)
        source = ", ".join(found.sources) if found is not None else ""
        rows.append((tag_id, name, counts[tag_id], actions, targets, source))
    covered = sum(counts[tag_id] for tag_id in counts if tag_id in reached)
    total = counts.total()
    percent = 100 * covered / total if total else 0
    notes.insert(0, f"# Coverage: {covered}/{total} tag uses ({percent:.1f}%)")
    return rows, notes


# Sites whose tags the report counts from one JSON column: table, column, normalizer.
_TAG_COLUMNS = {
    "steam": ("steam_apps", "tag_ids", normalize_numeric_tag_id),
    "itch": ("itch_games", "tag_slugs", normalize_tag_slug),
}


def _read_site_tags(conn: sqlite3.Connection, site: str) -> Counter[str]:
    """How many current entries use each tag; none before the source ran."""
    table, column, normalize = _TAG_COLUMNS[site]
    found = cast(
        tuple[int] | None,
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone(),
    )
    counts: Counter[str] = Counter()
    if found is None:
        return counts
    for (raw_ids,) in cast(
        Iterable[tuple[object]],
        conn.execute(f"SELECT {column} FROM {table} WHERE removed_at IS NULL"),
    ):
        counts.update({normalize(value) for value in _json_list(raw_ids)} - {""})
    return counts


def _site_report(
    site: str, catalog: Path, state_path: Path | None, entries: list[TagMapEntry]
) -> tuple[list[tuple[object, ...]], list[str]]:
    """Rows and `#` lines of the Steam or itch.io report: unmapped tags first,
    most used first."""
    names: dict[str, str] = {}
    notes: list[str] = []
    if site == "steam" and state_path is not None:
        with closing(_read_only(state_path)) as state:
            names = {
                str(tag_id): str(name)
                for tag_id, name in cast(
                    Iterable[tuple[object, object]],
                    state.execute("SELECT tag_id, name FROM steam_tag_names"),
                )
            }
    elif site == "steam":
        notes.append(
            "# No Steam tag names: use --state with the builder's state.sqlite."
        )
    with closing(_read_only(catalog)) as conn:
        counts = _read_site_tags(conn, site)
    by_id: dict[str, list[TagMapEntry]] = defaultdict(list)
    for entry in entries:
        by_id[entry.tag_id].append(entry)

    def order(tag_id: str) -> tuple[bool, int, str]:
        return (tag_id in by_id, -counts[tag_id], tag_id.zfill(12))

    rows: list[tuple[object, ...]] = []
    for tag_id in sorted(counts, key=order):
        mapped = by_id.get(tag_id, [])
        name = names.get(tag_id) or (mapped[0].note if mapped else "")
        action = mapped[0].action if mapped else ""
        targets = ", ".join(entry.target for entry in mapped if entry.target)
        rows.append((tag_id, name, counts[tag_id], action, targets))
    covered = sum(counts[tag_id] for tag_id in counts if tag_id in by_id)
    total = counts.total()
    percent = 100 * covered / total if total else 0
    notes.insert(0, f"# Coverage: {covered}/{total} tag uses ({percent:.1f}%)")
    return rows, notes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("catalog", type=Path, help="built catalog (catalog.sqlite)")
    _ = parser.add_argument(
        "map",
        type=Path,
        nargs="?",
        help="tag map TSV (default: the repository map of the site)",
    )
    _ = parser.add_argument(
        "--site",
        choices=sorted(SITES),
        default="dlsite",
        help="the site to report (default: dlsite)",
    )
    _ = parser.add_argument(
        "--state",
        type=Path,
        help="read DLsite genre names, Steam tag names or the VNDB tag tree from "
        + "the builder's state.sqlite",
    )
    args = parser.parse_args(argv)
    catalog = cast(Path, args.catalog)
    site = cast(str, args.site)
    map_path = cast(Path | None, args.map) or SITES[site].path
    state_path = cast(Path | None, args.state)
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    if site in _TAG_COLUMNS:
        try:
            entries, dropped = read_tag_map(map_path, site)
            steam_rows, notes = _site_report(site, catalog, state_path, entries)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
        for problem in dropped:
            print(problem, file=sys.stderr)
        header = (
            ("tag_id", "name", "apps", "action", "target")
            if site == "steam"
            else ("tag_slug", "name", "games", "action", "target")
        )
        _ = cast(int, writer.writerow(header))
        for row in steam_rows:
            _ = cast(int, writer.writerow(row))
        for note in notes:
            print(note)
        return 0
    if site == "vndb":
        try:
            entries, dropped = read_tag_map(map_path, site)
            vndb_rows, notes = _vndb_report(catalog, state_path, entries)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.error(str(exc))
        for problem in dropped:
            print(problem, file=sys.stderr)
        _ = cast(
            int,
            writer.writerow(("tag_id", "name", "vns", "action", "target", "source")),
        )
        for row in vndb_rows:
            _ = cast(int, writer.writerow(row))
        for note in notes:
            print(note)
        return 0
    try:
        entries, dropped = read_tag_map(map_path, site)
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
        by_id[entry.tag_id].append(entry)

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
