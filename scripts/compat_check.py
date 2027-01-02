# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that this tree stays compatible with the last stable wLib release.

Runs the backend of this tree and of the baseline release (a temporary
worktree with its own venv) in temporary home folders, without a window or
network access, and checks:

1. new files into the baseline: a backup and a sync file exported here
   (after a mocked update check) import into an empty baseline library with
   every field the baseline knows equal to this library. Both versions also
   agree on LC use for games written by this tree, and, after the same mocked
   update check, on the other sources each game uses and its latest site.
   Games that differ only because of an own link turned off for the game or a
   site turned off in Settings (`sources_off`), or only by Steam, itch.io and
   Anime-Sharing sources (which 1.1.0 keeps as plain store links), are listed,
   not failed;
2. database downgrade: the baseline opens a database used here, edits a game,
   and this tree keeps the edits when it opens the database again, with the
   per-source state rows following the legacy columns and the live-read
   times (`live_at`) of the VNDB and Steam rows kept. The baseline also
   starts on a queue with a DLsite download and a Ryuugames browser row next
   to an F95 download, keeps the F95 download and can remove the other two;
3. schema diff: every baseline table, column and index exists here with the
   same type, on a new database and on one the baseline made. Objects only
   this tree has are listed;
4. mixed-version folder sync: a baseline and a current device sync through one
   folder three times with edits in between and end equal. Then both play
   and remove games: this tree keeps the play history of the removed ones,
   writes it to the file again, and the exchange ends;
5. catalog: a snapshot built here with Steam apps, itch.io games, Anime-Sharing
   threads, their groups, links and tag map rows and VNDB status gives a
   baseline without those sites (v1.1.0) the same Discover cards and catalog
   values of the five older sites as a snapshot without them; a baseline
   with them only has to read it. This tree reads it too;
6. link sites: a game's Anime-Sharing and itch.io links go through the
   baseline (backup and sync, there and back) and come back unchanged,
   without a duplicate game. A baseline without the new sites keeps the
   Anime-Sharing link as an `other` link, a newer one as `animesharing`.
7. library features: games with series, launch commands and an EasyRPG
   choice go through the baseline (backup and sync, there and back) and keep
   those values here without a duplicate game; the sync file holds no launch
   command; the baseline opens and edits that database without changing a
   launch mode; a mixed-version folder sync keeps the series here.
8. catalog patch: this tree's builder publishes two cores and a core patch to
   a local server (127.0.0.1, never the production bucket). The baseline
   installs the second core from the patch when it reads patches (v2.0.0 and
   later), else from the full snapshot, and from the full snapshot when the
   manifest advertises no patch; this tree installs the same bytes from the
   patch, and falls back to the full snapshot once when the patch is damaged
   or missing.
9. source rich: a library with every per-game preference column of the
   multisource milestone, a filled Hidden list of Discover, the kept play
   history of a removed game with the Stats setting, protected blanks, two DLsite editions, an offline
   local game and device-local account data. The baseline reads new backup
   and sync files; its legacy edit comes back by file, database downgrade and
   re-upgrade and mixed folder sync without losing a newer choice; this tree
   reads the baseline's files of the same library; latest sites stay ones the
   baseline knows; account data never leaves its device. From v2.1.0 on, the
   date that the baseline gives a finished game arrives here too.
10. catalog delivery: core-only, enriched (gallery package), stale package,
   damaged package, interrupted patch and a new device without a base. Every
   device ends on the same core; the baseline never asks for optional data and
   finds the patched game; this tree shows the same Discover cards,
   identities, tags, values and indexes in every case, and removing the
   packages leaves the core and no gallery reference.
11. game versions: a game with default 0.9, a kept version folder "v0.8", an
   installed version "JP 0.9", an ordinary target "Config", version events and
   both version settings. The baseline imports the backup (with version targets
   as ordinary targets keeping name and executable), exports it back without
   losing version data on this tree, opens the database and launches "v0.8" as
   an ordinary target, and when this tree reopens the database every target the
   baseline did not delete keeps its version, install folder and version kind,
   along with version events and both settings.
12. check frequency: "Every start", "Daily" and "Catalog only" chosen here reach
   the baseline by backup, sync file and in the same database, and "Daily" by
   mixed folder sync. A release that does not know a choice reads it as weekly,
   and "Catalog only" as off;
   this tree keeps them when the baseline changed nothing, and follows a change
   that the baseline makes.
13. data folder: this tree uses a library in a chosen data folder, without
   WLIB_DATA_DIR. A baseline from v2.1.0 on opens the same library. An older
   one does not know the choice: it opens its own empty library in the default
   folder and changes no file of the chosen one. This tree then opens the
   chosen library again, unchanged.

Usage: python scripts/compat_check.py [--baseline v2.1.1] [--only NAME ...]
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast, override

sys.path.insert(0, str(Path(__file__).resolve().parent))

from compat_tools import (  # noqa: E402
    BASELINE_TAG,
    FIXTURES_DIR,
    PROBE,
    Home,
    NotIsolated,
    Tree,
    TreeBuildError,
    check_isolated,
    current_tree,
    new_home,
    probe,
    probe_json,
    release_at_least,
    release_tree,
)

# Columns whose value is a row id, a write time or a device-local cache.
VOLATILE = frozenset(
    {
        "id",
        "sync_local_modified_at",
        "sync_modified_at",
        "updated_at",
        "created_at",
        "cover_cache",
        "cover_cache_url",
        "cover_local",
        "metadata_resolved_at",
    }
)


class CheckFailed(AssertionError):
    """One compatibility check found a difference."""


def _games(dump: object) -> list[dict[str, object]]:
    if not isinstance(dump, Mapping):
        raise CheckFailed("probe dump is not an object")
    games = dump.get("games")
    if not isinstance(games, list):
        raise CheckFailed("probe dump has no game list")
    return [dict(game) for game in games if isinstance(game, Mapping)]


def _by(
    games: Sequence[Mapping[str, object]], key: str
) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for game in games:
        value = str(game.get(key) or "")
        if value in result:
            raise CheckFailed(f"two games share {key} {value!r}")
        result[value] = dict(game)
    return result


def _links(game: Mapping[str, object]) -> list[tuple[str, str]]:
    raw = game.get("links")
    links = raw if isinstance(raw, list) else []
    return sorted(
        (str(link.get("source")), str(link.get("id")))
        for link in links
        if isinstance(link, Mapping)
    )


def _compare(
    name: str,
    source: Sequence[Mapping[str, object]],
    target: Sequence[Mapping[str, object]],
    fields: Sequence[str],
    *,
    key: str = "title",
) -> list[str]:
    problems: list[str] = []
    want, got = _by(source, key), _by(target, key)
    if set(want) != set(got):
        problems.append(
            f"{name}: games differ: only source {sorted(set(want) - set(got))}, "
            + f"only target {sorted(set(got) - set(want))}"
        )
    for game_key, source_game in want.items():
        target_game = got.get(game_key)
        if target_game is None:
            continue
        for field in fields:
            if field in VOLATILE or field not in target_game:
                continue
            if field == "links":
                if _links(source_game) != _links(target_game):
                    problems.append(
                        f"{name}: {game_key}: links {_links(source_game)} "
                        + f"!= {_links(target_game)}"
                    )
                continue
            if field not in source_game:
                continue
            if _same(source_game[field], target_game[field]):
                continue
            problems.append(
                f"{name}: {game_key}: {field} {source_game[field]!r} "
                + f"!= {target_game[field]!r}"
            )
    return problems


def _same(left: object, right: object) -> bool:
    if left == right:
        return True
    # SQLite gives back 1 for a stored True and None for an empty JSON list.
    empty = (None, "", "[]", "{}", 0, False)
    if left in empty and right in empty:
        return True
    # An import writes JSON columns with other spacing than the app does.
    left_json, right_json = _json_container(left), _json_container(right)
    return left_json is not None and left_json == right_json


def _json_container(value: object) -> object:
    """The object or list in a JSON text; None for anything else."""
    if not isinstance(value, str) or not value.startswith(("{", "[")):
        return None
    try:
        return cast(object, json.loads(value))
    except ValueError:
        return None


def _field_names(tree: Tree, home: Home, kinds: Sequence[str]) -> list[str]:
    fields = probe_json(tree, home, "fields")
    if not isinstance(fields, Mapping):
        raise CheckFailed("fields probe returned no object")
    names: list[str] = []
    for kind in kinds:
        raw = fields.get(kind)
        if isinstance(raw, list):
            names.extend(str(name) for name in raw if str(name) not in names)
    return names


def _current_library(
    scratch: Path, current: Tree, *, source_choices: bool = False
) -> Home:
    """This tree's fixed library after a mocked full update check.

    `source_choices` also turns a site off in Settings before the check.
    """
    home = new_home(scratch, "current-source")
    _ = probe(current, home, "seed", "--update-check-games")
    if source_choices:
        _ = probe(current, home, "seed-source-choices")
    _ = probe_json(current, home, "check")
    return home


def _latest_site_problems(
    scratch: Path, baseline: Tree, files: Sequence[Path]
) -> list[str]:
    """Every latest site value in the files must be one the baseline keeps."""
    values: set[str] = set()
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        for game in data.get("games") or []:
            metadata = game.get("metadata") if isinstance(game, Mapping) else None
            if isinstance(metadata, Mapping):
                values.add(str(metadata.get("latest_site") or ""))
    home = new_home(scratch, "latest-sites")
    out = home.path / "latest-sites.json"
    _ = probe(baseline, home, "latest-sites", *sorted(values), "--out", str(out))
    read = json.loads(out.read_text(encoding="utf-8"))
    return [
        f"new files: latest site {value!r} is read as {read.get(value)!r} by "
        + baseline.name
        for value in sorted(values)
        if read.get(value) != value
    ]


def _lc_use(tree: Tree, home: Home, *, legacy: bool = False) -> Mapping[str, object]:
    args = ("--legacy",) if legacy else ()
    result = probe_json(tree, home, "lc-use", *args)
    if not isinstance(result, Mapping):
        raise CheckFailed("LC use probe returned no object")
    return result


def _lc_use_problems(
    kind: str,
    current_use: Mapping[str, object],
    baseline_use: Mapping[str, object],
    untouched: set[str],
) -> list[str]:
    problems: list[str] = []
    for title, used in current_use.items():
        if title in baseline_use and used == baseline_use[title]:
            continue
        if title in untouched and baseline_use.get(title) is False and used is True:
            print(f"LC use ({kind}): {title} differs on an untouched legacy row")
            continue
        problems.append(
            f"LC use ({kind}): {title}: current={used}, baseline={baseline_use.get(title)}"
        )
    return problems


def _source_use(tree: Tree, home: Home, *, legacy: bool) -> Mapping[str, object]:
    args = ("--legacy",) if legacy else ()
    result = probe_json(tree, home, "source-use", *args)
    if not isinstance(result, Mapping):
        raise CheckFailed("source use probe returned no object")
    return result


def _ignored_keys(game: Mapping[str, object]) -> set[str]:
    raw = game.get("ignored_sources")
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        return set()
    return {str(item) for item in value} if isinstance(value, list) else set()


def _json_list(raw: object) -> list[object]:
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        return []
    return cast(list[object], value) if isinstance(value, list) else []


def _effective_sites_off(settings: Mapping[str, object]) -> set[str]:
    """The sites turned off on this device, as `core.source_choices` resolves
    them: the device override when it is on, else the shared choice."""
    override = str(settings.get("sources_override_enabled") or "").strip().lower()
    key = (
        "sources_off_override"
        if override in ("true", "1", "yes", "on")
        else "sources_off"
    )
    return {str(site).strip().lower() for site in _json_list(settings.get(key))}


def _f95_key(game: Mapping[str, object]) -> str:
    """The `f95:<thread id>` key of the game's saved F95 URL, or ""."""
    url = str(game.get("f95_url") or "").strip()
    match = re.search(r"/threads/(?:[^/]*\.)?(\d+)/?", url)
    return f"f95:{int(match.group(1))}" if match else ""


@dataclass(frozen=True)
class _SourceChoice:
    """Why a game may use fewer sources here than in the baseline."""

    reason: str
    # Source keys and whole sites the game's explicit choices leave out.
    keys: frozenset[str]
    sites: frozenset[str]


def _source_choice_reasons(
    games: Sequence[Mapping[str, object]], settings: Mapping[str, object]
) -> dict[str, _SourceChoice]:
    """The explicit choice behind each game that may use other sources here."""
    sites_off = _effective_sites_off(settings)
    reasons: dict[str, _SourceChoice] = {}
    for game in games:
        keys = {f"{site}:{external_id}" for site, external_id in _links(game)}
        if f95_key := _f95_key(game):
            keys.add(f95_key)
        turned_off = sorted(keys & _ignored_keys(game))
        sites = {key.partition(":")[0] for key in keys}
        if game.get("lc_url"):
            sites.add("lc")
        off_here = sorted(sites & sites_off)
        parts: list[str] = []
        if turned_off:
            parts.append("own source turned off: " + ", ".join(turned_off))
        if off_here:
            parts.append("site turned off: " + ", ".join(off_here))
        if parts:
            reasons[str(game.get("title"))] = _SourceChoice(
                "; ".join(parts), frozenset(turned_off), frozenset(off_here)
            )
    return reasons


def _explained_by(used: object, old: object, choice: _SourceChoice) -> bool:
    """True when `used` is `old` without the sources `choice` leaves out.

    Sources of sites older wLib does not use may be added; nothing else may
    differ. The latest site follows the remaining sources.
    """
    if not isinstance(used, Mapping) or not isinstance(old, Mapping):
        return False
    here, there = cast(Mapping[str, object], used), cast(Mapping[str, object], old)
    new_sources, old_sources = here.get("sources"), there.get("sources")
    if not isinstance(new_sources, list) or not isinstance(old_sources, list):
        return False

    def left_out(key: str) -> bool:
        return key in choice.keys or key.partition(":")[0] in choice.sites

    kept_new = sorted(
        str(item)
        for item in cast(list[object], new_sources)
        if str(item).partition(":")[0] not in _LATER_SOURCE_SITES
    )
    if any(left_out(str(key)) for key in cast(list[object], new_sources)):
        return False
    expected = sorted(
        str(item) for item in cast(list[object], old_sources) if not left_out(str(item))
    )
    if kept_new != expected:
        return False
    previous = str(there.get("latest_site") or "")
    latest = str(here.get("latest_site") or "")
    if latest == previous:
        return True
    # The source-use probe reports LC separately. Only dropping a previous
    # latest site can explain switching to another remaining provider.
    removed = {
        str(key).partition(":")[0]
        for key in cast(list[object], old_sources)
        if left_out(str(key))
    }
    if "lc" in choice.sites:
        removed.add("lc")
    previous_sites = {"f95", "lc"} if previous == "both" else {previous}
    if not previous_sites.intersection(removed):
        return False
    remaining = {key.partition(":")[0] for key in expected}
    if previous == "both" and "lc" not in removed:
        remaining.add("lc")
    return not latest or latest in remaining


# Sites that became sources after wLib 1.1.0. The baseline keeps their links
# as plain store links, so a game may use more sources here, never others.
_LATER_SOURCE_SITES = frozenset({"steam", "itch", "animesharing"})


def _only_later_sites(used: object, old: object) -> bool:
    """True when `used` is `old` plus sources of later sites, same latest site."""
    if not isinstance(used, Mapping) or not isinstance(old, Mapping):
        return False
    here, there = cast(Mapping[str, object], used), cast(Mapping[str, object], old)
    if here.get("latest_site") != there.get("latest_site"):
        return False
    new_sources, old_sources = here.get("sources"), there.get("sources")
    if not isinstance(new_sources, list) or not isinstance(old_sources, list):
        return False
    kept = [
        str(item)
        for item in cast(list[object], new_sources)
        if str(item).partition(":")[0] not in _LATER_SOURCE_SITES
    ]
    return kept != new_sources and kept == [
        str(item) for item in cast(list[object], old_sources)
    ]


def _source_use_problems(
    current_use: Mapping[str, object],
    baseline_use: Mapping[str, object],
    reasons: Mapping[str, _SourceChoice],
    untouched: set[str],
) -> list[str]:
    problems: list[str] = []
    for title, used in current_use.items():
        old = baseline_use.get(title)
        if old == used:
            continue
        choice = reasons.get(title)
        if choice is not None and _explained_by(used, old, choice):
            print(f"source use: {title} differs ({choice.reason})")
            continue
        if choice is None and _only_later_sites(used, old):
            print(
                f"source use: {title} differs only by sources wLib 1.1.0 does not use"
            )
            continue
        if (
            title in untouched
            and isinstance(used, Mapping)
            and isinstance(old, Mapping)
            and used.get("sources") == old.get("sources")
        ):
            print(f"source use: {title} latest site differs on an untouched legacy row")
            continue
        problems.append(f"source use: {title}: current={used}, baseline={old}")
    return problems


def check_new_files_into_baseline(
    scratch: Path, baseline: Tree, current: Tree
) -> list[str]:
    source = _current_library(scratch, current, source_choices=True)
    # Before the LC writer game, which the baseline library does not have.
    current_sources = _source_use(current, source, legacy=False)
    original_games = _games(probe_json(current, source, "dump"))
    untouched = {
        str(game["title"])
        for game in original_games
        if game.get("f95_url") and game.get("lc_url") and game.get("lc_mode") == ""
    }
    _ = probe(current, source, "seed-lc-writer")
    current_use = _lc_use(current, source)
    backup = source.path / "new-backup.json"
    sync = source.path / "new-sync.json"
    _ = probe(current, source, "export", str(backup), str(sync))
    source_dump = probe_json(current, source, "dump")
    source_games = _games(source_dump)
    settings = source_dump.get("settings") if isinstance(source_dump, Mapping) else None
    reasons = _source_choice_reasons(
        source_games, settings if isinstance(settings, Mapping) else {}
    )
    problems: list[str] = _latest_site_problems(scratch, baseline, (backup, sync))
    backup_settings = json.loads(backup.read_text(encoding="utf-8")).get("settings")
    if isinstance(backup_settings, Mapping) and "sources_off" in backup_settings:
        print("new backup: carries sources_off")
    probe_home = new_home(scratch, "baseline-fields")
    all_fields = [
        *_field_names(
            baseline,
            probe_home,
            ("metadata", "user_state", "launch_config", "executable_paths"),
        ),
        "links",
    ]
    sync_fields = [*_field_names(baseline, probe_home, ("metadata", "user_state"))]
    for kind, path, fields in (
        ("backup", backup, all_fields),
        ("sync", sync, sync_fields),
    ):
        target = new_home(scratch, f"baseline-{kind}")
        try:
            _ = probe(baseline, target, "import", str(path), "--mode", kind)
        except RuntimeError as exc:
            problems.append(f"new {kind} into {baseline.name}: import failed: {exc}")
            continue
        target_games = _games(probe_json(baseline, target, "dump"))
        problems += _compare(
            f"new {kind} into {baseline.name}", source_games, target_games, fields
        )
        problems += _lc_use_problems(
            kind, current_use, _lc_use(baseline, target, legacy=True), untouched
        )
    # The same fixed library and mocked update check on the baseline: each
    # game must use the same other sources and end with the same latest site,
    # except for the listed source choices.
    baseline_home = new_home(scratch, "baseline-check")
    try:
        _ = probe(baseline, baseline_home, "seed", "--update-check-games")
        _ = probe(baseline, baseline_home, "seed-source-choices")
        _ = probe_json(baseline, baseline_home, "check")
        problems += _source_use_problems(
            current_sources,
            _source_use(baseline, baseline_home, legacy=True),
            reasons,
            untouched,
        )
    except RuntimeError as exc:
        problems.append(f"source use: {baseline.name} update check failed: {exc}")
    return problems


def _live_reads(dump: object) -> dict[tuple[str, str], object]:
    """`(title, site) -> live_at` of every state row a live read marked."""
    found: dict[tuple[str, str], object] = {}
    for game in _games(dump):
        state = game.get("source_state")
        if not isinstance(state, Mapping):
            continue
        for site, row in cast(Mapping[str, object], state).items():
            if isinstance(row, Mapping) and row.get("live_at"):
                found[(str(game.get("title")), str(site))] = row.get("live_at")
    return found


def check_database_downgrade(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    source = _current_library(scratch, current)
    # VNDB and Steam rows of the mocked check carry `live_at` (live reads).
    live_before = _live_reads(probe_json(current, source, "dump"))
    old = new_home(scratch, "downgrade")
    shutil.rmtree(old.data_dir)
    _ = shutil.copytree(source.data_dir, old.data_dir)
    problems: list[str] = []
    # The baseline opens the database (its migrations run) and edits a game
    # the way the user and an update check there would.
    try:
        _ = probe(
            baseline,
            old,
            "edit",
            "--thread",
            "100006",
            "--title",
            "Compat User State Edited",
            "--finished",
            "0.5",
            "--latest",
            "0.9",
        )
    except RuntimeError as exc:
        return [f"downgrade: {baseline.name} could not open or edit: {exc}"]
    games = _by(_games(probe_json(current, old, "dump")), "title")
    edited = games.get("Compat User State Edited")
    if edited is None:
        return ["downgrade: the baseline title edit was lost"]
    for column, value in (
        ("finished_version", "0.5"),
        ("f95_latest_version", "0.9"),
        ("latest_version", "0.9"),
        ("latest_site", "f95"),
    ):
        if edited.get(column) != value:
            problems.append(
                f"downgrade: {column} is {edited.get(column)!r}, expected {value!r}"
            )
    problems += _queue_downgrade_problems(current, baseline, old)
    if (current.path / "core" / "vndb.py").is_file():
        if not live_before:
            problems.append("downgrade: the mocked check wrote no live_at rows")
        live_after = _live_reads(probe_json(current, old, "dump"))
        if live_after != live_before:
            problems.append(
                f"downgrade: live_at rows changed: {live_before!r} -> {live_after!r}"
            )
    if (current.path / "core" / "sources" / "state.py").is_file():
        state = edited.get("source_state")
        f95_row = state.get("f95") if isinstance(state, Mapping) else None
        if not isinstance(f95_row, Mapping):
            problems.append("downgrade: the F95 state row is missing")
        elif f95_row.get("latest_version") != "0.9":
            problems.append(
                "downgrade: the F95 state row did not follow the legacy column: "
                + repr(f95_row.get("latest_version"))
            )
    return problems


def _queue_downgrade_problems(current: Tree, baseline: Tree, home: Home) -> list[str]:
    """The baseline starts on a queue with rows of the new sites."""
    ids = probe_json(current, home, "seed-queue")
    if not isinstance(ids, Mapping):
        return ["downgrade queue: seed returned no ids"]
    f95_id, dlsite_id, ryuu_id = (
        str(ids.get(name)) for name in ("f95", "dlsite", "ryuugames")
    )
    before = _games(probe_json(current, home, "dump"))
    try:
        result = probe_json(
            baseline, home, "queue", "--remove", dlsite_id, "--remove", ryuu_id
        )
    except RuntimeError as exc:
        return [f"downgrade queue: {baseline.name} did not start: {exc}"]
    if not isinstance(result, Mapping):
        return ["downgrade queue: probe returned no object"]
    problems: list[str] = []
    shown = result.get("shown")
    for job_id in (f95_id, dlsite_id, ryuu_id):
        if not isinstance(shown, list) or job_id not in shown:
            problems.append(f"downgrade queue: {baseline.name} does not show {job_id}")
    removed = result.get("removed")
    for job_id in (dlsite_id, ryuu_id):
        answer = removed.get(job_id) if isinstance(removed, Mapping) else None
        if not isinstance(answer, Mapping) or answer.get("success") is not True:
            problems.append(f"downgrade queue: could not remove {job_id}: {answer}")
    rows = result.get("rows")
    left = {
        str(row.get("id")): row
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, Mapping)
    }
    if set(left) != {f95_id}:
        problems.append(
            f"downgrade queue: rows left {sorted(left)}, expected [{f95_id}]"
        )
    f95_row = left.get(f95_id)
    if f95_row is not None and (
        f95_row.get("state") != "paused"
        or json.loads(str(f95_row.get("source")))["host"] != "pixeldrain"
    ):
        problems.append(f"downgrade queue: the F95 download changed: {dict(f95_row)}")
    if len(_games(probe_json(current, home, "dump"))) != len(before):
        problems.append("downgrade queue: games changed")
    return problems


def _schema_problems(
    name: str, baseline_schema: Mapping[str, object], schema: Mapping[str, object]
) -> list[str]:
    problems: list[str] = []
    for object_key, raw_entry in baseline_schema.items():
        if not isinstance(raw_entry, Mapping):
            continue
        entry = raw_entry
        current_entry = schema.get(object_key)
        if not isinstance(current_entry, Mapping):
            problems.append(f"{name}: {object_key} is missing")
            continue
        if entry.get("type") == "table":
            old_columns = entry.get("columns")
            new_columns = current_entry.get("columns")
            if not isinstance(old_columns, Mapping) or not isinstance(
                new_columns, Mapping
            ):
                continue
            for column, column_type in old_columns.items():
                if column not in new_columns:
                    problems.append(f"{name}: {object_key}.{column} is missing")
                elif new_columns[column] != column_type:
                    problems.append(
                        f"{name}: {object_key}.{column} type {column_type} "
                        + f"became {new_columns[column]}"
                    )
        elif entry.get("type") == "index" and entry.get("columns") != current_entry.get(
            "columns"
        ):
            problems.append(f"{name}: {object_key} columns changed")
    return problems


# Additive schema introduced by Milestone 3 (game versions). Checking it here
# ensures dropping or renaming a version column fails the schema diff even while
# BASELINE_TAG precedes Milestone 3.
REQUIRED_VERSION_SCHEMA: Mapping[str, Mapping[str, object]] = {
    "table:game_launch_targets": {
        "type": "table",
        "columns": {
            "version": "TEXT",
            "install_root": "TEXT",
            "version_kind": "TEXT",
            "launch_mode": "TEXT",
        },
    },
    "table:game_version_events": {
        "type": "table",
        "columns": {
            "id": "INTEGER",
            "game_id": "INTEGER",
            "version": "TEXT",
            "kind": "TEXT",
            "at": "TEXT",
        },
    },
    "index:idx_game_version_events_game_at": {
        "type": "index",
        "columns": ["game_id", "at"],
    },
}


def _added_columns(
    baseline_schema: Mapping[str, object], schema: Mapping[str, object]
) -> list[str]:
    added: list[str] = []
    for object_key, current_entry in sorted(schema.items()):
        baseline_entry = baseline_schema.get(object_key)
        if not isinstance(current_entry, Mapping) or not isinstance(
            baseline_entry, Mapping
        ):
            continue
        if current_entry.get("type") != "table":
            continue
        old_cols = baseline_entry.get("columns")
        new_cols = current_entry.get("columns")
        if not isinstance(old_cols, Mapping) or not isinstance(new_cols, Mapping):
            continue
        table = object_key.partition(":")[2]
        for col in sorted(set(new_cols) - set(old_cols)):
            added.append(f"{table}.{col}")
    return added


def check_schema(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    old_home = new_home(scratch, "schema-baseline")
    baseline_schema = probe_json(baseline, old_home, "schema")
    new_home_ = new_home(scratch, "schema-current")
    current_schema = probe_json(current, new_home_, "schema")
    # The same database after this tree upgraded a baseline file.
    upgraded = probe_json(current, old_home, "schema")
    if not isinstance(baseline_schema, Mapping):
        return ["schema: baseline probe returned no object"]
    problems: list[str] = []
    for name, schema in (("new database", current_schema), ("upgrade", upgraded)):
        if not isinstance(schema, Mapping):
            problems.append(f"schema {name}: probe returned no object")
            continue
        problems += _schema_problems(f"schema {name}", baseline_schema, schema)
        problems += _schema_problems(
            f"schema {name} (game versions)", REQUIRED_VERSION_SCHEMA, schema
        )
        added = sorted(set(schema) - set(baseline_schema))
        added_cols = _added_columns(baseline_schema, schema)
        print(f"schema {name}: only here: {', '.join(added) or 'nothing'}")
        print(f"schema {name}: added columns: {', '.join(added_cols) or 'nothing'}")
    return problems


def _sync(tree: Tree, home: Home, folder: Path) -> None:
    status = probe_json(tree, home, "sync", str(folder))
    if not isinstance(status, Mapping):
        raise CheckFailed(f"{tree.name} sync returned no status")
    state = str(status.get("state") or "")
    error = str(status.get("last_error") or "")
    if state not in ("idle", "") or error:
        raise CheckFailed(f"{tree.name} sync ended in state {state!r}: {error}")


def check_mixed_sync(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    folder = scratch / "sync-folder"
    folder.mkdir(exist_ok=True)
    old = new_home(scratch, "sync-baseline")
    new = new_home(scratch, "sync-current")
    _ = probe(baseline, old, "seed")
    _ = probe(current, new, "dump", str(new.path / "init.json"))
    edits: list[tuple[Tree, Home, str, str, str]] = [
        (baseline, old, "100001", "Compat F95 Only R1", "0.31"),
        (current, new, "100002", "Compat Both Tie R2", "1.21"),
        (baseline, old, "100006", "Compat User State R3", "0.71"),
    ]
    problems: list[str] = []
    try:
        _sync(baseline, old, folder)
        _sync(current, new, folder)
        for tree, home, thread, title, latest in edits:
            _ = probe(
                tree,
                home,
                "edit",
                "--thread",
                thread,
                "--title",
                title,
                "--finished",
                "0.1",
                "--latest",
                latest,
            )
            _sync(tree, home, folder)
            other = (current, new) if tree is baseline else (baseline, old)
            _sync(*other, folder)
            _sync(tree, home, folder)
    except (CheckFailed, RuntimeError) as exc:
        return [f"mixed sync: {exc}"]
    probe_home = new_home(scratch, "sync-fields")
    fields = [
        *_field_names(baseline, probe_home, ("metadata", "user_state")),
        "sync_uid",
    ]
    old_games = _games(probe_json(baseline, old, "dump"))
    new_games = _games(probe_json(current, new, "dump"))
    problems += _compare("mixed sync", old_games, new_games, fields, key="sync_uid")
    titles = {str(game.get("title")) for game in new_games}
    for _tree, _home, _thread, title, _latest in edits:
        if title not in titles:
            problems.append(f"mixed sync: edit {title!r} did not reach both devices")
    problems += _mixed_play_problems(baseline, current, old, new, folder)
    return problems + _mixed_cover_problems(baseline, current, old, new, folder)


def _mixed_play_problems(
    baseline: Tree, current: Tree, old: Home, new: Home, folder: Path
) -> list[str]:
    """Both devices play and remove games. The baseline writes files without
    kept play history; this tree keeps its own, uploads it again and stops."""

    def file_bytes() -> bytes:
        return (folder / "wlib-library.json").read_bytes()

    def history() -> dict[str, list[int]]:
        dump = probe_json(current, new, "dump")
        raw = dump.get("play_history") if isinstance(dump, Mapping) else None
        removed = raw.get("removed") if isinstance(raw, Mapping) else None
        if not isinstance(removed, list):
            raise CheckFailed("the dump has no play history")
        return {
            str(game["title"]): [int(session[3]) for session in game["sessions"]]
            for game in removed
        }

    problems: list[str] = []
    try:
        # Here: one game played and removed, two more played.
        for thread, seconds in (("100005", 500), ("100001", 600), ("100002", 700)):
            _ = probe(
                current, new, "play", "--thread", thread, "--seconds", str(seconds)
            )
        _ = probe(current, new, "remove", "--thread", "100005")
        _sync(current, new, folder)
        _sync(baseline, old, folder)
        # There: one of them played, the other one removed.
        _ = probe(baseline, old, "play", "--thread", "100002", "--seconds", "800")
        _ = probe(baseline, old, "remove", "--thread", "100001")
        _sync(baseline, old, folder)
        if "play_history" in json.loads(file_bytes()):
            print(f"mixed play: {baseline.name} writes play_history itself")
        _sync(current, new, folder)
        want = {"Compat Archived": [500], "Compat F95 Only R1": [600]}
        if history() != want:
            problems.append(f"mixed play: kept histories {history()}, expected {want}")
        stored = json.loads(file_bytes()).get("play_history") or {}
        if len(stored.get("removed_games") or []) != 2:
            problems.append("mixed play: the file did not get the histories again")
        for tree, home in ((baseline, old), (current, new)):
            _sync(tree, home, folder)
        settled = file_bytes()
        for tree, home in ((baseline, old), (current, new), (baseline, old)):
            _sync(tree, home, folder)
        if file_bytes() != settled:
            problems.append("mixed play: the exchange does not end")
        for tree, home in ((baseline, old), (current, new)):
            games = _by(_games(probe_json(tree, home, "dump")), "title")
            sessions = games["Compat Both Tie R2"].get("sessions")
            if sessions != [700, 800]:
                problems.append(f"mixed play: {tree.name} has sessions {sessions}")
            if want.keys() & games.keys():
                problems.append(f"mixed play: {tree.name} still has a removed game")
        if history() != want:
            problems.append(f"mixed play: the histories changed to {history()}")
    except (CheckFailed, RuntimeError, KeyError) as exc:
        problems.append(f"mixed play: {exc}")
    return problems


def _mixed_cover_problems(
    baseline: Tree, current: Tree, old: Home, new: Home, folder: Path
) -> list[str]:
    """The baseline reads a file with own covers and writes it without them. This
    tree keeps its cover, puts the reference back and stops."""
    path, thread = folder / "wlib-library.json", "100002"

    def reference() -> object:
        games = json.loads(path.read_bytes())["games"]
        found = [
            game.get("own_cover")
            for game in games
            if f".{thread}/" in str(game["metadata"].get("f95_url"))
        ]
        return found[0] if len(found) == 1 else None

    problems: list[str] = []
    try:
        cover = ("own-cover", "--thread", thread)
        set_here = probe_json(current, new, *cover, "--content", "compat")
        want = cast(Mapping[str, object], set_here)["own_cover"]
        _sync(current, new, folder)
        if not want or reference() != want:
            problems.append("mixed covers: the sync file does not name the cover")
        _sync(baseline, old, folder)
        _ = probe(baseline, old, "play", "--thread", thread, "--seconds", "90")
        _sync(baseline, old, folder)
        if reference() is not None:
            print(f"mixed covers: {baseline.name} writes own covers itself")
        _sync(current, new, folder)
        if probe_json(current, new, *cover) != set_here:
            problems.append("mixed covers: this tree lost its cover")
        if reference() != want:
            problems.append("mixed covers: the file did not get the cover again")
        for tree, home in ((baseline, old), (current, new)):
            _sync(tree, home, folder)
        settled = path.read_bytes()
        for tree, home in ((baseline, old), (current, new), (baseline, old)):
            _sync(tree, home, folder)
        if path.read_bytes() != settled:
            problems.append("mixed covers: the exchange does not end")
    except (CheckFailed, RuntimeError, KeyError) as exc:
        problems.append(f"mixed covers: {exc}")
    return problems


LINK_SITES_TITLE = "Compat Anime-Sharing And Itch"
ANIMESHARING_URL = "https://www.anime-sharing.com/threads/2144998/"


def _knows_new_sites(tree: Tree) -> bool:
    """The tree has the Steam, itch.io and Anime-Sharing providers (wLib 1.2.0)."""
    return (tree.path / "core" / "steam_store.py").is_file()


def _link_sites_game(dump: object) -> Mapping[str, object] | None:
    games = [g for g in _games(dump) if g.get("title") == LINK_SITES_TITLE]
    if len(games) > 1:
        raise CheckFailed(f"{len(games)} games are named {LINK_SITES_TITLE!r}")
    return games[0] if games else None


def check_link_sites_round_trip(
    scratch: Path, baseline: Tree, current: Tree
) -> list[str]:
    """Anime-Sharing and itch.io links survive a trip through the baseline:
    export here, import there (a baseline without the new sites keeps
    Anime-Sharing as an `other` link with the same URL), export there, import
    here: Anime-Sharing again, no duplicate."""
    if not _knows_new_sites(current):
        return []
    baseline_source = "animesharing" if _knows_new_sites(baseline) else "other"
    problems: list[str] = []
    here = new_home(scratch, "link-sites")
    _ = probe(current, here, "seed", "--link-sites-game")
    original = _link_sites_game(probe_json(current, here, "dump"))
    if original is None or _links(original) != [
        ("animesharing", "2144998"),
        ("itch", "studio/compat-game"),
    ]:
        return [f"link sites: the seeded links are {original and _links(original)}"]
    backup = here.path / "link-sites-backup.json"
    sync = here.path / "link-sites-sync.json"
    _ = probe(current, here, "export", str(backup), str(sync))
    for kind, path in (("backup", backup), ("sync", sync)):
        there = new_home(scratch, f"link-sites-{kind}")
        try:
            _ = probe(baseline, there, "import", str(path), "--mode", kind)
        except RuntimeError as exc:
            problems.append(f"link sites: {kind} into {baseline.name}: {exc}")
            continue
        old_game = _link_sites_game(probe_json(baseline, there, "dump"))
        if old_game is None:
            problems.append(f"link sites: {kind} into {baseline.name}: no game")
            continue
        raw = old_game.get("links")
        urls = {
            (str(link.get("source")), str(link.get("url")))
            for link in (raw if isinstance(raw, list) else [])
            if isinstance(link, Mapping)
        }
        if (baseline_source, ANIMESHARING_URL) not in urls:
            problems.append(
                f"link sites: {kind} into {baseline.name}: links are {sorted(urls)}"
            )
        back = there.path / "back-backup.json"
        back_sync = there.path / "back-sync.json"
        _ = probe(baseline, there, "export", str(back), str(back_sync))
        for back_kind, back_path, home in (
            ("backup", back, new_home(scratch, f"link-sites-back-{kind}")),
            ("sync", back_sync, here),
        ):
            try:
                _ = probe(current, home, "import", str(back_path), "--mode", back_kind)
                game = _link_sites_game(probe_json(current, home, "dump"))
            except (RuntimeError, CheckFailed) as exc:
                problems.append(f"link sites: {kind} back as {back_kind}: {exc}")
                continue
            if game is None or _links(game) != _links(original):
                problems.append(
                    f"link sites: {kind} back as {back_kind}: links are "
                    + f"{game and _links(game)}"
                )
    return problems


# Fixture games of `probe.py seed --library-features` and their columns.
FEATURE_TITLES = (
    "Compat Series Part One",
    "Compat Series Part Two",
    "Compat Launch Commands",
    "Compat RPG Maker 2003",
    "Compat RPG Maker MV",
)
FEATURE_COLUMNS = (
    "series",
    "series_order",
    "pre_launch_command",
    "post_exit_command",
    "easyrpg_mode",
    "runner_scripts",
    "nwjs_version",
    "launch_mode",
)
# Keys a sync file must never hold (launch settings are not synced).
NEVER_SYNCED = frozenset(
    {
        "pre_launch_command",
        "post_exit_command",
        "launch_commands_review",
        "runner_scripts",
        "nwjs_version",
    }
)
# Settings of `probe.py seed --library-features` that must stay.
FEATURE_SETTINGS = {
    "pre_launch_command": "notify-send before",
    "post_exit_command": "notify-send after",
    "rpgmaker_runner_scripts": "none",
}


def _feature_values(dump: object) -> dict[str, dict[str, object]]:
    """Feature columns of the fixture games, by title; fails on duplicates."""
    games = [g for g in _games(dump) if g.get("title") in FEATURE_TITLES]
    by_title = _by(games, "title")
    return {
        title: {col: game[col] for col in FEATURE_COLUMNS if col in game}
        for title, game in by_title.items()
    }


def _keys_in(data: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(data, Mapping):
        for key, value in data.items():
            keys.add(str(key))
            keys |= _keys_in(value)
    elif isinstance(data, list):
        for item in data:
            keys |= _keys_in(item)
    return keys


def _feature_problems(
    name: str, want: Mapping[str, Mapping[str, object]], dump: object
) -> list[str]:
    problems: list[str] = []
    try:
        got = _feature_values(dump)
    except CheckFailed as exc:
        return [f"{name}: {exc}"]
    for title, values in want.items():
        game = got.get(title)
        if game is None:
            problems.append(f"{name}: {title!r} is missing")
            continue
        for column, value in values.items():
            if game.get(column) != value:
                problems.append(
                    f"{name}: {title}: {column} {game.get(column)!r}, expected {value!r}"
                )
    if isinstance(dump, Mapping):
        settings = dump.get("settings")
        if isinstance(settings, Mapping) and "pre_launch_command" in want.get(
            "Compat Launch Commands", {}
        ):
            for key, value in FEATURE_SETTINGS.items():
                if settings.get(key) != value:
                    problems.append(f"{name}: setting {key} is {settings.get(key)!r}")
    return problems


def check_library_features(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    here = new_home(scratch, "features")
    _ = probe(current, here, "seed", "--library-features")
    original = _feature_values(probe_json(current, here, "dump"))
    if set(original) != set(FEATURE_TITLES):
        return [f"library features: seeded games are {sorted(original)}"]
    problems: list[str] = []
    backup = here.path / "features-backup.json"
    sync = here.path / "features-sync.json"
    _ = probe(current, here, "export", str(backup), str(sync))
    leaked = _keys_in(json.loads(sync.read_text(encoding="utf-8"))) & NEVER_SYNCED
    if leaked:
        problems.append(f"library features: the sync file holds {sorted(leaked)}")
    if "launch_commands_review" in _keys_in(
        json.loads(backup.read_text(encoding="utf-8"))
    ):
        problems.append("library features: the backup holds launch_commands_review")

    # The baseline imports the files, writes its own, and this tree reads them
    # back into the library that made them: every value stays, no duplicate.
    for kind, path in (("backup", backup), ("sync", sync)):
        there = new_home(scratch, f"features-{kind}")
        try:
            _ = probe(baseline, there, "import", str(path), "--mode", kind)
            old_titles = {
                str(g.get("title")) for g in _games(probe_json(baseline, there, "dump"))
            }
        except (RuntimeError, CheckFailed) as exc:
            problems.append(f"library features: {kind} into {baseline.name}: {exc}")
            continue
        if not set(FEATURE_TITLES) <= old_titles:
            problems.append(
                f"library features: {kind} into {baseline.name}: games {sorted(old_titles)}"
            )
        # Baseline reads a preset with orGroups and shows group 1 intact.
        old_presets = probe_json(baseline, there, "presets")
        up_next = (
            next(
                (
                    entry
                    for entry in old_presets
                    if isinstance(entry, Mapping)
                    and entry.get("name") == "Compat Up Next"
                ),
                None,
            )
            if isinstance(old_presets, list)
            else None
        )
        if up_next is None:
            problems.append(
                f"library features: {kind} into {baseline.name}: Compat Up Next preset missing"
            )
        elif up_next.get("filterInstallState") != "installed" or up_next.get(
            "filterStatuses"
        ) != ["Plan to play"]:
            problems.append(
                f"library features: {kind} into {baseline.name}: Compat Up Next group 1 changed: {up_next!r}"
            )
        back = there.path / "back-backup.json"
        back_sync = there.path / "back-sync.json"
        _ = probe(baseline, there, "export", str(back), str(back_sync))
        back_path = back if kind == "backup" else back_sync
        try:
            _ = probe(current, here, "import", str(back_path), "--mode", kind)
            dump = probe_json(current, here, "dump")
        except (RuntimeError, CheckFailed) as exc:
            problems.append(f"library features: {kind} back: {exc}")
            continue
        problems += _feature_problems(f"library features: {kind} back", original, dump)
        reviews = [
            str(g.get("title"))
            for g in _games(dump)
            if g.get("launch_commands_review") not in (None, 0)
        ]
        if reviews:
            problems.append(
                f"library features: {kind} back marked {reviews} for review"
            )

    # Database downgrade: the baseline opens the database and edits a game.
    old = new_home(scratch, "features-downgrade")
    shutil.rmtree(old.data_dir)
    fresh = new_home(scratch, "features-fresh")
    _ = probe(current, fresh, "seed", "--library-features")
    _ = shutil.copytree(fresh.data_dir, old.data_dir)
    try:
        _ = probe(
            baseline,
            old,
            "edit",
            "--thread",
            "100104",
            "--title",
            "Compat RPG Maker 2003",
            "--finished",
            "0.9",
            "--latest",
            "1.1",
        )
        dump = probe_json(current, old, "dump")
    except (RuntimeError, CheckFailed) as exc:
        problems.append(f"library features: downgrade: {exc}")
    else:
        problems += _feature_problems("library features: downgrade", original, dump)

    problems += _feature_sync_problems(scratch, baseline, current, original)
    return problems


def _feature_sync_problems(
    scratch: Path,
    baseline: Tree,
    current: Tree,
    original: Mapping[str, Mapping[str, object]],
) -> list[str]:
    """A baseline device changes a play status; this tree keeps its series."""
    folder = scratch / "features-sync-folder"
    folder.mkdir(exist_ok=True)
    new = new_home(scratch, "features-sync-current")
    old = new_home(scratch, "features-sync-baseline")
    _ = probe(current, new, "seed", "--library-features")
    _ = probe(baseline, old, "dump", str(old.path / "init.json"))
    try:
        _sync(current, new, folder)
        _sync(baseline, old, folder)
        _ = probe(
            baseline,
            old,
            "edit",
            "--thread",
            "100101",
            "--title",
            "Compat Series Part One",
            "--finished",
            "1.0",
            "--latest",
            "1.0",
            "--play-status",
            "Completed",
        )
        _sync(baseline, old, folder)
        _sync(current, new, folder)
        _sync(baseline, old, folder)
        dump = probe_json(current, new, "dump")
    except (CheckFailed, RuntimeError) as exc:
        return [f"library features: mixed sync: {exc}"]
    problems = _feature_problems("library features: mixed sync", original, dump)
    part_one = _by(_games(dump), "title").get("Compat Series Part One") or {}
    if part_one.get("play_status") != "Completed":
        problems.append(
            "library features: mixed sync: the play status change did not arrive: "
            + repr(part_one.get("play_status"))
        )
    return problems


CATALOG_BUILT_AT = "2026-12-10T00:00:00Z"
_NEW_CATALOG_TABLES = ("steam_apps", "itch_games", "animesharing_threads")


def _fixture_catalog(path: Path, *, new_sites: bool) -> None:
    """A catalog built by this tree's builder from fixed rows of the five
    sites; with `new_sites` also Steam apps, itch.io games, Anime-Sharing
    threads, their groups and links, VNDB status and their tag map rows.
    Without them it has the tables and columns of an older builder."""
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from catalog_server.groups import rebuild_groups
    from catalog_server.links import rebuild_links
    from catalog_server.store import CatalogStore
    from catalog_server.tag_map import publish_tag_map
    from catalog_server.store import StateStore
    from core.catalog_format import META_BUILT_AT

    work = path.with_name(path.name + ".work")
    catalog = CatalogStore(str(work))
    state = StateStore(str(path.with_name(path.name + ".state")))
    now = CATALOG_BUILT_AT
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [
            {"thread_id": 1, "title": "Compat F95 Game", "url": "f", "ts": 1},
            {"thread_id": 2, "title": "Compat F95 Steam Game", "url": "f", "ts": 2},
        ],
        now,
    )
    _ = catalog.upsert_f95_details(
        1,
        1,
        now,
        {
            "status": "ok",
            "external_ids": {
                "dlsite": [{"id": "RJ01000001", "url": "d"}],
                "itch": [{"id": "studio/compat", "url": "i"}],
            },
        },
    )
    _ = catalog.upsert_f95_details(
        2,
        2,
        now,
        {"status": "ok", "external_ids": {"steam": [{"id": "339800", "url": "s"}]}},
    )
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {"product_id": code, "title": code, "url": "d", "site": "maniax"}
            for code in ("RJ01000001", "RJ01000002")
        ],
        now,
    )
    catalog.upsert(
        "vndb_vns",
        "vn_id",
        [
            {"vn_id": "v1", "title": "Compat Novel", "url": "v"},
            {"vn_id": "v2", "title": "Compat Cancelled Novel", "url": "v"},
        ],
        now,
    )
    catalog.upsert(
        "vndb_releases",
        "release_id",
        [
            {
                "release_id": "r1",
                "title": "r",
                "vn_ids": ["v1"],
                "dlsite_ids": ["RJ01000002"],
                "steam_ids": ["1145360"],
                "url": "r",
            }
        ],
        now,
    )
    catalog.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": 10,
                "title": "Compat Post",
                "raw_title": "Compat Post",
                "rj_codes": ["RJ01000002"],
                "steam_ids": ["1145360"],
                "url": "p",
            }
        ],
        now,
    )
    if new_sites:
        catalog.upsert(
            "steam_apps",
            "app_id",
            [
                {
                    "app_id": app_id,
                    "title": f"Steam {app_id}",
                    "url": "s",
                    "tag_ids": [12095],
                }
                for app_id in (339800, 1145360, 42)
            ],
            now,
        )
        catalog.upsert(
            "itch_games",
            "id",
            [
                {
                    "id": "studio/compat",
                    "title": "Itch",
                    "url": "i",
                    "tag_slugs": ["romance"],
                    # Newer feed fields: an older app must read past them.
                    "platforms": ["windows", "linux"],
                    "updated_at": "2026-12-09T22:11:02Z",
                    "created_at": "2026-12-02T00:46:23Z",
                    # The revision the gallery package binds to (an opaque
                    # value; the builder writes a screenshot digest).
                    "asset_revision": GALLERY_REVISION,
                },
                {
                    "id": "other/game",
                    "title": "Itch 2",
                    "url": "i",
                    "tag_slugs": [],
                    "platforms": [],
                    "updated_at": None,
                    "created_at": None,
                    "asset_revision": None,
                },
            ],
            now,
        )
        catalog.upsert(
            "animesharing_threads",
            "thread_id",
            [
                {
                    "thread_id": 100,
                    "raw_title": "t",
                    "title": "Thread",
                    "dlsite_codes": ["RJ01000001"],
                    "fanza_codes": [],
                    "url": "a",
                },
                {
                    "thread_id": 101,
                    "raw_title": "t",
                    "title": "Thread 2",
                    "dlsite_codes": [],
                    "fanza_codes": ["d_123456"],
                    "url": "a",
                },
            ],
            now,
        )
        _ = catalog.conn.execute("UPDATE vndb_vns SET devstatus = 2 WHERE vn_id = 'v2'")
        catalog.conn.commit()
    _ = rebuild_links(catalog)
    _ = rebuild_groups(catalog)
    # Tests import this module, so the shared logger gets its level back.
    logger = logging.getLogger("catalog_server")
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        _ = publish_tag_map(catalog, state)
    finally:
        logger.setLevel(level)
    if not new_sites:
        with catalog.conn:
            for table in _NEW_CATALOG_TABLES:
                _ = catalog.conn.execute(f"DROP TABLE {table}")
            _ = catalog.conn.execute("ALTER TABLE vndb_vns DROP COLUMN devstatus")
            _ = catalog.conn.execute(
                "DELETE FROM tag_map WHERE site IN ('steam', 'itch')"
            )
    catalog.set_meta(META_BUILT_AT, CATALOG_BUILT_AT)
    _ = catalog.conn.execute("VACUUM INTO ?", (str(path),))
    catalog.close()
    state.close()


def _catalog_view(tree: Tree, scratch: Path, catalog: Path, name: str) -> object:
    home = new_home(scratch, name)
    _ = shutil.copyfile(catalog, home.data_dir / "catalog.db")
    return probe_json(tree, home, "catalog-view")


def check_catalog(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    """A baseline without the new sites shows the same Discover cards and
    catalog values whether a snapshot holds the Steam, itch.io and
    Anime-Sharing data or not. A baseline with them only has to read it."""
    old = scratch / "catalog-old.sqlite"
    new = scratch / "catalog-new.sqlite"
    _fixture_catalog(old, new_sites=False)
    _fixture_catalog(new, new_sites=True)
    problems: list[str] = []
    try:
        before = _catalog_view(baseline, scratch, old, "catalog-old")
        after = _catalog_view(baseline, scratch, new, "catalog-new")
    except RuntimeError as exc:
        return [f"catalog: {baseline.name} could not read the snapshot: {exc}"]
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        return ["catalog: the probe gave no catalog view"]
    parts = (
        () if _knows_new_sites(baseline) else ("cards", "entry_ids", "tags", "values")
    )
    for part in parts:
        if not _same(before.get(part), after.get(part)):
            problems.append(
                f"catalog: {baseline.name} {part} changed with the new sites: "
                + f"{json.dumps(before.get(part), ensure_ascii=False)[:600]} -> "
                + f"{json.dumps(after.get(part), ensure_ascii=False)[:600]}"
            )
    try:
        _ = _catalog_view(current, scratch, new, "catalog-current")
    except RuntimeError as exc:
        problems.append(f"catalog: this tree could not read the new snapshot: {exc}")
    return problems


class _DirStorage:
    """A bucket in a local folder, for the builder's `publish()`."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root

    def _path(self, key: str) -> Path:
        return self.root / key

    def put_file(
        self, key: str, path: str, content_type: str, cache_control: str
    ) -> None:
        self._path(key).parent.mkdir(parents=True, exist_ok=True)
        _ = shutil.copyfile(path, self._path(key))

    def put_bytes(
        self, key: str, data: bytes, content_type: str, cache_control: str
    ) -> None:
        self._path(key).parent.mkdir(parents=True, exist_ok=True)
        _ = self._path(key).write_bytes(data)

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_file()
            and path.relative_to(self.root).as_posix().startswith(prefix)
        )

    def delete(self, key: str) -> None:
        self._path(key).unlink()

    def get_bytes(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None


@dataclass
class _CatalogHome(Home):
    """A device whose catalog manifest is on the local test server."""

    manifest_url: str = ""

    def env(self) -> dict[str, str]:
        env = super().env()
        env["WLIB_CATALOG_MANIFEST_URL"] = self.manifest_url
        # Only the local test server is reachable; everything else still
        # goes to the dead proxy.
        env["no_proxy"] = env["NO_PROXY"] = "127.0.0.1"
        return env


GALLERY_REVISION = "compat-gallery-1"
GALLERY_URLS = (
    "https://img.itch.zone/compat/screenshot-1.png",
    "https://img.itch.zone/compat/screenshot-2.png",
)


@dataclass
class _PatchFixture:
    first_manifest: bytes
    second_manifest: bytes
    second_db_sha256: str
    snapshot_key: str
    patch_key: str


def _patch_fixture(
    scratch: Path, bucket: Path, *, gallery: bool = False
) -> _PatchFixture:
    """Publish two cores and a patch between them with this tree's builder.

    `gallery` also publishes an optional gallery package for the second core
    with two itch.io screenshots of `studio/compat`.
    """
    # Builder files of one fixture; a run may build several.
    scratch = Path(tempfile.mkdtemp(prefix="patch-fixture-", dir=scratch))
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from catalog_server.core_patch import build_core_patch, keep_base, load_base
    from catalog_server.publish import publish, published_core
    from catalog_server.snapshot import build_snapshot
    from catalog_server.store import CatalogStore
    from core.catalog_format import MANIFEST_KEY, SNAPSHOT_PREFIX

    source = scratch / "patch-catalog.sqlite"
    _fixture_catalog(source, new_sites=True)
    store = CatalogStore(str(source))
    out = scratch / "patch-out"
    work = scratch / "patch-work"
    storage = _DirStorage(bucket)
    sources = {"f95": {"count": 2, "updated_at": CATALOG_BUILT_AT}}
    try:
        first = build_snapshot(store, str(out), "2026-12-10T00:00:00Z", keep_raw=True)
        _ = publish(storage, first, sources)
        keep_base(
            str(work),
            first.raw_path,
            SNAPSHOT_PREFIX + first.name,
            first.sha256,
            first.db_sha256,
        )
        first_manifest = storage.get_bytes(MANIFEST_KEY) or b""
        store.upsert(
            "f95_threads",
            "thread_id",
            [{"thread_id": 3, "title": "Compat F95 Patched Game", "url": "f", "ts": 3}],
            "2026-12-10T06:00:00Z",
        )
        second = build_snapshot(store, str(out), "2026-12-10T06:00:00Z", keep_raw=True)
    finally:
        store.close()
    patch = build_core_patch(
        load_base(str(work)),
        published_core(storage),
        target_path=second.raw_path,
        target_core_sha256=second.sha256,
        target_sha256=second.db_sha256,
        full_size=second.size,
        out_dir=str(scratch / "patch-files"),
    )
    if patch is None:
        raise CheckFailed("catalog patch: the builder made no patch for the fixture")
    packages = []
    if gallery:
        from catalog_server.packages import GalleryListing, build_gallery_package

        package = build_gallery_package(
            [
                GalleryListing(
                    "itch",
                    "studio/compat",
                    GALLERY_REVISION,
                    GALLERY_URLS,
                )
            ],
            str(scratch / "package-files"),
        )
        if package is None:
            raise CheckFailed("catalog delivery: the builder made no gallery package")
        packages.append(package)
    manifest = publish(storage, second, sources, packages=packages, core_patch=patch)
    patches = cast(list[dict[str, object]], manifest.get("core_patches") or [])
    if not patches:
        raise CheckFailed("catalog patch: the manifest does not advertise the patch")
    return _PatchFixture(
        first_manifest,
        storage.get_bytes(MANIFEST_KEY) or b"",
        second.db_sha256,
        SNAPSHOT_PREFIX + second.name,
        str(patches[0]["path"]),
    )


def _installed(home: Home) -> tuple[str, Mapping[str, object]]:
    import hashlib

    data = (home.data_dir / "catalog.db").read_bytes()
    sidecar = json.loads((home.data_dir / "catalog.json").read_text(encoding="utf-8"))
    return hashlib.sha256(data).hexdigest(), cast(Mapping[str, object], sidecar)


# The first release that installs a core patch. Older ones ignore it and take
# the full snapshot.
CORE_PATCHES_SINCE = "v2.0.0"
# The first release that dates a finished game itself, knows "Catalog only" and
# opens the library in a chosen data folder.
RELEASE_2_1 = "v2.1.0"


def check_catalog_patch(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    """Baseline and this tree install the same core from a manifest with a
    core patch; this tree recovers from a damaged or missing patch."""
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    bucket = scratch / "patch-bucket"
    bucket.mkdir()
    fixture = _patch_fixture(scratch, bucket)
    manifest_file = bucket / "v1" / "manifest.json"
    patch_file = bucket / fixture.patch_key
    patch_bytes = patch_file.read_bytes()
    requests: list[str] = []

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            requests.append(self.path)
            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(bucket))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1/manifest.json"
    problems: list[str] = []

    def update(
        tree: Tree, name: str, second: bytes
    ) -> tuple[list[str], str, Mapping[str, object]]:
        base = new_home(scratch, name)
        home = _CatalogHome(base.path, url)
        _ = manifest_file.write_bytes(fixture.first_manifest)
        first = cast(Mapping[str, object], probe_json(tree, home, "catalog-install"))
        if cast(Mapping[str, object], first.get("check")).get("updated") is not True:
            raise CheckFailed(
                f"catalog patch: {tree.name} did not install the first core: {first}"
            )
        requests.clear()
        _ = manifest_file.write_bytes(second)
        result = cast(Mapping[str, object], probe_json(tree, home, "catalog-install"))
        if cast(Mapping[str, object], result.get("check")).get("updated") is not True:
            raise CheckFailed(f"catalog patch: {tree.name} did not update: {result}")
        digest, sidecar = _installed(home)
        return list(requests), digest, sidecar

    plain = json.loads(fixture.second_manifest)
    _ = plain.pop("core_patches", None)
    without_patch = json.dumps(plain, indent=2).encode()
    full = ["/v1/manifest.json", "/" + fixture.snapshot_key]
    patched = ["/v1/manifest.json", "/" + fixture.patch_key]
    reads_patches = release_at_least(baseline.name, CORE_PATCHES_SINCE)
    try:
        for label, manifest, want in (
            ("with", fixture.second_manifest, patched if reads_patches else full),
            ("without", without_patch, full),
        ):
            seen, digest, _ = update(baseline, f"patch-baseline-{label}", manifest)
            if seen != want or digest != fixture.second_db_sha256:
                problems.append(
                    f"catalog patch: {baseline.name} {label} the patch requested {seen}, "
                    + f"not {want}, and installed {digest[:12]}"
                )
        seen, digest, sidecar = update(
            current, "patch-current", fixture.second_manifest
        )
        delivery = cast(Mapping[str, object], sidecar.get("last_delivery") or {})
        if (
            seen != ["/v1/manifest.json", "/" + fixture.patch_key]
            or digest != fixture.second_db_sha256
            or delivery.get("method") != "patch"
        ):
            problems.append(
                f"catalog patch: this tree requested {seen}, delivery {dict(delivery)}"
            )
        damaged = bytearray(patch_bytes)
        damaged[len(damaged) // 2] ^= 0xFF
        for label, data in (("damaged", bytes(damaged)), ("missing", None)):
            if data is None:
                patch_file.unlink()
            else:
                _ = patch_file.write_bytes(data)
            seen, digest, sidecar = update(
                current, f"patch-{label}", fixture.second_manifest
            )
            delivery = cast(Mapping[str, object], sidecar.get("last_delivery") or {})
            if (
                seen
                != [
                    "/v1/manifest.json",
                    "/" + fixture.patch_key,
                    "/" + fixture.snapshot_key,
                ]
                or digest != fixture.second_db_sha256
                or delivery.get("method") != "full"
            ):
                problems.append(
                    f"catalog patch: a {label} patch requested {seen}, delivery {dict(delivery)}"
                )
            _ = patch_file.write_bytes(patch_bytes)
    finally:
        server.shutdown()
        server.server_close()
    return problems


VIEW_PARTS = ("cards", "entry_ids", "tags", "values", "indexes")
PATCHED_TITLE = "Compat F95 Patched Game"


def check_catalog_delivery(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    """Core-only, enriched, stale and corrupt publications and an interrupted
    patch (verify-multisource-metadata-integration).

    Every device ends on the same core bytes. The baseline never asks for
    optional data and finds the patched game in Discover. This tree asks for
    the gallery package only while optional data is on, never for a package
    built for another core or a patch whose base it lacks, rejects a damaged
    package without touching the core, falls back to the full snapshot once
    when a patch download breaks off, and shows the same Discover cards,
    identities, tags, catalog values and indexes in every case.
    """
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

    bucket = scratch / "delivery-bucket"
    bucket.mkdir()
    fixture = _patch_fixture(scratch, bucket, gallery=True)
    manifest_file = bucket / "v1" / "manifest.json"
    enriched = cast(dict[str, object], json.loads(fixture.second_manifest))
    descriptors = cast(list[dict[str, object]], enriched.get("packages") or [])
    if len(descriptors) != 1:
        return [f"catalog delivery: the manifest advertises {descriptors}"]
    package_key = str(descriptors[0]["path"])
    package_file = bucket / package_key
    package_bytes = package_file.read_bytes()
    requests: list[str] = []
    interrupt: dict[str, bool] = {"patch": False}

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            requests.append(self.path)
            if interrupt["patch"] and self.path == "/" + fixture.patch_key:
                # Half the body, then the connection drops.
                data = (bucket / fixture.patch_key).read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                _ = self.wfile.write(data[: len(data) // 2])
                self.wfile.flush()
                self.close_connection = True
                return
            super().do_GET()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(bucket))
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1/manifest.json"
    problems: list[str] = []

    def install(
        tree: Tree,
        name: str,
        second: bytes,
        *,
        optional: bool = False,
        first: bool = True,
    ) -> tuple[list[str], Home, Mapping[str, object]]:
        home = _CatalogHome(new_home(scratch, name).path, url)
        args = ("--optional",) if optional else ()
        if first:
            _ = manifest_file.write_bytes(fixture.first_manifest)
            _ = probe_json(tree, home, "catalog-install", *args)
        requests.clear()
        _ = manifest_file.write_bytes(second)
        result = cast(
            Mapping[str, object], probe_json(tree, home, "catalog-install", *args)
        )
        digest, _sidecar = _installed(home)
        if digest != fixture.second_db_sha256:
            problems.append(
                f"catalog delivery: {name} installed {digest[:12]}, not the second core"
            )
        return list(requests), home, result

    def view(tree: Tree, home: Home) -> Mapping[str, object]:
        return cast(Mapping[str, object], probe_json(tree, home, "catalog-view"))

    def same_view(
        name: str, want: Mapping[str, object], got: Mapping[str, object]
    ) -> None:
        for part in VIEW_PARTS:
            if want.get(part) != got.get(part):
                problems.append(f"catalog delivery: {name}: {part} differs")

    def gallery_urls(result: Mapping[str, object]) -> list[str]:
        refs = cast(
            Mapping[str, list[Mapping[str, object]]], result.get("gallery") or {}
        )
        return [str(ref.get("url")) for ref in refs.get("studio/compat", [])]

    patch_path = "/" + fixture.patch_key
    snapshot_path = "/" + fixture.snapshot_key
    package_path = "/" + package_key
    try:
        # The baseline: enriched publication, core only, legacy lookups work.
        seen, home, _ = install(baseline, "delivery-baseline", fixture.second_manifest)
        reads_patches = release_at_least(baseline.name, CORE_PATCHES_SINCE)
        if package_path in seen or (patch_path in seen) != reads_patches:
            problems.append(f"catalog delivery: {baseline.name} requested {seen}")
        titles = {
            str(card.get("title"))
            for card in cast(list[Mapping[str, object]], view(baseline, home)["cards"])
        }
        if PATCHED_TITLE not in titles:
            problems.append(
                f"catalog delivery: {baseline.name} Discover lacks {PATCHED_TITLE!r}"
            )

        # This tree with optional data off: core patch only.
        seen, home, result = install(current, "delivery-core", fixture.second_manifest)
        if seen != ["/v1/manifest.json", patch_path]:
            problems.append(f"catalog delivery: core only requested {seen}")
        reference = view(current, home)

        # Optional data on: the gallery package arrives for this core.
        seen, home, result = install(
            current, "delivery-enriched", fixture.second_manifest, optional=True
        )
        if package_path not in seen:
            problems.append(f"catalog delivery: enriched requested {seen}")
        if gallery_urls(result) != list(GALLERY_URLS):
            problems.append(
                f"catalog delivery: enriched gallery {result.get('gallery')}"
            )
        same_view("enriched", reference, view(current, home))
        removed = cast(
            Mapping[str, object], probe_json(current, home, "catalog-remove-packages")
        )
        if removed.get("packages") or removed.get("files") or removed.get("gallery"):
            problems.append(f"catalog delivery: package removal left {removed}")
        if _installed(home)[0] != fixture.second_db_sha256:
            problems.append("catalog delivery: package removal changed the core")
        same_view("after package removal", reference, view(current, home))

        # A package built for another core is never requested or used.
        stale = json.loads(fixture.second_manifest)
        stale["packages"][0]["core_sha256"] = "0" * 64
        seen, home, result = install(
            current, "delivery-stale", json.dumps(stale).encode(), optional=True
        )
        if package_path in seen or result.get("packages") or gallery_urls(result):
            problems.append(
                f"catalog delivery: a stale package was used: {seen} {result.get('packages')}"
            )
        same_view("stale package", reference, view(current, home))

        # A damaged package is rejected; the core stays.
        damaged = bytearray(package_bytes)
        damaged[len(damaged) // 2] ^= 0xFF
        _ = package_file.write_bytes(bytes(damaged))
        seen, home, result = install(
            current, "delivery-corrupt", fixture.second_manifest, optional=True
        )
        _ = package_file.write_bytes(package_bytes)
        if result.get("packages") or gallery_urls(result):
            problems.append(
                f"catalog delivery: a damaged package was activated: {result.get('packages')}"
            )
        same_view("damaged package", reference, view(current, home))

        # The patch download breaks off: one full snapshot, same core.
        interrupt["patch"] = True
        try:
            seen, home, _ = install(
                current, "delivery-interrupted", fixture.second_manifest
            )
        finally:
            interrupt["patch"] = False
        if seen != ["/v1/manifest.json", patch_path, snapshot_path]:
            problems.append(f"catalog delivery: an interrupted patch requested {seen}")
        delivery = cast(
            Mapping[str, object], _installed(home)[1].get("last_delivery") or {}
        )
        if delivery.get("method") != "full":
            problems.append(f"catalog delivery: interrupted delivery {dict(delivery)}")
        same_view("interrupted patch", reference, view(current, home))

        # No base: a new device never asks for the patch.
        seen, home, _ = install(
            current, "delivery-new-device", fixture.second_manifest, first=False
        )
        if seen != ["/v1/manifest.json", snapshot_path]:
            problems.append(f"catalog delivery: a new device requested {seen}")
        same_view("new device", reference, view(current, home))
    except (CheckFailed, RuntimeError) as exc:
        problems.append(f"catalog delivery: {exc}")
    finally:
        server.shutdown()
        server.server_close()
    return problems


def _probe_constants() -> Mapping[str, object]:
    """The source-rich fixture constants of `tests/compat/probe.py`."""
    namespace: dict[str, object] = {"__name__": "compat_probe_constants"}
    source = PROBE.read_text(encoding="utf-8").split("\ndef main(", 1)[0]
    exec(compile(source, str(PROBE), "exec"), namespace)  # noqa: S102
    return namespace


_PROBE = _probe_constants()
RICH_COLUMNS = tuple(cast(Sequence[str], _PROBE["RICH_COLUMNS"]))
RICH_TITLES = tuple(
    str(game["title"])
    for game in cast(Sequence[Mapping[str, object]], _PROBE["SOURCE_RICH_GAMES"])
)
RICH_SETTINGS = (
    "metadata_field_order",
    "game_tracking_policy",
    "download_policy",
    "discover_hidden",
    "discover_saved_searches",
    "discover_taste",
    "discover_seen_until",
    "stats_enabled",
)
KEPT_TITLE = str(_PROBE["KEPT_TITLE"])
KEPT_UID = str(_PROBE["KEPT_UID"])
FORGOTTEN_UID = str(_PROBE["FORGOTTEN_UID"])
RICH_GAME = "Compat Rich Choices"
RICH_THREAD = "100201"
ACCOUNT_MARKER = str(_PROBE["ACCOUNT_MARKER"])
SEEDED_ACCOUNT = {"settings": ["dlsite_session", "pixeldrain_api_key"], "purchases": 1}
NO_ACCOUNT = {"settings": [], "purchases": 0}


def _decoded(raw: object) -> object:
    """A stored value in comparable form; blank stays apart from `{}`."""
    if isinstance(raw, str) and raw.strip()[:1] in ("{", "["):
        try:
            return cast(object, json.loads(raw))
        except ValueError:
            return raw
    return raw


def _rich_state(dump: object) -> dict[str, object]:
    """Rich columns per game and the rich settings; fails on a duplicate title."""
    games = _by([g for g in _games(dump) if g.get("title") in RICH_TITLES], "title")
    settings = dump.get("settings") if isinstance(dump, Mapping) else None
    settings = settings if isinstance(settings, Mapping) else {}
    return {
        "games": {
            title: {
                col: _decoded(game.get(col)) for col in (*RICH_COLUMNS, "completed_at")
            }
            for title, game in games.items()
        },
        # The kept play history of removed games and the forgotten identities.
        "play_history": dump.get("play_history") if isinstance(dump, Mapping) else None,
        "settings": {key: _decoded(settings.get(key)) for key in RICH_SETTINGS},
    }


def _rich_problems(
    name: str,
    want: Mapping[str, object],
    dump: object,
    *,
    play_status: str = "",
    finished_at: str | None = None,
) -> list[str]:
    """What differs from `want`. `finished_at` is the date that the older device
    gave the rich game; None when it does not know the date, so ours stays."""
    try:
        got = _rich_state(dump)
    except CheckFailed as exc:
        return [f"{name}: {exc}"]
    problems: list[str] = []
    want_games = cast(Mapping[str, Mapping[str, object]], want["games"])
    got_games = cast(Mapping[str, Mapping[str, object]], got["games"])
    for title, columns in want_games.items():
        game = got_games.get(title)
        if game is None:
            problems.append(f"{name}: {title!r} is missing")
            continue
        for column, wanted in columns.items():
            value = wanted
            if (
                column == "completed_at"
                and title == RICH_GAME
                and finished_at is not None
            ):
                value = finished_at
            if game.get(column) != value:
                problems.append(
                    f"{name}: {title}: {column} {game.get(column)!r}, expected {value!r}"
                )
    if got["settings"] != want["settings"]:
        problems.append(
            f"{name}: settings {got['settings']!r}, expected {want['settings']!r}"
        )
    if got["play_history"] != want["play_history"]:
        problems.append(
            f"{name}: play history {got['play_history']!r}, "
            + f"expected {want['play_history']!r}"
        )
    if play_status:
        game = _by(_games(dump), "title").get(RICH_GAME) or {}
        if game.get("play_status") != play_status:
            problems.append(
                f"{name}: the older device's play status did not arrive: "
                + repr(game.get("play_status"))
            )
    return problems


def _account_problems(name: str, tree: Tree, home: Home, want: object) -> list[str]:
    state = probe_json(tree, home, "account")
    if state != want:
        return [f"{name}: account data on {tree.name} is {state!r}, expected {want!r}"]
    return []


def _baseline_edit(baseline: Tree, home: Home) -> str | None:
    """The older device marks the rich game completed (a legacy-only edit).

    Returns the date it gave the game, None from a release without that date.
    """
    _ = probe(
        baseline,
        home,
        "edit",
        "--thread",
        RICH_THREAD,
        "--title",
        RICH_GAME,
        "--finished",
        "1.1",
        "--latest",
        "1.1",
        "--play-status",
        "Completed",
    )
    if not release_at_least(baseline.name, RELEASE_2_1):
        return None
    game = _by(_games(probe_json(baseline, home, "dump")), "title").get(RICH_GAME)
    finished_at = str((game or {}).get("completed_at") or "")
    if not finished_at:
        raise CheckFailed(f"{baseline.name} gave the finished game no date")
    return finished_at


def check_source_rich(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    """Source-rich library across versions (verify-multisource-metadata-integration).

    Every per-game preference column of the multisource milestone, protected
    blanks, two DLsite editions, an offline local game and device-local
    account data: the baseline reads new files, an older device's legacy edit
    comes back without losing a newer choice (backup, sync file, database
    downgrade and re-upgrade, mixed folder sync), every latest site stays one
    the baseline knows, and account data never leaves its device.
    """
    here = new_home(scratch, "rich")
    _ = probe(current, here, "seed", "--source-rich")
    original = _rich_state(probe_json(current, here, "dump"))
    if set(cast(Mapping[str, object], original["games"])) != set(RICH_TITLES):
        return [f"source rich: seeded games are {sorted(original['games'])}"]
    problems = _account_problems("source rich: seed", current, here, SEEDED_ACCOUNT)
    if KEPT_TITLE not in str(original["play_history"]):
        problems.append("source rich: the seed holds no kept play history")
    backup = here.path / "rich-backup.json"
    sync = here.path / "rich-sync.json"
    _ = probe(current, here, "export", str(backup), str(sync))
    for path in (backup, sync):
        if ACCOUNT_MARKER in path.read_text(encoding="utf-8"):
            problems.append(f"source rich: {path.name} holds device-local account data")
        general = json.loads(path.read_text(encoding="utf-8"))["settings"]["general"]
        if "Compat Hidden Studio" not in str(general.get("discover_hidden")):
            problems.append(f"source rich: {path.name} lacks the Hidden list")
        if "Compat Saved Search" not in str(general.get("discover_saved_searches")):
            problems.append(f"source rich: {path.name} lacks the saved searches")
        if "compat boosted tag" not in str(general.get("discover_taste")):
            problems.append(f"source rich: {path.name} lacks the taste choices")
        if general.get("discover_seen_until") != "2026-12-20T06:00:22Z":
            problems.append(f"source rich: {path.name} lacks the seen date")
        history = json.loads(path.read_text(encoding="utf-8")).get("play_history") or {}
        for section, uid in (
            ("removed_games", KEPT_UID),
            ("forgotten", FORGOTTEN_UID),
        ):
            if [item["uid"] for item in history.get(section) or []] != [uid]:
                problems.append(f"source rich: {path.name} lacks {section}")
    problems += [
        f"source rich: {problem}"
        for problem in _latest_site_problems(scratch, baseline, (backup, sync))
    ]
    fields = [
        *_field_names(baseline, new_home(scratch, "rich-fields"), ("metadata",)),
        "links",
    ]
    new_games = _games(probe_json(current, here, "dump"))

    # New files into the baseline, its legacy edit back into this library.
    for kind, path in (("backup", backup), ("sync", sync)):
        there = new_home(scratch, f"rich-{kind}")
        try:
            _ = probe(baseline, there, "import", str(path), "--mode", kind)
            old_games = _games(probe_json(baseline, there, "dump"))
            if KEPT_TITLE in {str(game.get("title")) for game in old_games}:
                problems.append(
                    f"source rich: {kind} into {baseline.name}: a removed game is back"
                )
            problems += _compare(
                f"source rich: {kind} into {baseline.name}",
                [g for g in new_games if g.get("title") in RICH_TITLES],
                [g for g in old_games if g.get("title") in RICH_TITLES],
                fields,
            )
            problems += _account_problems(
                f"source rich: {kind} into {baseline.name}", baseline, there, NO_ACCOUNT
            )
            finished_at = _baseline_edit(baseline, there)
            back, back_sync = there.path / "back.json", there.path / "back-sync.json"
            _ = probe(baseline, there, "export", str(back), str(back_sync))
            back_home = new_home(scratch, f"rich-{kind}-back")
            _ = shutil.copytree(here.data_dir, back_home.data_dir, dirs_exist_ok=True)
            _ = probe(
                current,
                back_home,
                "import",
                str(back if kind == "backup" else back_sync),
                "--mode",
                kind,
            )
            dump = probe_json(current, back_home, "dump")
        except (RuntimeError, CheckFailed) as exc:
            problems.append(f"source rich: {kind} round trip: {exc}")
            continue
        problems += _rich_problems(
            f"source rich: {kind} back",
            original,
            dump,
            play_status="Completed",
            finished_at=finished_at,
        )
        problems += _account_problems(
            f"source rich: {kind} back", current, back_home, SEEDED_ACCOUNT
        )

    # Old files: the baseline seeds the legacy part of the same library; this
    # tree imports them into an empty library with the same legacy values.
    old = new_home(scratch, "rich-old")
    try:
        _ = probe(baseline, old, "seed", "--source-rich")
        old_backup, old_sync = old.path / "old.json", old.path / "old-sync.json"
        _ = probe(baseline, old, "export", str(old_backup), str(old_sync))
        old_games = _games(probe_json(baseline, old, "dump"))
        for kind, path in (("backup", old_backup), ("sync", old_sync)):
            fresh = new_home(scratch, f"rich-old-{kind}")
            _ = probe(current, fresh, "import", str(path), "--mode", kind)
            problems += _compare(
                f"source rich: {baseline.name} {kind} into {current.name}",
                [g for g in old_games if g.get("title") in RICH_TITLES],
                [
                    g
                    for g in _games(probe_json(current, fresh, "dump"))
                    if g.get("title") in RICH_TITLES
                ],
                fields,
            )
    except (RuntimeError, CheckFailed) as exc:
        problems.append(f"source rich: old files: {exc}")

    # Database downgrade and re-upgrade.
    down = new_home(scratch, "rich-downgrade")
    shutil.rmtree(down.data_dir)
    _ = shutil.copytree(here.data_dir, down.data_dir)
    # Two cycles: the second downgrade opens a database this tree upgraded again.
    for cycle in (1, 2):
        name = f"source rich: downgrade {cycle}"
        try:
            finished_at = _baseline_edit(baseline, down)
            dump = probe_json(current, down, "dump")
        except (RuntimeError, CheckFailed) as exc:
            problems.append(f"{name}: {exc}")
            break
        problems += _rich_problems(
            name, original, dump, play_status="Completed", finished_at=finished_at
        )
        problems += _account_problems(name, current, down, SEEDED_ACCOUNT)

    problems += _rich_sync_problems(scratch, baseline, current, original)
    return problems


def _rich_sync_problems(
    scratch: Path, baseline: Tree, current: Tree, original: Mapping[str, object]
) -> list[str]:
    """A baseline device edits a legacy field; the newer choices stay here."""
    folder = scratch / "rich-sync-folder"
    folder.mkdir(exist_ok=True)
    new = new_home(scratch, "rich-sync-current")
    old = new_home(scratch, "rich-sync-baseline")
    _ = probe(current, new, "seed", "--source-rich")
    _ = probe(baseline, old, "dump", str(old.path / "init.json"))
    try:
        _sync(current, new, folder)
        _sync(baseline, old, folder)
        finished_at = _baseline_edit(baseline, old)
        _sync(baseline, old, folder)
        _sync(current, new, folder)
        _sync(baseline, old, folder)
        dump = probe_json(current, new, "dump")
    except (CheckFailed, RuntimeError) as exc:
        return [f"source rich: mixed sync: {exc}"]
    problems = _rich_problems(
        "source rich: mixed sync",
        original,
        dump,
        play_status="Completed",
        finished_at=finished_at,
    )
    problems += _account_problems("source rich: mixed sync", baseline, old, NO_ACCOUNT)
    problems += _account_problems(
        "source rich: mixed sync", current, new, SEEDED_ACCOUNT
    )
    for path in folder.rglob("*"):
        if path.is_file() and ACCOUNT_MARKER.encode() in path.read_bytes():
            problems.append(f"source rich: mixed sync: {path.name} holds account data")
    return problems


GAME_VERSIONS_TITLE = str(_PROBE["GAME_VERSIONS_TITLE"])
GAME_VERSIONS_EVENTS = tuple(
    cast(Sequence[tuple[str, str, str]], _PROBE["GAME_VERSIONS_EVENTS"])
)


def _targets_by_label(state: object) -> dict[str, dict[str, object]]:
    if not isinstance(state, Mapping):
        raise CheckFailed("versions-state probe returned no object")
    raw = state.get("launch_targets")
    if not isinstance(raw, list):
        raise CheckFailed("versions-state probe returned no launch_targets")
    result: dict[str, dict[str, object]] = {}
    for item in raw:
        if isinstance(item, Mapping):
            label = str(item.get("label") or "")
            result[label] = dict(item)
    return result


def _event_tuples(state: object) -> list[tuple[str, str, str]]:
    if not isinstance(state, Mapping):
        return []
    raw = state.get("version_events")
    if not isinstance(raw, list):
        return []
    return [
        (
            str(item.get("version") or ""),
            str(item.get("kind") or ""),
            str(item.get("at") or ""),
        )
        for item in raw
        if isinstance(item, Mapping)
    ]


PART_LABEL = "Season 1"

# The own launch mode of the seeded default (None) and targets.
OWN_LAUNCH_MODES: Mapping[str | None, str] = {
    None: "wine_proton",
    "v0.8": "native",
    "JP 0.9": "auto",
    "Config": "",
}


def _set_launch_modes(home: Home) -> None:
    with contextlib.closing(sqlite3.connect(home.data_dir / "wlib.db")) as conn, conn:
        _ = conn.execute(
            "UPDATE games SET default_launch_mode = ? WHERE title = ?",
            (OWN_LAUNCH_MODES[None], GAME_VERSIONS_TITLE),
        )
        for label, mode in OWN_LAUNCH_MODES.items():
            if label is not None:
                _ = conn.execute(
                    "UPDATE game_launch_targets SET launch_mode = ? WHERE label = ?",
                    (mode, label),
                )


def _launch_mode_problems(what: str, home: Home, labels: Sequence[str]) -> list[str]:
    """The default and the targets `labels` still have their own launch mode."""
    with contextlib.closing(sqlite3.connect(home.data_dir / "wlib.db")) as conn:
        found: dict[str | None, object] = dict(
            conn.execute("SELECT label, launch_mode FROM game_launch_targets")
        )
        row = conn.execute(
            "SELECT default_launch_mode FROM games WHERE title = ?",
            (GAME_VERSIONS_TITLE,),
        ).fetchone()
    found[None] = row[0] if row is not None else None
    return [
        f"launch modes: {what}: {label or 'default'} has {found.get(label)!r}, "
        + f"expected {OWN_LAUNCH_MODES[label]!r}"
        for label in (None, *labels)
        if found.get(label) != OWN_LAUNCH_MODES[label]
    ]


def _add_part(home: Home) -> str:
    """Add a part and an older default part to the seeded game; returns the marker."""
    db_path = home.data_dir / "wlib.db"
    with contextlib.closing(sqlite3.connect(db_path)) as conn, conn:
        game_id, exe_path = conn.execute(
            "SELECT id, exe_path FROM games WHERE title = ?", (GAME_VERSIONS_TITLE,)
        ).fetchone()
        part_exe, part_root = conn.execute(
            "SELECT exe_path, install_root FROM game_launch_targets WHERE game_id = ? AND label = 'v0.8'",
            (game_id,),
        ).fetchone()
        marker = json.dumps({"exe_path": exe_path, "version": "0.7"})
        _ = conn.execute(
            "UPDATE games SET default_part = ? WHERE id = ?", (marker, game_id)
        )
        _ = conn.execute(
            "INSERT INTO game_launch_targets (game_id, label, exe_path, sort_order, version, install_root, version_kind) VALUES (?, ?, ?, 9, '', ?, 'part')",
            (game_id, PART_LABEL, part_exe, part_root),
        )
    return marker


def _part_problems(home: Home, marker: str) -> list[str]:
    """The part and the default's own version survive the older wLib."""
    with contextlib.closing(sqlite3.connect(home.data_dir / "wlib.db")) as conn:
        kind = conn.execute(
            "SELECT version_kind FROM game_launch_targets WHERE label = ?",
            (PART_LABEL,),
        ).fetchone()
        stored = conn.execute(
            "SELECT default_part FROM games WHERE title = ?", (GAME_VERSIONS_TITLE,)
        ).fetchone()
    problems: list[str] = []
    if kind != ("part",):
        problems.append(f"game parts: reopened part has kind {kind!r}")
    if stored != (marker,):
        problems.append(f"game parts: reopened default_part is {stored!r}")
    return problems


def check_game_versions(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    """Game versions across releases (verify-game-version-integration).

    Checks:
    1. Backup with version targets (both generated here and the committed
       fixture) imports into the baseline with each version target as an
       ordinary target keeping the same name and executable; exporting back
       into this tree keeps version data. Sync never carries launch targets
       or device-local version data.
    2. Downgrade and back: the baseline opens a database with default 0.9,
       kept "v0.8", installed "JP 0.9" and plain "Config", launches "v0.8"
       as an ordinary target, deletes "Config", and when this tree reopens
       the database, "v0.8" and "JP 0.9" keep their version, install folder
       and kind, along with version events and both settings. A part ("Season
       1") starts in the baseline and is still a part afterwards, and so is
       the default part's own version.
    The default and two targets have their own launch mode. The baseline
    imports the backup with them, and they are still there after its backup
    comes back and after the downgrade. No sync file holds them.
    """
    problems: list[str] = []
    here = new_home(scratch, "versions-current")
    folders_root = scratch / "versions-folders"
    _ = probe(
        current,
        here,
        "seed",
        "--game-versions",
        "--versions-root",
        str(folders_root),
    )
    _set_launch_modes(here)
    original_state = probe_json(current, here, "versions-state")
    original_targets = _targets_by_label(original_state)
    if set(original_targets) != {"v0.8", "JP 0.9", "Config"}:
        return [f"game versions: seeded targets {sorted(original_targets)}"]
    if _event_tuples(original_state) != list(GAME_VERSIONS_EVENTS):
        problems.append("game versions: seeded version events did not match")

    backup = here.path / "versions-backup.json"
    sync = here.path / "versions-sync.json"
    _ = probe(current, here, "export", str(backup), str(sync))
    for path in (backup, sync):
        text = path.read_text(encoding="utf-8")
        if "previous_versions_keep" in text:
            problems.append(f"game versions: {path.name} holds previous_versions_keep")
        if "game_version_events" in text or "version_events" in text:
            problems.append(f"game versions: {path.name} holds version events")
    backup_data = json.loads(backup.read_text(encoding="utf-8"))
    sync_data = json.loads(sync.read_text(encoding="utf-8"))
    for label, data in (("backup", backup_data), ("sync", sync_data)):
        general = (data.get("settings") or {}).get("general") or {}
        if general.get("backup_saves_on_version_switch") != "false":
            problems.append(
                f"game versions: {label} missing backup_saves_on_version_switch='false'"
            )
    if any("launch_targets" in g for g in sync_data.get("games") or []):
        problems.append("game versions: sync file carries launch_targets")
    if '"default_launch_mode": "wine_proton"' not in backup.read_text(encoding="utf-8"):
        problems.append("launch modes: the backup has no default_launch_mode")
    for game in sync_data.get("games") or []:
        if "launch_mode" in json.dumps(game):
            problems.append("launch modes: the sync file carries a launch mode")
    exported_home = new_home(scratch, "versions-round-trip")
    _ = probe(current, exported_home, "import", str(backup), "--mode", "backup")
    problems += _launch_mode_problems(
        "backup round trip", exported_home, ("v0.8", "JP 0.9", "Config")
    )

    # 1. Backup into the baseline: generated backup and committed fixture.
    backup_inputs: list[tuple[str, Path, Mapping[str, dict[str, object]] | None]] = [
        ("generated backup", backup, original_targets)
    ]
    committed = FIXTURES_DIR / "backup-game-versions.json"
    if committed.is_file():
        backup_inputs.append(("committed fixture", committed, None))
    else:
        problems.append(f"game versions: missing committed fixture {committed.name}")

    for label, path, expected_targets in backup_inputs:
        there = new_home(scratch, f"versions-baseline-{label.replace(' ', '-')}")
        try:
            _ = probe(baseline, there, "import", str(path), "--mode", "backup")
            state = probe_json(baseline, there, "versions-state")
            got_targets = _targets_by_label(state)
        except (RuntimeError, CheckFailed) as exc:
            problems.append(f"game versions: {label} into {baseline.name}: {exc}")
            continue
        if set(got_targets) != {"v0.8", "JP 0.9", "Config"}:
            problems.append(
                f"game versions: {label} into {baseline.name} targets {sorted(got_targets)}"
            )
            continue
        if expected_targets is not None:
            for name, want in expected_targets.items():
                got = got_targets[name]
                if got.get("exe_path") != want.get("exe_path"):
                    problems.append(
                        f"game versions: {label}: {name} exe_path "
                        + f"{got.get('exe_path')!r} != {want.get('exe_path')!r}"
                    )
            # Round trip back from baseline into current library keeps version fields.
            back = there.path / "back.json"
            back_sync = there.path / "back-sync.json"
            try:
                _ = probe(baseline, there, "export", str(back), str(back_sync))
                back_home = new_home(scratch, "versions-back")
                _ = shutil.copytree(
                    here.data_dir, back_home.data_dir, dirs_exist_ok=True
                )
                _ = probe(current, back_home, "import", str(back), "--mode", "backup")
                back_targets = _targets_by_label(
                    probe_json(current, back_home, "versions-state")
                )
                problems += _launch_mode_problems(
                    f"backup back from {baseline.name}",
                    back_home,
                    ("v0.8", "JP 0.9", "Config"),
                )
            except (RuntimeError, CheckFailed) as exc:
                problems.append(f"game versions: backup back into current: {exc}")
                continue
            for name in ("v0.8", "JP 0.9", "Config"):
                for col in ("exe_path", "version", "install_root", "version_kind"):
                    if back_targets.get(name, {}).get(col) != expected_targets[
                        name
                    ].get(col):
                        problems.append(
                            f"game versions: backup back: {name}.{col} "
                            + f"{back_targets.get(name, {}).get(col)!r} != "
                            + f"{expected_targets[name].get(col)!r}"
                        )

    # Sync file into baseline succeeds.
    sync_there = new_home(scratch, "versions-baseline-sync")
    try:
        _ = probe(baseline, sync_there, "import", str(sync), "--mode", "sync")
    except RuntimeError as exc:
        problems.append(f"game versions: sync into {baseline.name}: {exc}")

    # 2. Downgrade and back: baseline opens DB, launches "v0.8" as an ordinary
    #    target, deletes "Config", then current reopens the DB.
    down = new_home(scratch, "versions-downgrade")
    shutil.rmtree(down.data_dir)
    _ = shutil.copytree(here.data_dir, down.data_dir)
    part_marker = _add_part(down)
    try:
        base_state = probe_json(baseline, down, "versions-state")
        base_targets = _targets_by_label(base_state)
        if set(base_targets) != {"v0.8", "JP 0.9", "Config", PART_LABEL}:
            problems.append(
                f"game versions: downgrade: {baseline.name} sees {sorted(base_targets)}"
            )
        for target_label in ("v0.8", PART_LABEL):
            launched = probe_json(
                baseline,
                down,
                "launch-target",
                "--title",
                GAME_VERSIONS_TITLE,
                "--label",
                target_label,
            )
            if not isinstance(launched, Mapping) or not isinstance(
                launched.get("launch_result"), Mapping
            ):
                problems.append(
                    f"game versions: downgrade launch returned {launched!r}"
                )
            elif (
                cast(Mapping[str, object], launched["launch_result"]).get("success")
                is not True
            ):
                problems.append(
                    f"game versions: {baseline.name} failed to launch {target_label}: "
                    + repr(launched["launch_result"])
                )
        deleted = probe_json(
            baseline,
            down,
            "delete-target",
            "--title",
            GAME_VERSIONS_TITLE,
            "--label",
            "Config",
        )
        if (
            not isinstance(deleted, Mapping)
            or not isinstance(deleted.get("result"), Mapping)
            or cast(Mapping[str, object], deleted["result"]).get("success") is not True
        ):
            problems.append(
                f"game versions: downgrade delete Config failed: {deleted!r}"
            )
        reopened = probe_json(current, down, "versions-state")
    except (RuntimeError, CheckFailed) as exc:
        return [*problems, f"game versions: downgrade: {exc}"]

    problems.extend(_part_problems(down, part_marker))
    problems.extend(
        _launch_mode_problems("downgrade and back", down, ("v0.8", "JP 0.9"))
    )
    reopened_targets = _targets_by_label(reopened)
    if set(reopened_targets) != {"v0.8", "JP 0.9", PART_LABEL}:
        problems.append(
            f"game versions: reopened targets {sorted(reopened_targets)}, "
            + f"expected ['JP 0.9', '{PART_LABEL}', 'v0.8']"
        )
    else:
        for name in ("v0.8", "JP 0.9"):
            for col in ("exe_path", "version", "install_root", "version_kind"):
                if reopened_targets[name].get(col) != original_targets[name].get(col):
                    problems.append(
                        f"game versions: reopened {name}.{col} is "
                        + f"{reopened_targets[name].get(col)!r}, expected "
                        + f"{original_targets[name].get(col)!r}"
                    )
    if _event_tuples(reopened) != list(GAME_VERSIONS_EVENTS):
        problems.append("game versions: downgrade lost or changed version events")
    reopened_settings = (
        reopened.get("settings") if isinstance(reopened, Mapping) else {}
    )
    if reopened_settings != {
        "previous_versions_keep": "2",
        "backup_saves_on_version_switch": "false",
    }:
        problems.append(
            f"game versions: reopened settings {reopened_settings!r} changed"
        )
    if not (folders_root / "kept-0.8" / "kept-marker.txt").is_file():
        problems.append("game versions: kept version folder was lost")
    return problems


class _DefaultFolderHome(Home):
    """A device without WLIB_DATA_DIR: each tree finds its data folder itself."""

    @property
    @override
    def data_dir(self) -> Path:
        return self.path / "home" / ".local" / "share" / "wLib"

    @override
    def env(self) -> dict[str, str]:
        env = super().env()
        del env["WLIB_DATA_DIR"]
        _ = env.pop("WLIB_DEFAULT_DATA_DIR", None)
        env["LOCALAPPDATA"] = str(self.data_dir.parent)
        return env


def _folder_hashes(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def check_data_folder(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    source = _current_library(scratch, current)
    home = _DefaultFolderHome(new_home(scratch, "data-folder").path)
    home.data_dir.mkdir(parents=True)
    for tree in (baseline, current):
        # Without the override, so prove it again before anything is written.
        check_isolated(tree, home)
    shutil.rmtree(home.data_dir)
    home.data_dir.mkdir()
    chosen = home.path / "drive" / "wLib"
    _ = shutil.copytree(source.data_dir, chosen)
    choice = home.data_dir / "data-location.json"
    _ = choice.write_text(
        json.dumps({"version": 1, "path": str(chosen)}), encoding="utf-8"
    )

    def used(tree: Tree) -> Path:
        where = probe_json(tree, home, "where")
        return Path(str(cast(Mapping[str, object], where)["data_dir"])).resolve()

    problems: list[str] = []
    if used(current) != chosen.resolve():
        return ["data folder: this tree does not use the chosen folder"]
    before = probe_json(current, home, "dump")
    count = len(_games(before))
    if not count:
        return ["data folder: the chosen library is empty"]
    files, choice_text = _folder_hashes(chosen), choice.read_bytes()
    if (home.data_dir / "wlib.db").exists():
        problems.append("data folder: this tree made a library in the default folder")

    if release_at_least(baseline.name, RELEASE_2_1):
        if used(baseline) != chosen.resolve():
            problems.append(
                f"data folder: {baseline.name} does not use the chosen folder"
            )
        there = _by(_games(probe_json(baseline, home, "dump")), "title")
        if set(there) != set(_by(_games(before), "title")):
            problems.append(f"data folder: {baseline.name} shows other games")
        if (home.data_dir / "wlib.db").exists():
            problems.append(
                f"data folder: {baseline.name} made a library in the default folder"
            )
    else:
        if used(baseline) != home.data_dir.resolve():
            problems.append(
                f"data folder: {baseline.name} does not use its default folder"
            )
        if _games(probe_json(baseline, home, "dump")):
            problems.append(
                f"data folder: {baseline.name} shows games of the other folder"
            )
        if not (home.data_dir / "wlib.db").is_file():
            problems.append(f"data folder: {baseline.name} made no library of its own")
        if _folder_hashes(chosen) != files:
            problems.append(f"data folder: {baseline.name} changed the chosen folder")
    if choice.read_bytes() != choice_text:
        problems.append(f"data folder: {baseline.name} changed the choice")

    if used(current) != chosen.resolve():
        problems.append("data folder: this tree lost the choice after the downgrade")
    if probe_json(current, home, "dump") != before:
        problems.append("data folder: the chosen library changed after the downgrade")
    print(f"    {count} games in the chosen folder, before and after {baseline.name}")
    return problems


def check_frequency(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    problems: list[str] = []

    def used(tree: Tree, home: Home, chosen: str = "") -> str:
        args = ("--set", chosen) if chosen else ()
        answer = cast(Mapping[str, object], probe_json(tree, home, "frequency", *args))
        if answer["legacy"] not in ("weekly", "monthly", "off"):
            problems.append(f"check frequency: {tree.name} stored {answer['legacy']!r}")
        return str(answer["frequency"])

    def expect(what: str, found: str, wanted: str) -> None:
        if found != wanted:
            problems.append(f"check frequency: {what}: {found}, expected {wanted}")

    knows_both = (baseline.path / "core" / "update_frequency.py").is_file()
    knows_catalog = release_at_least(baseline.name, RELEASE_2_1)
    for chosen in ("start", "daily", "monthly", "catalog", "off"):
        if chosen == "catalog":
            old = chosen if knows_catalog else "off"
        else:
            old = chosen if knows_both or chosen in ("monthly", "off") else "weekly"
        home = new_home(scratch, f"frequency-{chosen}")
        expect("chosen here", used(current, home, chosen), chosen)
        backup, sync = home.path / "backup.json", home.path / "sync.json"
        _ = probe(current, home, "export", str(backup), str(sync))
        for kind, path in (("backup", backup), ("sync", sync)):
            target = new_home(scratch, f"frequency-{chosen}-{kind}")
            _ = probe(baseline, target, "import", str(path), "--mode", kind)
            expect(f"{chosen} by {kind}", used(baseline, target), old)
            # Back again, over a device that has the choice.
            back = [target.path / f"back-{name}.json" for name in ("backup", "sync")]
            _ = probe(baseline, target, "export", *map(str, back))
            returned = str(back[0 if kind == "backup" else 1])
            _ = probe(current, home, "import", returned, "--mode", kind)
            expect(f"{chosen} back by {kind}", used(current, home), chosen)
        expect(f"{chosen} in the same database", used(baseline, home), old)
        expect(f"{chosen} after the downgrade", used(current, home), chosen)
        other = "monthly" if chosen in ("catalog", "off") else "off"
        expect("changed by the baseline", used(baseline, home, other), other)
        expect(f"{chosen} changed to {other} there", used(current, home), other)

    folder = scratch / "frequency-folder"
    folder.mkdir()
    new, older = new_home(scratch, "frequency-new"), new_home(scratch, "frequency-old")
    # Two devices need a game before they sync.
    _ = probe(current, new, "seed")
    expect("chosen before the sync", used(current, new, "daily"), "daily")
    for tree, home in ((current, new), (baseline, older), (current, new)):
        _sync(tree, home, folder)
    expect(
        "daily after a folder sync",
        used(baseline, older),
        "daily" if knows_both else "weekly",
    )
    expect("daily kept after a folder sync", used(current, new), "daily")
    _ = used(baseline, older, "off")
    for tree, home in ((baseline, older), (current, new)):
        _sync(tree, home, folder)
    expect("off after a folder sync", used(current, new), "off")
    return problems


CHECKS: dict[str, Callable[[Path, Tree, Tree], list[str]]] = {
    "new-files": check_new_files_into_baseline,
    "downgrade": check_database_downgrade,
    "schema": check_schema,
    "mixed-sync": check_mixed_sync,
    "catalog": check_catalog,
    "link-sites": check_link_sites_round_trip,
    "library-features": check_library_features,
    "catalog-patch": check_catalog_patch,
    "source-rich": check_source_rich,
    "catalog-delivery": check_catalog_delivery,
    "game-versions": check_game_versions,
    "check-frequency": check_frequency,
    "data-folder": check_data_folder,
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--baseline", default=BASELINE_TAG)
    _ = parser.add_argument("--only", nargs="*", choices=sorted(CHECKS), default=None)
    args = parser.parse_args(argv)
    names: list[str] = list(args.only) if args.only else list(CHECKS)
    failed = False
    with tempfile.TemporaryDirectory(prefix="wlib-compat-check-") as raw:
        scratch = Path(raw)
        try:
            with release_tree(str(args.baseline), scratch) as baseline:
                current = current_tree()
                # No check runs unless both trees stay in their temporary
                # data folders.
                for tree in (baseline, current):
                    check_isolated(tree, new_home(scratch, f"where-{tree.name}"))
                for name in names:
                    print(f"==> {name}", flush=True)
                    try:
                        problems = CHECKS[name](scratch, baseline, current)
                    except (CheckFailed, RuntimeError) as exc:
                        problems = [str(exc)]
                    for problem in problems:
                        print(f"FAIL {problem}", flush=True)
                    failed = failed or bool(problems)
                    if not problems:
                        print("ok", flush=True)
        except TreeBuildError as exc:
            # A missing baseline never counts as a pass.
            print(f"FAIL could not build {args.baseline}: {exc}", file=sys.stderr)
            return 1
        except NotIsolated as exc:
            print(f"FAIL {exc}", file=sys.stderr)
            return 1
    print("Compatibility check failed." if failed else "Compatibility check passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
