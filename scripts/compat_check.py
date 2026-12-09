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
   site turned off in Settings (`sources_off`) are listed, not failed;
2. database downgrade: the baseline opens a database used here, edits a game,
   and this tree keeps the edits when it opens the database again, with the
   per-source state rows following the legacy columns. The baseline also
   starts on a queue with a DLsite download and a Ryuugames browser row next
   to an F95 download, keeps the F95 download and can remove the other two;
3. schema diff: every baseline table, column and index exists here with the
   same type, on a new database and on one the baseline made. Objects only
   this tree has are listed;
4. mixed-version folder sync: a baseline and a current device sync through one
   folder three times with edits in between and end equal.

Usage: python scripts/compat_check.py [--baseline v1.1.0] [--only NAME ...]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from compat_tools import (  # noqa: E402
    BASELINE_TAG,
    Home,
    Tree,
    TreeBuildError,
    current_tree,
    new_home,
    probe,
    probe_json,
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
    return left in empty and right in empty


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


def _source_choice_reasons(
    games: Sequence[Mapping[str, object]], settings: Mapping[str, object]
) -> dict[str, str]:
    """Why each game may use other sources here than in the baseline."""
    raw_off = settings.get("sources_off")
    try:
        off = json.loads(raw_off) if isinstance(raw_off, str) and raw_off else []
    except ValueError:
        off = []
    sites_off = {str(site) for site in off} if isinstance(off, list) else set()
    reasons: dict[str, str] = {}
    for game in games:
        links = {f"{site}:{external_id}" for site, external_id in _links(game)}
        turned_off = sorted(links & _ignored_keys(game))
        sites = {key.partition(":")[0] for key in links}
        if game.get("f95_url"):
            sites.add("f95")
        if game.get("lc_url"):
            sites.add("lc")
        off_here = sorted(sites & sites_off)
        parts = []
        if turned_off:
            parts.append("own link turned off: " + ", ".join(turned_off))
        if off_here:
            parts.append("site turned off: " + ", ".join(off_here))
        if parts:
            reasons[str(game.get("title"))] = "; ".join(parts)
    return reasons


def _source_use_problems(
    current_use: Mapping[str, object],
    baseline_use: Mapping[str, object],
    reasons: Mapping[str, str],
    untouched: set[str],
) -> list[str]:
    problems: list[str] = []
    for title, used in current_use.items():
        old = baseline_use.get(title)
        if old == used:
            continue
        if title in reasons:
            print(f"source use: {title} differs ({reasons[title]})")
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


def check_database_downgrade(scratch: Path, baseline: Tree, current: Tree) -> list[str]:
    source = _current_library(scratch, current)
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
        added = sorted(set(schema) - set(baseline_schema))
        print(f"schema {name}: only here: {', '.join(added) or 'nothing'}")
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
    return problems


CHECKS: dict[str, Callable[[Path, Tree, Tree], list[str]]] = {
    "new-files": check_new_files_into_baseline,
    "downgrade": check_database_downgrade,
    "schema": check_schema,
    "mixed-sync": check_mixed_sync,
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
            print(f"FAIL could not build {args.baseline}: {exc}", file=sys.stderr)
            return 1
    print("Compatibility check failed." if failed else "Compatibility check passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
