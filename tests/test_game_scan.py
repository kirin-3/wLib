# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os

import pytest

from core.api import Api
from core.database import add_game, get_all_games, init_db, update_setting
from core.game_scan import guess_title_and_version, scan_games_folder


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "test_wlib_scan.db"))
    init_db()


def test_guess_title_and_version_from_folder_names():
    assert guess_title_and_version("SummertimeSaga-0.20.16-pc") == (
        "Summertime Saga",
        "0.20.16",
    )
    assert guess_title_and_version("Being_A_DIK_v0.9.1") == ("Being A DIK", "0.9.1")
    assert guess_title_and_version("Game 2") == ("Game 2", "")


@pytest.mark.parametrize(
    "folder, expected",
    [
        ("Game-0.9(part2)-pc", ("Game", "0.9")),
        ("Game-0.9-part2", ("Game", "0.9")),
        ("Game [Part 1 of 2] v1.0", ("Game", "1.0")),
        ("Game_v0.5_compressed", ("Game", "0.5")),
        ("Game_v0.5_part1_compressed", ("Game", "0.5")),
        ("Game-0.3-win-linux", ("Game", "0.3")),
        ("Box_Pusher-1.0-x86_64", ("Box Pusher", "1.0")),
        ("Game-0.3-linux-amd64", ("Game", "0.3")),
        # A part word that belongs to the name stays.
        ("Lust Academy - Part 2", ("Lust Academy - Part 2", "")),
        ("Some_Part2", ("Some Part2", "")),
    ],
)
def test_guess_title_and_version_drops_part_and_compressed_markers(folder, expected):
    assert guess_title_and_version(folder) == expected


@pytest.mark.parametrize("default", ["false", "true"])
def test_scanned_game_add_uses_sandbox_default(tmp_path, default):
    update_setting("sandbox_new_games", default)
    folder = tmp_path / "Scanned Game"
    folder.mkdir()
    (folder / "Game.exe").touch()
    api = Api()
    scanned = api.scan_games_folder(str(tmp_path))["games"]
    assert len(scanned) == 1
    game = scanned[0]
    # api.importGames sends each scan result to this same backend entry point.
    result = api.add_game(
        game["title"], game["exe_path"], version=game["version"], engine=game["engine"]
    )
    assert result["success"]
    assert get_all_games()[0]["sandbox_enabled"] == int(default == "true")


@pytest.mark.parametrize("default", ["false", "true"])
def test_scanned_game_add_uses_block_network_default(tmp_path, default, monkeypatch):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    update_setting("block_network_new_games", default)
    folder = tmp_path / "Scanned Game"
    folder.mkdir()
    (folder / "Game.exe").touch()
    api = Api()
    scanned = api.scan_games_folder(str(tmp_path))["games"]
    assert len(scanned) == 1
    game = scanned[0]
    result = api.add_game(
        game["title"], game["exe_path"], version=game["version"], engine=game["engine"]
    )
    assert result["success"]
    assert get_all_games()[0]["block_network"] == int(default == "true")


@pytest.mark.parametrize(
    "filename, content",
    [
        ("game.x86_64", b"\x7fELF"),
        ("game.x86", b"\x7fELF"),
        ("game", b"\x7fELF"),
        ("start.bat", b""),
        ("start.cmd", b""),
        ("Story.html", b""),
        ("Story.htm", b""),
    ],
)
def test_scan_supported_launchers(tmp_path, filename, content):
    folder = tmp_path / "Game"
    folder.mkdir()
    launcher = folder / filename
    launcher.write_bytes(content)
    (folder / "README").write_text("not executable")
    (folder / "UnityPlayer.so").write_bytes(b"\x7fELF")
    games = scan_games_folder(str(tmp_path))
    assert len(games) == 1
    assert games[0]["exe_path"] == str(launcher)


def test_scan_prefers_native_on_linux_and_index_html(tmp_path, monkeypatch):
    from core.game_scan import find_launcher

    monkeypatch.setattr("core.game_scan.is_linux", lambda: True)
    (tmp_path / "game").write_bytes(b"\x7fELF")
    (tmp_path / "game.exe").touch()
    assert find_launcher(str(tmp_path)) == str(tmp_path / "game")
    html = tmp_path / "html"
    html.mkdir()
    (html / "aaa.html").touch()
    (html / "index.html").touch()
    assert find_launcher(str(html)) == str(html / "index.html")


def test_scan_games_folder_detects_launchers_and_engines(tmp_path, monkeypatch):
    monkeypatch.setattr("core.game_scan.is_linux", lambda: False)
    renpy = tmp_path / "Eternum-0.6-pc"
    (renpy / "renpy").mkdir(parents=True)
    for name in ("Eternum.exe", "Eternum-32.exe", "Eternum.sh"):
        (renpy / name).touch()
    rpgm = tmp_path / "Quest" / "Quest-1.2"  # extra nesting from the archive
    (rpgm / "www").mkdir(parents=True)
    (rpgm / "Game.exe").touch()
    (rpgm / "UnityCrashHandler64.exe").touch()
    godot = tmp_path / "Brew"
    godot.mkdir()
    (godot / "Brew.exe").touch()
    (godot / "Brew.pck").touch()
    (tmp_path / "Empty").mkdir()

    games = {game["title"]: game for game in scan_games_folder(str(tmp_path))}

    assert set(games) == {"Eternum", "Quest", "Brew"}
    assert games["Brew"]["engine"] == "Godot"
    assert games["Eternum"]["exe_path"] == str(renpy / "Eternum.exe")
    assert (games["Eternum"]["engine"], games["Eternum"]["version"]) == (
        "Ren'Py",
        "0.6",
    )
    assert games["Quest"]["exe_path"] == str(rpgm / "Game.exe")
    assert games["Quest"]["engine"] == "RPGM"

    add_game("Eternum", str(renpy / "Eternum.exe"))
    scanned = {
        game["title"]: game["in_library"]
        for game in Api().scan_games_folder(str(tmp_path))["games"]
    }
    assert scanned == {"Eternum": True, "Quest": False, "Brew": False}


def test_scan_skips_crash_reporters_and_prereqs(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "UnrealGame"
    folder.mkdir()
    (folder / "CrashReportClient.exe").touch()
    (folder / "UE4PrereqSetup_x64.exe").touch()
    (folder / "UnityCrashHandler64.exe").touch()
    (folder / "notification_helper.exe").touch()
    (folder / "python.exe").touch()
    (folder / "UnrealGame.exe").touch()

    launcher = find_launcher(str(folder))
    assert launcher == str(folder / "UnrealGame.exe")


def test_scan_prefers_game_over_config(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "MyAdventure"
    folder.mkdir()
    (folder / "Config.exe").touch()
    (folder / "Setup.exe").touch()
    (folder / "Game.exe").touch()

    launcher = find_launcher(str(folder))
    assert launcher == str(folder / "Game.exe")


def test_scan_ignores_macosx_folder(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "MacGame"
    folder.mkdir()
    mac = folder / "__MACOSX"
    mac.mkdir()
    (mac / "launcher.exe").touch()

    sub = folder / "InnerGame"
    sub.mkdir()
    (sub / "InnerGame.exe").touch()

    launcher = find_launcher(str(folder))
    assert launcher == str(sub / "InnerGame.exe")


def test_scan_title_match_beats_generic_launcher(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "MyAdventure"
    folder.mkdir()
    (folder / "Game.exe").touch()
    (folder / "MyAdventure.exe").touch()

    assert find_launcher(str(folder)) == str(folder / "MyAdventure.exe")


def test_scan_preferred_title_beats_alphabetical_pick(tmp_path):
    from core.game_scan import find_launcher

    # Archive installs put the game in a version-named folder, which carries no
    # title; the caller passes the title so the right launcher still wins.
    folder = tmp_path / "0.8"
    folder.mkdir()
    (folder / "Config.exe").touch()
    (folder / "Eternum.exe").touch()

    assert find_launcher(str(folder), preferred_title="Eternum") == str(
        folder / "Eternum.exe"
    )
    # Without a hint the folder name is used, and "0.8" matches nothing.
    assert find_launcher(str(folder)) == str(folder / "Config.exe")


def test_scan_preferred_non_latin_title_beats_alphabetical_pick(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "0.8"
    folder.mkdir()
    (folder / "Config.exe").touch()
    (folder / "エターナム.exe").touch()

    assert find_launcher(str(folder), preferred_title="エターナム") == str(
        folder / "エターナム.exe"
    )


def test_scan_relative_folder_returns_absolute_exe_paths(tmp_path, monkeypatch):
    import os

    folder = tmp_path / "library" / "Demo"
    folder.mkdir(parents=True)
    (folder / "Demo.exe").touch()
    monkeypatch.chdir(tmp_path)

    result = Api().scan_games_folder("library")

    exe_path = result["games"][0]["exe_path"]
    assert os.path.isabs(exe_path)
    assert exe_path == str(folder / "Demo.exe")


def test_scan_skips_leftover_staging_folders(tmp_path):
    from core.game_scan import scan_games_folder

    real = tmp_path / "Demo"
    real.mkdir()
    (real / "Demo.exe").touch()
    staging = tmp_path / ".wlib-staging-abc123"
    staging.mkdir()
    (staging / "Demo.exe").touch()

    games = scan_games_folder(str(tmp_path))

    assert [game["exe_path"] for game in games] == [str(real / "Demo.exe")]


def test_scan_skips_old_versions_being_deleted(tmp_path):
    from core.game_scan import scan_games_folder

    real = tmp_path / "Demo"
    real.mkdir()
    (real / "Demo.exe").touch()
    trash = tmp_path / ".wlib-trash-1793249770123"
    trash.mkdir()
    (trash / "Demo.exe").touch()

    games = scan_games_folder(str(tmp_path))

    assert [game["exe_path"] for game in games] == [str(real / "Demo.exe")]


def test_scan_skips_leftover_old_version_backups(tmp_path):
    from core.game_scan import find_launcher, scan_games_folder

    real = tmp_path / "Game"
    real.mkdir()
    (real / "Game.exe").touch()
    old = tmp_path / "Game.wlib-old-1793249770"
    old.mkdir()
    (old / "Game.exe").touch()
    kept = tmp_path / "Game.wlib-new-1793249771"
    kept.mkdir()
    (kept / "Game.exe").touch()

    games = scan_games_folder(str(tmp_path))
    assert [game["exe_path"] for game in games] == [str(real / "Game.exe")]

    wrapper = tmp_path / "Wrapper"
    wrapper.mkdir()
    nested = wrapper / "Game.wlib-old-1793249772"
    nested.mkdir()
    (nested / "Game.exe").touch()
    assert find_launcher(str(wrapper)) == ""


def test_scan_in_library_matches_case_variant_paths(tmp_path, monkeypatch):
    # On a case-insensitive mount (ntfs3) a stored exe path with a different
    # case still points at the scanned file; a string compare alone does not
    # see that and Import Folder offered the game again.
    import os

    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    folder = tmp_path / "Games" / "Game"
    folder.mkdir(parents=True)
    (folder / "Game.exe").write_bytes(b"MZ")
    game_id = add_game("Game", str(folder / "game.exe"))  # case variant
    assert game_id is not None

    def fake_samefile(left, right):
        return (
            os.path.normcase(str(left)).casefold()
            == os.path.normcase(str(right)).casefold()
        )

    monkeypatch.setattr("os.path.samefile", fake_samefile)

    scanned = Api().scan_games_folder(str(tmp_path / "Games"))["games"]

    assert [game["in_library"] for game in scanned] == [True]


def test_inspect_relative_exe_path_returns_absolute_path(tmp_path, monkeypatch):
    folder = tmp_path / "Game"
    folder.mkdir()
    exe = folder / "Game.exe"
    exe.touch()
    monkeypatch.chdir(tmp_path)

    result = Api().inspect_game_path("Game/Game.exe")

    assert result["exe_path"] == str(exe)
    assert result["title"] == "Game"


def test_scan_ignores_staging_folder(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "Wrapped"
    folder.mkdir()
    (folder / ".wlib-staging-abc123").mkdir()
    (folder / ".wlib-staging-abc123" / "Stale.exe").touch()
    (folder / "Inner").mkdir()
    (folder / "Inner" / "Inner.exe").touch()

    assert find_launcher(str(folder)) == str(folder / "Inner" / "Inner.exe")


def test_scan_uses_a_lone_32_bit_launcher(tmp_path):
    # `-32.exe` is normally the 32-bit twin of the main executable, but some
    # builds ship only that file; it is still the game, not a helper.
    from core.game_scan import find_launcher, scan_games_folder

    folder = tmp_path / "Only32"
    folder.mkdir()
    exe = folder / "Only32-32.exe"
    exe.touch()

    assert find_launcher(str(folder)) == str(exe)
    assert [game["exe_path"] for game in scan_games_folder(str(tmp_path))] == [str(exe)]


def test_scan_prefers_exact_title_over_setup(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "MyGame"
    folder.mkdir()
    (folder / "MyGame-Setup.exe").touch()
    (folder / "MyGame.exe").touch()

    assert find_launcher(str(folder)) == str(folder / "MyGame.exe")


def test_scan_ignores_symlinked_exe(tmp_path):
    from core.game_scan import find_launcher

    folder = tmp_path / "Game"
    folder.mkdir()
    (folder / "Real.exe").touch()
    target = tmp_path / "outside.exe"
    target.touch()
    link = folder / "Link.exe"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks need privileges")
    assert find_launcher(str(folder)) == str(folder / "Real.exe")


def test_scan_ignores_symlinked_subdir(tmp_path):
    from core.game_scan import find_launcher

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Evil.exe").touch()
    folder = tmp_path / "Game"
    folder.mkdir()
    try:
        (folder / "Link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need privileges")
    assert find_launcher(str(folder)) == ""


def test_find_launcher_skips_helpers_installers_and_guides(tmp_path, monkeypatch):
    import core.game_scan as game_scan

    monkeypatch.setattr(game_scan, "is_linux", lambda: True)
    game = tmp_path / "Game"
    game.mkdir()
    elf = b"\x7fELF" + b"\0" * 60
    for name in ("chrome-sandbox", "nw"):
        (game / name).write_bytes(elf)
    (game / "install-deps.sh").write_text("#!/bin/sh\n")
    (game / "Walkthrough.html").write_text("<html></html>")
    assert game_scan.find_launcher(str(game)) == str(game / "nw")
    guide_only = tmp_path / "Guide"
    guide_only.mkdir()
    (guide_only / "walkthrough.html").write_text("<html></html>")
    (guide_only / "Story.html").write_text("<html></html>")
    assert game_scan.find_launcher(str(guide_only)) == str(guide_only / "Story.html")
    twine = tmp_path / "Twine"
    twine.mkdir()
    (twine / "Helpless.html").write_text("<html></html>")
    assert game_scan.find_launcher(str(twine)) == str(twine / "Helpless.html")


def test_swf_is_a_lowest_priority_launch_target_with_flash_engine(
    tmp_path, monkeypatch
):
    from core.game_scan import detect_engine, find_launcher, inspect_game_path

    monkeypatch.setattr("core.game_scan.is_linux", lambda: True)
    only = tmp_path / "only"
    only.mkdir()
    (only / "game.swf").touch()
    assert find_launcher(str(only)) == str(only / "game.swf")
    assert inspect_game_path(str(only / "game.swf"))["engine"] == "Flash"
    assert detect_engine(str(only), str(only / "game.swf")) == "Flash"

    both = tmp_path / "both"
    both.mkdir()
    (both / "aaa.swf").touch()
    (both / "index.html").touch()
    assert find_launcher(str(both)) == str(both / "index.html")

    other_page = tmp_path / "other"
    other_page.mkdir()
    (other_page / "aaa.swf").touch()
    (other_page / "zzz.html").touch()
    assert find_launcher(str(other_page)) == str(other_page / "zzz.html")

    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "g.swf").touch()
    assert [
        g["engine"]
        for g in scan_games_folder(str(tmp_path))
        if g["exe_path"].endswith("g.swf")
    ] == ["Flash"]


def _touch(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def test_find_launcher_game_folder_next_to_walkthrough(tmp_path):
    from core.game_scan import find_launcher

    _touch(tmp_path / "DDB" / "Game.exe")
    (tmp_path / "Walkthrough").mkdir()
    _touch(tmp_path / "Walkthrough" / "notes.txt")
    assert find_launcher(str(tmp_path)) == str(tmp_path / "DDB" / "Game.exe")


def test_find_launcher_prefers_subfolder_named_like_title(tmp_path):
    from core.game_scan import find_launcher

    _touch(tmp_path / "DDB" / "Game.exe")
    _touch(tmp_path / "Tools" / "Editor.exe")
    assert find_launcher(str(tmp_path), preferred_title="DDB") == str(
        tmp_path / "DDB" / "Game.exe"
    )


def test_find_launcher_ignores_extra_folders(tmp_path):
    from core.game_scan import find_launcher

    _touch(tmp_path / "Game" / "Game.exe")
    _touch(tmp_path / "Extras" / "Viewer.exe")
    assert find_launcher(str(tmp_path), preferred_title="Other") == str(
        tmp_path / "Game" / "Game.exe"
    )


def test_find_launcher_ambiguous_subfolders_return_empty(tmp_path):
    from core.game_scan import find_launcher

    _touch(tmp_path / "PC" / "Game.exe")
    _touch(tmp_path / "Mac" / "Game.exe")
    assert find_launcher(str(tmp_path), preferred_title="Other") == ""


def test_find_launcher_single_subfolder_unchanged(tmp_path):
    from core.game_scan import find_launcher

    _touch(tmp_path / "Only" / "Game.exe")
    assert find_launcher(str(tmp_path)) == str(tmp_path / "Only" / "Game.exe")


def test_find_launcher_directory_limit(tmp_path, monkeypatch):
    import core.game_scan as game_scan

    monkeypatch.setattr(game_scan, "_MAX_SCANNED_DIRS", 3)
    for index in range(5):
        (tmp_path / f"d{index}").mkdir()
    _touch(tmp_path / "d4" / "Game.exe")
    assert game_scan.find_launcher(str(tmp_path)) == ""


def test_scan_games_folder_finds_launcher_next_to_extra_folder(tmp_path):
    game = tmp_path / "Library" / "Cool Game-1.0"
    _touch(game / "Cool Game" / "Cool.exe")
    _touch(game / "Extras" / "Viewer.exe")
    games = scan_games_folder(str(tmp_path / "Library"))
    assert [g["exe_path"] for g in games] == [str(game / "Cool Game" / "Cool.exe")]


@pytest.mark.parametrize(
    ("name", "title", "expected"),
    [
        ("Game Update_linux.sh", "", True),
        ("Updater.exe", "", True),
        ("update.bat", "", True),
        ("AutoUpdate.exe", "", True),
        ("GameUpdater.exe", "", True),
        ("Patcher.exe", "", True),
        ("UpDater.exe", "", True),
        ("Game.exe", "", False),
        ("Updated.exe", "", False),
        ("Outdated.sh", "", False),
        ("Patch.exe", "", False),
        ("ReUpdated.exe", "", False),
        ("Last Update.exe", "Last Update", False),
    ],
)
def test_is_updater_name(name, title, expected):
    from core.game_scan import is_updater_name

    assert is_updater_name(name, title) is expected


@pytest.mark.parametrize("linux", [True, False])
def test_find_launcher_demotes_updater_files(tmp_path, monkeypatch, linux):
    import core.game_scan as game_scan

    monkeypatch.setattr(game_scan, "is_linux", lambda: linux)

    # Updater script beside Windows exe: exe wins on both Linux and Windows,
    # while list_launcher_files still keeps the updater for manual choice.
    script_dir = tmp_path / "script_case" / "0.1"
    _touch(script_dir / "Game.exe")
    _touch(script_dir / "Game Update_linux.sh")
    assert game_scan.find_launcher(str(script_dir)) == str(script_dir / "Game.exe")
    assert "Game Update_linux.sh" in game_scan.list_launcher_files(str(script_dir))

    # Native launcher still wins on Linux; Windows prefers .exe.
    native_dir = tmp_path / "native_case" / "0.1"
    _touch(native_dir / "Game.exe")
    _touch(native_dir / "Game.sh")
    _touch(native_dir / "Game Update_linux.sh")
    expected_native = "Game.sh" if linux else "Game.exe"
    assert game_scan.find_launcher(str(native_dir)) == str(native_dir / expected_native)

    # Updater exe next to game exe with no title: regular exe wins.
    win_dir = tmp_path / "win_case" / "0.1"
    _touch(win_dir / "Game.exe")
    _touch(win_dir / "Game Update.exe")
    assert game_scan.find_launcher(str(win_dir)) == str(win_dir / "Game.exe")

    # Folder with only an updater still picks it.
    only_dir = tmp_path / "only_case" / "0.1"
    _touch(only_dir / "Updater.exe")
    assert game_scan.find_launcher(str(only_dir)) == str(only_dir / "Updater.exe")

    # Subfolder holding only an updater loses to subfolder holding a regular launcher.
    sub_dir = tmp_path / "sub_case" / "0.1"
    _touch(sub_dir / "Game" / "Game.exe")
    _touch(sub_dir / "Updater" / "Updater.exe")
    assert game_scan.find_launcher(str(sub_dir)) == str(sub_dir / "Game" / "Game.exe")

    # Updater at the root loses to a regular launcher in a subfolder.
    root_dir = tmp_path / "root_case" / "0.1"
    _touch(root_dir / "Update.bat")
    _touch(root_dir / "Game" / "Game.exe")
    assert game_scan.find_launcher(str(root_dir), depth=4) == str(
        root_dir / "Game" / "Game.exe"
    )

    # Root updater stays the pick when subfolders hold only updaters.
    root_only_dir = tmp_path / "root_only_case" / "0.1"
    _touch(root_only_dir / "Update.bat")
    _touch(root_only_dir / "Tools" / "Patcher.exe")
    assert game_scan.find_launcher(str(root_only_dir), depth=4) == str(
        root_only_dir / "Update.bat"
    )

    # Game title containing the updater word exempts the matching launcher.
    title_dir = tmp_path / "title_case" / "0.1"
    _touch(title_dir / "Last Update.exe")
    _touch(title_dir / "Game.exe")
    assert game_scan.find_launcher(
        str(title_dir), preferred_title="Last Update"
    ) == str(title_dir / "Last Update.exe")


@pytest.mark.parametrize(
    ("names", "engine"),
    [
        (["RPG_RT.exe", "RPG_RT.ldb", "RPG_RT.lmt"], "RPGM"),
        (["rpg_rt.exe", "rpg_rt.LDB", "RPG_RT.LMT"], "RPGM"),
        (["RPG_RT.exe", "RPG_RT.ldb"], ""),
    ],
)
def test_rpg_maker_2000_2003_folders_are_rpgm(tmp_path, names, engine):
    from core.easyrpg import is_rm2k_folder
    from core.game_scan import detect_engine, inspect_game_path

    for name in names:
        (tmp_path / name).write_bytes(b"x")
    exe = tmp_path / names[0]
    assert detect_engine(str(tmp_path), str(exe)) == engine
    assert inspect_game_path(str(exe))["engine"] == engine
    assert is_rm2k_folder(str(tmp_path)) is (engine == "RPGM")


def test_rpg_maker_2000_2003_import_picks_rpg_rt_over_tools(tmp_path):
    """A 2000/2003 folder often holds a config tool or RTP installer too."""
    game = tmp_path / "Library" / "My Rpg"
    for name in (
        "Config.exe",
        "Harmony.dll",
        "RPG_RT.exe",
        "RPG_RT.ldb",
        "RPG_RT.lmt",
        "Ultimate.exe",
    ):
        _touch(game / name)
    games = scan_games_folder(str(tmp_path / "Library"))
    assert [(g["exe_path"], g["engine"]) for g in games] == [
        (str(game / "RPG_RT.exe"), "RPGM")
    ]


def test_dynrpg_folders(tmp_path):
    from core.easyrpg import uses_dynrpg

    assert not uses_dynrpg(str(tmp_path))
    (tmp_path / "DynPlugins").write_text("a file, not a folder")
    assert not uses_dynrpg(str(tmp_path))
    (tmp_path / "DynPlugins").unlink()
    (tmp_path / "dynplugins").mkdir()
    assert uses_dynrpg(str(tmp_path))
    other = tmp_path / "other"
    other.mkdir()
    (other / "DynLoader.DLL").write_bytes(b"x")
    assert uses_dynrpg(str(other))
    assert not uses_dynrpg(str(tmp_path / "missing"))


def test_scan_returns_the_games_own_folder(tmp_path):
    folder = tmp_path / "Quest" / "build"
    folder.mkdir(parents=True)
    (folder / "Quest.exe").touch()
    (game,) = scan_games_folder(str(tmp_path))
    assert game["exe_path"] == str(folder / "Quest.exe")
    assert game["folder"] == str(tmp_path / "Quest")


def test_scan_knows_a_copy_only_by_folder_name_and_launch_file(tmp_path):
    library, source = tmp_path / "Library", tmp_path / "old"
    for folder in (
        library / "Same" / "build",
        source / "Same" / "build",
        library / "Other",
        source / "Other",
        source / "New",
    ):
        folder.mkdir(parents=True)
    for path in (
        library / "Same" / "build" / "Game.exe",
        source / "Same" / "build" / "Game.exe",
        library / "Other" / "A.exe",
        source / "Other" / "B.exe",
        source / "New" / "Game.exe",
    ):
        path.touch()
    api = Api()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    add_game("Same", str(library / "Same" / "build" / "Game.exe"))
    add_game("Other", str(library / "Other" / "A.exe"))

    def copies(folder):
        games = api.scan_games_folder(str(folder))["games"]
        return {
            game["title"]: (game["in_library"], game["copy_in_library"])
            for game in games
        }

    assert copies(source) == {
        "New": (False, False),
        "Other": (False, False),
        "Same": (False, True),
    }
    assert copies(library) == {"Other": (True, False), "Same": (True, False)}


def test_scan_with_a_pattern_knows_library_games_and_copies(tmp_path):
    library, source = tmp_path / "Library", tmp_path / "old"
    copied = os.path.join("Dev", "Quest", "0.8", "Game.exe")
    known = os.path.join("Dev", "Tale", "1.0", "Game.exe")
    # The same version folder and launch file as the copied game.
    other = os.path.join("Studio", "Once", "0.8", "Game.exe")
    for path in (library / copied, source / copied, source / known, source / other):
        path.parent.mkdir(parents=True)
        path.touch()
    api = Api()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    add_game("Quest", str(library / copied))
    add_game("Tale", str(source / known))

    result = api.scan_games_folder(str(source), " {creator}/{title}/{version} ")

    assert result["root"] == str(source)
    assert {
        game["title"]: (game["in_library"], game["copy_in_library"])
        for game in result["games"]
    } == {"Quest": (False, True), "Tale": (True, False), "Once": (False, False)}


def test_pattern_fields_are_only_sent_with_a_pattern(tmp_path):
    (tmp_path / "Dev" / "Quest").mkdir(parents=True)
    (tmp_path / "Dev" / "Quest" / "Quest.exe").touch()
    api = Api()
    fields = {"developer", "fits_pattern", "match_folder", "older_version"}
    for pattern in ("", "  "):
        (game,) = api.scan_games_folder(str(tmp_path), pattern)["games"]
        assert not fields & set(game)
    (game,) = api.scan_games_folder(str(tmp_path), "{creator}/{title}")["games"]
    assert fields <= set(game)


def test_a_developer_from_a_folder_is_kept_when_a_site_is_linked(tmp_path):
    from core.database import get_game
    from core.sources.resolve import apply_choice_detailed

    api = Api()
    stored = {}
    for developer in ("Studio_ One", ""):
        exe = tmp_path / (developer or "none") / "Game.exe"
        exe.parent.mkdir()
        exe.touch()
        added = api.add_game(
            title=f"Game {developer}",
            exe_path=str(exe),
            developer=developer,
            fetch_metadata=False,
        )
        row = get_game(added["id"])
        assert row is not None and row["developer"] == developer
        updates, _accepted = apply_choice_detailed(row, {"developer": "Studio: One"})
        stored[developer] = updates.get("developer", row["developer"])
    assert stored == {"Studio_ One": "Studio_ One", "": "Studio: One"}


def test_a_launch_file_outside_the_folder_is_no_copy(tmp_path, monkeypatch):
    # A Windows junction inside the game folder can lead to another drive.
    library, source = tmp_path / "Library", tmp_path / "old"
    for folder in (library / "Shared", source / "Shared", source / "Game"):
        folder.mkdir(parents=True)
    (library / "Shared" / "Game.exe").touch()
    (source / "Shared" / "Game.exe").touch()
    api = Api()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    add_game("Shared", str(library / "Shared" / "Game.exe"))
    row = {
        "title": "Game",
        "version": "",
        "engine": "",
        "exe_path": str(source / "Shared" / "Game.exe"),
        "folder": str(source / "Game"),
    }
    monkeypatch.setattr("core.game_scan.scan_games_folder", lambda _root: [row])

    (game,) = api.scan_games_folder(str(source))["games"]
    assert game["copy_in_library"] is False
