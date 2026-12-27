# SPDX-License-Identifier: GPL-3.0-or-later
"""Import folder with a folder pattern (core/game_scan.py)."""

import os
import re
import sys
from pathlib import Path

import pytest

import core.game_scan as game_scan
from core.folder_pattern import parse_folder_pattern
from core.game_scan import scan_games_by_pattern, scan_games_folder

FULL = "{creator}/{title}/{version}"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")


def _files(root, *paths):
    for path in paths:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"MZ")


def _scan(root, pattern):
    return scan_games_by_pattern(str(root), parse_folder_pattern(pattern)).games


def _rows(root, pattern):
    """{game folder: (title, version, developer, fits)} of a scan."""
    return {
        os.path.relpath(game["folder"], root).replace(os.sep, "/"): (
            game["title"],
            game["version"],
            game["developer"],
            game["fits_pattern"],
        )
        for game in _scan(root, pattern)
    }


# ── Levels ──


def test_developer_title_and_version_folders(tmp_path):
    _files(
        tmp_path,
        "Caribdis/Eternum/0.8/Eternum.exe",
        "Caribdis/Once/v0.2-pc/bin/Once.exe",
        "Dr Pink/Being a DIK/Final/DIK.exe",
    )
    expected = {
        "Caribdis/Eternum/0.8": ("Eternum", "0.8", "Caribdis", True),
        "Caribdis/Once/v0.2-pc": ("Once", "0.2", "Caribdis", True),
        "Dr Pink/Being a DIK/Final": ("Being a DIK", "Final", "Dr Pink", True),
    }
    assert _rows(tmp_path, FULL) == expected
    assert _rows(tmp_path, "{creator}\\{title}\\{version}") == expected


def test_two_games_of_one_developer(tmp_path):
    _files(tmp_path, "Caribdis/Eternum/Eternum.exe", "Caribdis/Once/Once.exe")
    assert _rows(tmp_path, "{creator}/{title}") == {
        "Caribdis/Eternum": ("Eternum", "", "Caribdis", True),
        "Caribdis/Once": ("Once", "", "Caribdis", True),
    }


def test_version_folder_can_be_missing(tmp_path):
    _files(
        tmp_path,
        "Caribdis/Once/Once.exe",
        "Caribdis/Twice-0.3-pc/Twice.exe",
        # A platform folder is no version.
        "Dev/Deep/x64/Game.exe",
    )
    assert _rows(tmp_path, FULL) == {
        "Caribdis/Once": ("Once", "", "Caribdis", True),
        "Caribdis/Twice-0.3-pc": ("Twice", "0.3", "Caribdis", True),
        "Dev/Deep": ("Deep", "", "Dev", True),
    }


def test_programs_inside_a_game_are_no_games(tmp_path):
    _files(
        tmp_path,
        "Dev/Quest/Quest.exe",
        "Dev/Quest/lib/tools/Quest.exe",
        "Dev/Quest/renpy/Other.exe",
    )
    assert list(_rows(tmp_path, FULL)) == ["Dev/Quest"]


def test_an_updater_does_not_make_a_game_folder(tmp_path):
    _files(tmp_path, "Dev/Update.bat", "Dev/Quest/1.0/Quest.exe")
    assert _rows(tmp_path, FULL) == {"Dev/Quest/1.0": ("Quest", "1.0", "Dev", True)}


def test_extra_folders_beside_versions_are_no_games(tmp_path):
    _files(tmp_path, "Dev/Quest/1.0/Quest.exe", "Dev/Quest/Walkthrough/View.exe")
    assert list(_rows(tmp_path, FULL)) == ["Dev/Quest/1.0"]


def test_the_title_picks_the_launch_file_of_a_version_folder(tmp_path):
    _files(tmp_path, "Dev/Quest/1.0/Quest.exe", "Dev/Quest/1.0/Config.exe")
    (game,) = _scan(tmp_path, FULL)
    assert os.path.basename(game["exe_path"]) == "Quest.exe"


def test_text_levels_and_wlib_work_folders(tmp_path):
    _files(
        tmp_path,
        "Finished/Dev/Quest/Quest.exe",
        "Finished/Dev/.wlib-staging-1/Quest.exe",
        "Finished/Dev/Quest.wlib-old-20250101000000/Quest.exe",
        "Finished/.wlib-move-1/Quest/Quest.exe",
    )
    assert list(_rows(tmp_path, "finished/{creator}/{title}")) == ["Finished/Dev/Quest"]


# ── One folder name ──


def test_values_in_one_folder_name(tmp_path):
    _files(
        tmp_path,
        "Being a DIK [v0.10.0] [Dr PinkCake]/DIK.exe",
        "Quest-1.2/Quest.exe",
    )
    assert _rows(tmp_path, "{title} [{version}] [{creator}]") == {
        "Being a DIK [v0.10.0] [Dr PinkCake]": (
            "Being a DIK",
            "0.10.0",
            "Dr PinkCake",
            True,
        ),
        "Quest-1.2": ("Quest", "1.2", "", False),
    }


def test_values_are_cleaned(tmp_path):
    _files(
        tmp_path,
        "Studio_ One/Summertime_Saga/v0_20-win64/Game.exe",
        "Studio_ One/BeingFree/1.0(part2)/Game.exe",
        "Studio_ One/2048/1.0/Game.exe",
    )
    assert set(_rows(tmp_path, FULL).values()) == {
        ("Summertime Saga", "0.20", "Studio_ One", True),
        ("Being Free", "1.0", "Studio_ One", True),
        ("2048", "1.0", "Studio_ One", True),
    }


def test_version_is_guessed_from_the_title_without_a_version_token(tmp_path):
    _files(tmp_path, "Caribdis/Eternum-0.8-pc/Eternum.exe", "Dev/2048/Game.exe")
    assert _rows(tmp_path, "{creator}/{title}") == {
        "Caribdis/Eternum-0.8-pc": ("Eternum", "0.8", "Caribdis", True),
        "Dev/2048": ("2048", "", "Dev", True),
    }


def test_a_token_twice_must_name_the_same(tmp_path):
    _files(
        tmp_path,
        "Dev/Being Free/BeingFree-0.8-pc/Game.exe",
        "Dev/Being Free/Other-0.8/Game.exe",
    )
    assert _rows(tmp_path, "{creator}/{title}/{title}-{version}") == {
        "Dev/Being Free/BeingFree-0.8-pc": ("Being Free", "0.8", "Dev", True),
        "Dev/Being Free/Other-0.8": ("Other", "0.8", "", False),
    }


def test_engine_folder_only_fills_an_unknown_engine(tmp_path):
    _files(
        tmp_path,
        "renpy/Quest/Quest.exe",
        "Unity/Web/index.html",
        "Best ones/Other/Other.exe",
    )
    engines = {
        game["title"]: game["engine"] for game in _scan(tmp_path, "{engine}/{title}")
    }
    assert engines == {"Quest": "Ren'Py", "Web": "HTML", "Other": ""}


def test_engine_names_are_those_of_the_ui():
    source = Path(__file__).resolve().parents[1] / "ui/src/utils/engines.ts"
    block = source.read_text("utf-8").split("ENGINE_OPTIONS = [")[1].split("]")[0]
    names = set(re.findall(r'"([^"]+)"', block))
    assert set(game_scan._ENGINE_NAMES) == names - {"Others"}


# ── Folders that do not fit ──


def test_folders_that_do_not_fit_are_guessed(tmp_path):
    _files(
        tmp_path,
        "Caribdis/Eternum/0.8/Eternum.exe",
        "Quest-1.2/Game.exe",
        # An archive with a folder inside: not a developer.
        "Wrapped-0.8-pc/Wrapped/Wrapped.exe",
        # The developer folder is missing.
        "Solo/0.9/Solo.exe",
        "Two/0.7/Two.exe",
        "Two/0.8/Two.exe",
    )
    assert _rows(tmp_path, FULL) == {
        "Caribdis/Eternum/0.8": ("Eternum", "0.8", "Caribdis", True),
        "Quest-1.2": ("Quest", "1.2", "", False),
        "Wrapped-0.8-pc": ("Wrapped", "0.8", "", False),
        "Solo/0.9": ("Solo", "0.9", "", False),
        "Two/0.7": ("Two", "0.7", "", False),
        "Two/0.8": ("Two", "0.8", "", False),
    }


def test_a_developer_named_like_the_game_fits_with_a_version_folder(tmp_path):
    _files(tmp_path, "Sakura/Sakura/1.0/Sakura.exe")
    assert _rows(tmp_path, FULL) == {
        "Sakura/Sakura/1.0": ("Sakura", "1.0", "Sakura", True)
    }


def test_no_game_is_dropped_when_one_has_the_name_of_the_developer(tmp_path):
    _files(tmp_path, "Dev/Dev Quest/x.exe", "Dev/Other/Other.exe")
    assert _rows(tmp_path, "{creator}/{title} [{version}]") == {
        "Dev/Dev Quest": ("Dev Quest", "", "", False),
        "Dev/Other": ("Other", "", "", False),
    }


def test_a_pattern_finds_no_fewer_games_in_a_flat_folder(tmp_path):
    _files(
        tmp_path,
        "Alpha-0.1/build/Game.exe",
        "Beta/Beta.exe",
        "Gamma [v2]/bin/x64/Gamma.exe",
    )
    flat = {game["exe_path"] for game in scan_games_folder(str(tmp_path))}
    for pattern in ("Other/{title}", "{title} ({creator})", "{title} - {version}"):
        games = _scan(tmp_path, pattern)
        assert {game["exe_path"] for game in games} == flat
        assert not any(game["fits_pattern"] or game["developer"] for game in games)


# ── Versions ──


def _versions(root, pattern=FULL):
    return [
        (game["developer"], game["title"], game["version"], game["older_version"])
        for game in _scan(root, pattern)
    ]


def test_only_a_certain_newest_version_marks_the_others(tmp_path):
    _files(
        tmp_path,
        "A/Two/0.7/x.exe",
        "A/Two/0.8/x.exe",
        "B/Three/0.1/x.exe",
        "B/Three/0.3/x.exe",
        "B/Three/0.2/x.exe",
        # Unclear on purpose in core/versions.py.
        "C/Unclear/0.9/x.exe",
        "C/Unclear/0.10/x.exe",
        "C/Words/0.9/x.exe",
        "C/Words/Final/x.exe",
        # The same title of another developer.
        "D/Two/0.1/x.exe",
    )
    assert _versions(tmp_path) == [
        ("A", "Two", "0.8", False),
        ("A", "Two", "0.7", True),
        ("B", "Three", "0.3", False),
        ("B", "Three", "0.1", True),
        ("B", "Three", "0.2", True),
        ("C", "Unclear", "0.10", False),
        ("C", "Unclear", "0.9", False),
        ("C", "Words", "0.9", False),
        ("C", "Words", "Final", False),
        ("D", "Two", "0.1", False),
    ]


def test_a_missing_version_and_guessed_rows_mark_nothing(tmp_path):
    _files(
        tmp_path,
        "Dev/Quest/x.exe",
        "Dev/quest-0.2/x.exe",
        "Two/0.7/x.exe",
        "Two/0.8/x.exe",
    )
    assert not any(row[3] for row in _versions(tmp_path))


# ── Links, limits and unreadable folders ──


@posix_only
def test_links_are_followed_and_each_game_is_listed_once(tmp_path):
    root = tmp_path / "Games"
    _files(root, "Dev/Quest/1.0/Quest.exe")
    _files(tmp_path / "Elsewhere", "Other/2.0/Other.exe")
    (root / "Alias").symlink_to(root / "Dev", target_is_directory=True)
    (root / "Dev" / "Other").symlink_to(
        tmp_path / "Elsewhere" / "Other", target_is_directory=True
    )
    # A link to the scanned folder itself ends at the last level.
    (root / "Dev" / "Loop").symlink_to(root, target_is_directory=True)
    assert {
        folder: row for folder, row in _rows(root, FULL).items() if "Loop" not in folder
    } == {
        "Dev/Quest/1.0": ("Quest", "1.0", "Dev", True),
        "Dev/Other/2.0": ("Other", "2.0", "Dev", True),
    }


@pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="needs permission checks",
)
def test_a_folder_that_cannot_be_read_is_left_out(tmp_path):
    _files(tmp_path, "Dev/Quest/1.0/Quest.exe", "Closed/Other/1.0/Other.exe")
    closed = tmp_path / "Closed"
    closed.chmod(0)
    try:
        assert list(_rows(tmp_path, FULL)) == ["Dev/Quest/1.0"]
    finally:
        closed.chmod(0o755)


def test_the_folder_limit_stops_the_scan(tmp_path, monkeypatch):
    _files(tmp_path, *(f"Dev{i}/Quest/1.0/Quest.exe" for i in range(4)))
    pattern = parse_folder_pattern(FULL)
    whole = scan_games_by_pattern(str(tmp_path), pattern)
    assert len(whole.games) == 4 and whole.limit_reached is False
    monkeypatch.setattr(game_scan, "_MAX_PATTERN_FOLDERS", 6)
    part = scan_games_by_pattern(str(tmp_path), pattern)
    assert len(part.games) == 2 and part.limit_reached is True


# ── Without a pattern ──


def test_a_scan_without_a_pattern_has_the_same_rows_as_before(tmp_path):
    _files(
        tmp_path,
        "Caribdis/Eternum/0.8/Eternum.exe",
        "Dev/Quest/Quest.exe",
        "Eternum [v0.8] [Caribdis]/Eternum.exe",
        "Eternum-0.7-pc/Eternum.exe",
        "Eternum-0.8-pc/Eternum.exe",
        "Two/0.7/Two.exe",
        "Two/0.8/Two.exe",
    )

    def row(title, version, folder, exe):
        return {
            "title": title,
            "version": version,
            "engine": "",
            "exe_path": str(tmp_path / folder / exe),
            "folder": str(tmp_path / folder),
        }

    assert scan_games_folder(str(tmp_path)) == [
        row("Dev", "", "Dev", os.path.join("Quest", "Quest.exe")),
        row(
            "Eternum [v0.8] [Caribdis]", "", "Eternum [v0.8] [Caribdis]", "Eternum.exe"
        ),
        row("Eternum", "0.7", "Eternum-0.7-pc", "Eternum.exe"),
        row("Eternum", "0.8", "Eternum-0.8-pc", "Eternum.exe"),
    ]


def test_an_empty_root_has_no_games():
    assert scan_games_by_pattern("", parse_folder_pattern("{title}")).games == []
