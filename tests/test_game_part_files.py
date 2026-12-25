# SPDX-License-Identifier: GPL-3.0-or-later
"""The folders of parts, and parts added from files already on disk."""

from __future__ import annotations

import json
import os
import time

import pytest

from core import database as db
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.versions import has_update

F95 = "https://f95zone.to/threads/990134/"


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    db.init_db()
    folder = tmp_path / "games"
    folder.mkdir()
    db.update_setting("library_folder", str(folder))
    db.update_setting("library_folders", json.dumps([str(folder)]))
    db.update_setting("library_folder_pattern", "{title}/{version}")
    return folder


@pytest.fixture
def api(library):
    db.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    db.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _build(folder, size=10) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Game.exe").write_bytes(b"x" * size)
    return str(folder / "Game.exe")


def _older_default(library, version="0.7") -> tuple[int, int]:
    """Default "Season 1", part "Season 3" with the installed and latest release."""
    game_id = db.add_game(
        "Title", _build(library / "Title" / "S3 v0.19", 5000), version="S3 v0.19"
    )
    assert game_id is not None
    db.update_game(
        game_id, {"latest_version": "S3 v0.19", "default_target_label": "Season 3"}
    )
    part = db.add_game_part(
        game_id,
        label="Season 1",
        exe_path=_build(library / "Title" / (version or "Season 1"), 9000),
        version=version,
        make_default=True,
        default_root=str(library / "Title" / "S3 v0.19"),
    )
    assert part is not None
    return game_id, part["id"]


def _shows_update(game_id) -> bool:
    game = db.get_game(game_id) or {}
    return has_update(game["version"], game["latest_version"], game["skipped_version"])


# --- Uninstall, move, storage and mods --------------------------------------


@pytest.mark.parametrize("version", ["0.7", ""])
def test_uninstalling_the_newest_part_shows_it_as_available(library, api, version):
    game_id, part = _older_default(library, version)
    result = api.uninstall_games([game_id], {"target_id": part})
    assert result["success"], result
    assert not (library / "Title" / "S3 v0.19").exists()
    game = db.get_game(game_id) or {}
    assert game["version"] == version
    assert game["exe_path"].endswith("Game.exe") and os.path.isfile(game["exe_path"])
    assert _shows_update(game_id)
    assert db.get_version_events(game_id)[0]["version"] == "S3 v0.19"


def test_uninstalling_an_older_part_keeps_the_version(library, api):
    game_id, part = _older_default(library, "")
    assert api.make_version_default(game_id, part)["success"]
    result = api.uninstall_games([game_id], {"target_id": part})
    assert result["success"], result
    assert not (library / "Title" / "Season 1").exists()
    assert (db.get_game(game_id) or {})["version"] == "S3 v0.19"
    assert not _shows_update(game_id)
    # Without a version, the journal knows the part by its name.
    assert db.get_version_events(game_id)[0]["version"] == "Season 1"


def test_a_part_that_shares_the_default_folder_stays(library, api):
    game_id, _part = _older_default(library)
    folder = library / "Title" / "0.7"
    shared = folder / "Other.exe"
    shared.write_bytes(b"x")
    row = db.add_game_part(
        game_id,
        label="Season 2",
        exe_path=str(shared),
        install_root=str(folder),
    )
    assert row is not None
    plan = api.plan_game_uninstall([game_id], None, row["id"])["games"][0]
    assert "default version" in plan["blocked_reason"]
    assert not api.uninstall_games([game_id], {"target_id": row["id"]})["success"]
    assert shared.exists()


def test_saves_in_the_user_profile_stay_with_the_other_parts(
    library, api, tmp_path, monkeypatch
):
    game_id, part = _older_default(library)
    profile = tmp_path / "home" / ".renpy" / "Title"
    profile.mkdir(parents=True)
    (profile / "1.save").write_bytes(b"save")
    monkeypatch.setattr(
        api, "_saves_game_state", lambda *_args: (None, "", str(profile))
    )
    assert api.uninstall_games([game_id], {"target_id": part, "backup_saves": True})[
        "success"
    ]
    assert (profile / "1.save").exists()


def test_uninstalling_the_game_removes_every_part(library, api):
    game_id, _part = _older_default(library)
    db.update_game(game_id, {"default_launch_mode": "native"})
    plan = api.plan_game_uninstall([game_id])["games"][0]
    assert plan["root"] == str(library / "Title" / "0.7")
    assert [(v["label"], v["root"], v["part"]) for v in plan["versions"]] == [
        ("Season 3", str(library / "Title" / "S3 v0.19"), True)
    ]
    assert api.uninstall_games([game_id])["success"]
    assert not (library / "Title" / "0.7").exists()
    assert not (library / "Title" / "S3 v0.19").exists()
    game = db.get_game(game_id) or {}
    assert (game["exe_path"], game["version"], game["default_part"]) == (
        "",
        "S3 v0.19",
        "",
    )
    assert game["default_launch_mode"] == ""


def test_moving_the_game_moves_every_part(library, api, tmp_path):
    game_id, part = _older_default(library)
    other = tmp_path / "other"
    other.mkdir()
    started = api.start_game_move([game_id], str(other))
    assert started["success"], started
    deadline = time.monotonic() + 10
    # The folders move one after another: wait for the whole move.
    while time.monotonic() < deadline and api.get_move_status()["running"]:
        time.sleep(0.02)
    game = db.get_game(game_id) or {}
    target = db.get_game_launch_target(part)
    assert target is not None
    for exe in (game["exe_path"], target["exe_path"]):
        assert exe.startswith(str(other)) and os.path.isfile(exe)
    assert db.default_target_version(game) == "0.7"
    assert game["version"] == "S3 v0.19"


def test_storage_counts_each_part_once(library, tmp_path):
    from core.storage_usage import PlanInput, StorageScanService, measure

    game_id, part = _older_default(library)
    data = str(tmp_path / "data")
    service = StorageScanService(
        load_plan_input=lambda: PlanInput(
            db.get_all_games(), [str(library)], "{title}/{version}", "", data, {}
        ),
        data_dir=lambda: data,
    )
    assert service.start_scan()["success"] and service.wait_idle(timeout=5)
    row = service.get_report()["games"][str(game_id)]
    sizes = {
        name: measure(library / "Title" / name).bytes for name in ("0.7", "S3 v0.19")
    }
    assert row["total_bytes"] == sum(sizes.values())
    version = row["versions"][0]
    assert (version["target_id"], version["part"], version["bytes"]) == (
        part,
        True,
        sizes["S3 v0.19"],
    )


def test_each_part_has_its_own_mods(library, api):
    game_id, part = _older_default(library)
    assert api.get_game_mods(game_id)["folder_version"] == "0.7"
    assert api.get_game_mods(game_id, part)["folder_version"] == "S3 v0.19"


def test_keep_limit_ignores_parts(library):
    from core.game_files import plan_kept_versions_to_prune

    game_id, _part = _older_default(library)
    db.add_game_part(game_id, label="Season 2", exe_path=_build(library / "s2"))
    targets = db.list_game_launch_targets(game_id)
    assert plan_kept_versions_to_prune(targets, 1, adding=1) == []


def test_editing_the_installed_version_edits_its_part(library, api):
    game_id, part = _older_default(library)
    assert api.update_game(game_id, {"version": "S3 v0.19b"})["success"]
    target = db.get_game_launch_target(part)
    assert target is not None and target["version"] == "S3 v0.19b"
    game = db.get_game(game_id) or {}
    assert (game["version"], db.default_target_version(game)) == ("S3 v0.19b", "0.7")


# --- A part from files on disk ------------------------------------------------


def _scion(library, label="Part 4") -> int:
    game_id = db.add_game(
        "The Fiery Scion",
        _build(library / "The Fiery Scion" / "Part 4"),
        F95,
        version="33a",
    )
    assert game_id is not None
    db.update_game(game_id, {"default_target_label": label, "latest_version": "33a"})
    return game_id


def test_add_a_part_from_disk(library, api):
    game_id = _scion(library)
    exe = _build(library / "The Fiery Scion" / "Scion3")
    result = api.add_game_part(game_id, {"name": "Part 3", "exe_path": exe})
    assert result == {"success": True, "changed_game_ids": [game_id]}
    (target,) = db.list_game_launch_targets(game_id)
    assert (target["label"], target["version_kind"], target["exe_path"]) == (
        "Part 3",
        "part",
        exe,
    )
    assert target["install_root"] == os.path.dirname(exe)
    game = db.get_game(game_id) or {}
    assert (game["version"], game["default_target_label"]) == ("33a", "Part 4")
    assert os.path.isfile(exe)


def test_the_folder_of_all_parts_is_not_the_folder_of_one(library, api):
    db.update_setting("library_folder_pattern", "{title}")
    game_id = _scion(library)
    exe = _build(library / "The Fiery Scion" / "Scion3" / "bin")
    assert api.add_game_part(game_id, {"name": "Part 3", "exe_path": exe})["success"]
    (target,) = db.list_game_launch_targets(game_id)
    assert target["install_root"] == os.path.dirname(exe)


def test_an_unnamed_default_needs_a_name_first(library, api):
    game_id = _scion(library, label="")
    fields = {"name": "Part 3", "exe_path": _build(library / "three")}
    asked = api.add_game_part(game_id, fields)
    assert asked["error_code"] == "installed_name_required"
    assert db.list_game_launch_targets(game_id) == []
    same = api.add_game_part(game_id, {**fields, "installed_name": "part 3"})
    assert same["error_code"] == "invalid_part_name"
    assert api.add_game_part(game_id, {**fields, "installed_name": "Part 4"})["success"]
    assert (db.get_game(game_id) or {})["default_target_label"] == "Part 4"


@pytest.mark.parametrize("version", ["", "0.2"])
def test_a_game_without_an_executable_gets_its_default(library, api, version):
    game_id = db.add_game("Title", "", F95, ownership="wishlist")
    assert game_id is not None
    db.update_game(game_id, {"latest_version": "S3 v0.19"})
    exe = _build(library / "one")
    fields = {"name": "Season 1", "exe_path": exe, "version": version}
    assert api.add_game_part(game_id, fields)["success"]
    game = db.get_game(game_id) or {}
    assert (game["exe_path"], game["default_target_label"]) == (exe, "Season 1")
    assert (game["version"], db.default_target_version(game)) == ("", version)
    assert game["ownership"] == "owned"
    assert db.list_game_launch_targets(game_id) == []
    assert _shows_update(game_id)


def test_add_a_part_refusals(library, api, monkeypatch):
    game_id = _scion(library)
    default = str((db.get_game(game_id) or {})["exe_path"])
    exe = _build(library / "three")

    def code(*args):
        result = api.add_game_part(*args)
        assert result["success"] is False and result["error"]
        return result["error_code"]

    good = {"name": "Part 3", "exe_path": exe}
    assert code(game_id, {**good, "exe_path": default}) == "duplicate_executable"
    assert code(game_id, {**good, "exe_path": exe + "x"}) == "missing_file"
    assert code(game_id, {**good, "exe_path": ""}) == "missing_file"
    assert code(game_id, {**good, "name": " "}) == "invalid_part_name"
    assert code(game_id, {**good, "name": "P.4"}) == "invalid_part_name"
    assert code(game_id, {**good, "name": 4}) == "invalid_fields"
    assert code(game_id, {**good, "version": []}) == "invalid_fields"
    assert code(game_id, "Part 3") == "invalid_fields"
    assert code("x", good) == "game_not_found"
    assert code(game_id + 50, good) == "game_not_found"
    with monkeypatch.context() as patch:
        patch.setattr(api, "_game_busy_reason", lambda _id: "The game is moving.")
        assert code(game_id, good) == "game_busy"
    assert db.list_game_launch_targets(game_id) == []


def test_a_new_executable_of_an_existing_part_is_refused(library, api):
    game_id = _scion(library)
    exe = _build(library / "three")
    fields = {"name": "Part 3", "exe_path": exe}
    assert api.add_game_part(game_id, fields)["success"]
    again = api.add_game_part(game_id, {**fields, "name": "Part 2"})
    assert again["error_code"] == "duplicate_executable"
