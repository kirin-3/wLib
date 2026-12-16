# SPDX-License-Identifier: GPL-3.0-or-later
"""3x2 ownership x installation matrix regression tests (Task 2.4)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.game_launch import launch_tracked, request_from_game
from core.ownership import CANONICAL_OWNERSHIP_VALUES
from core.steam_shortcuts import desired_games


def _make_matrix(tmp_path: Path):
    library = tmp_path / "Library"
    library.mkdir()
    database.update_setting("library_folder", str(library))
    rows: dict[tuple[str, bool], int] = {}
    for ownership in CANONICAL_OWNERSHIP_VALUES:
        for installed in (True, False):
            title = f"{ownership}-{'installed' if installed else 'pathless'}"
            exe_path = ""
            if installed:
                folder = library / title
                folder.mkdir()
                exe = folder / "game.exe"
                exe.write_bytes(b"MZ")
                exe_path = str(exe)
            gid = database.add_game(title, exe_path, version="1.0", ownership=ownership)
            assert gid is not None
            rows[(ownership, installed)] = gid
    return library, rows


def test_ownership_install_matrix_for_mods_move_uninstall_and_steam(tmp_path):
    api = Api()
    library, rows = _make_matrix(tmp_path)
    dest = tmp_path / "Moved"
    dest.mkdir()

    # Mods: allowed for all 3 installed cells (incl. installed Wishlist), refused for all 3 pathless cells (incl. pathless Owned).
    for (ownership, installed), gid in rows.items():
        mods_res = api.get_game_mods(gid)
        if installed:
            assert mods_res["success"] is True, (ownership, installed, mods_res)
        else:
            assert mods_res["success"] is False, (ownership, installed, mods_res)

    # Move plan: movable for all 3 installed cells, blocked for all 3 pathless cells.
    move_plan = api.plan_game_move(list(rows.values()), str(dest))
    assert move_plan["success"] is True
    move_by_id = {int(e["game_id"]): e for e in move_plan["games"]}
    for (ownership, installed), gid in rows.items():
        entry = move_by_id[gid]
        if installed:
            assert (
                entry["removable"] is True
                and not entry.get("move_reason")
                and not entry.get("blocked_reason")
            ), (ownership, installed, entry)
        else:
            assert entry["removable"] is False or bool(entry.get("blocked_reason")), (
                ownership,
                installed,
                entry,
            )

    # Uninstall plan: removable for all 3 installed cells, blocked for all 3 pathless cells.
    uninstall_plan = api.plan_game_uninstall(list(rows.values()))
    assert uninstall_plan["success"] is True
    un_by_id = {int(e["game_id"]): e for e in uninstall_plan["games"]}
    for (ownership, installed), gid in rows.items():
        entry = un_by_id[gid]
        if installed:
            assert entry["removable"] is True and not entry.get("blocked_reason"), (
                ownership,
                installed,
                entry,
            )
        else:
            assert entry["removable"] is False or bool(entry.get("blocked_reason")), (
                ownership,
                installed,
                entry,
            )

    # Steam shortcuts: desired_games includes all 3 installed cells and excludes all 3 pathless cells.
    all_games = database.get_all_games()
    desired = desired_games(all_games, "all-installed", tmp_path / "runner.sh")
    for (ownership, installed), gid in rows.items():
        if installed:
            assert gid in desired, (ownership, installed)
        else:
            assert gid not in desired, (ownership, installed)

    # Steam runner request_from_game: accepts all 3 installed cells, refuses all 3 pathless cells.
    for (_ownership, installed), gid in rows.items():
        game = database.get_game(gid)
        assert game is not None
        if installed:
            req = request_from_game(game)
            assert req["exe_path"] == game["exe_path"]
        else:
            with pytest.raises(ValueError, match="Uninstalled"):
                request_from_game(game)

    # Explicit regression: installed Wishlist game with missing default exe falls back to another launch target.
    wish_installed_id = rows[("wishlist", True)]
    fallback_exe = library / "wishlist-installed" / "alt.exe"
    fallback_exe.write_bytes(b"MZ")
    database.add_game_launch_target(wish_installed_id, "Alt", str(fallback_exe))
    # Delete the default executable on disk to force fallback.
    Path(str(database.get_game(wish_installed_id)["exe_path"])).unlink()

    launched_paths: list[str] = []

    class _FakeLauncher:
        def launch(self, exe_path, *args, **kwargs):
            launched_paths.append(str(exe_path))
            return {"success": True}

    wish_game = database.get_game(wish_installed_id)
    assert wish_game is not None
    result = launch_tracked(
        _FakeLauncher(), wish_installed_id, request_from_game(wish_game)
    )
    assert result["success"] is True
    assert launched_paths == [str(fallback_exe)]


@pytest.mark.skipif(
    sys.platform == "win32", reason="Steam shortcut state is Linux-only"
)
def test_steam_state_for_installed_wishlist_and_pathless_owned(tmp_path):
    api = Api()
    _library, rows = _make_matrix(tmp_path)

    wish_state = api.get_game_steam_state(rows[("wishlist", True)])
    assert wish_state["success"] is True and wish_state["eligible"] is True

    owned_pathless_state = api.get_game_steam_state(rows[("owned", False)])
    assert (
        owned_pathless_state["success"] is True
        and owned_pathless_state["eligible"] is False
    )
