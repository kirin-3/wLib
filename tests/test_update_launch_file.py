# SPDX-License-Identifier: GPL-3.0-or-later
"""An update starts the file that the previous version started, in any subfolder."""

import os
import zipfile
from pathlib import Path

import pytest

import core.database as database
from core.archive_install import install_archive

PATTERN = "{title}/{version}"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "update-launch.db"))
    database.init_db()
    folder = tmp_path / "lib"
    folder.mkdir()
    return folder


def _install(lib: Path, version: str, files: list[str], **options: object):
    archive = lib.parent / f"Title-{version}.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for name in files:
            handle.writestr(name, f"{version} {name}")
    return install_archive(
        str(archive),
        **{  # pyright: ignore[reportArgumentType]
            "library_folder": str(lib),
            "pattern": PATTERN,
            "title": "Title",
            "version": version,
            **options,
        },
    )


def _game_with(lib: Path, files: list[str], choice: str) -> int:
    game_id = int(str(_install(lib, "1.0", files)["game_id"]))
    exe = lib / "Title" / "1.0" / choice
    assert exe.is_file()
    _ = database.update_game(game_id, {"exe_path": str(exe)})
    return game_id


def _exe(game_id: int) -> str:
    return str((database.get_game(game_id) or {})["exe_path"])


@pytest.mark.parametrize(
    ("files", "choice"),
    [
        (["Launcher.exe", "bin/Title.exe", "data/a"], "bin/Title.exe"),
        (["win32/Title.exe", "win64/Title.exe"], "win64/Title.exe"),
        (
            ["Title.exe", "Title/Binaries/Win64/Title-Shipping.exe", "Engine/x"],
            "Title/Binaries/Win64/Title-Shipping.exe",
        ),
        (
            ["readme.txt", "Title/Title.exe", "Title/Title_DX9.exe"],
            "Title/Title_DX9.exe",
        ),
        (["Title.exe", "Title_DX9.exe", "data/a"], "Title_DX9.exe"),
    ],
)
@pytest.mark.parametrize("pattern", [PATTERN, "{title}"])
def test_update_starts_the_same_file(lib, files, choice, pattern):
    first = _install(lib, "1.0", files, pattern=pattern)
    game_id = int(str(first["game_id"]))
    old = Path(str(first["destination"]))
    _ = database.update_game(game_id, {"exe_path": str(old / choice)})

    result = _install(lib, "2.0", files, game_id=game_id, pattern=pattern)

    new = Path(str(result["destination"]))
    assert _exe(game_id) == str(new / choice)
    assert (new / choice).read_text() == f"2.0 {choice}"
    assert result["removed_old"] is True


def test_saves_stay_beside_the_game_that_starts(lib):
    files = ["Launcher.exe", "game/Game.exe", "game/www/data/System.json"]
    game_id = _game_with(lib, files, "game/Game.exe")
    save = lib / "Title" / "1.0" / "game" / "www" / "save" / "file1.rpgsave"
    save.parent.mkdir()
    _ = save.write_text("progress")

    _ = _install(lib, "2.0", files, game_id=game_id)

    new = lib / "Title" / "2.0"
    carried = new / "game" / "www" / "save" / "file1.rpgsave"
    assert _exe(game_id) == str(new / "game" / "Game.exe")
    assert carried.read_text() == "progress"
    assert not (new / "www").exists()


def test_file_is_found_when_the_archive_lost_its_outer_folder(lib):
    game_id = _game_with(
        lib,
        ["readme.txt", "Title-1.0/Launcher.exe", "Title-1.0/bin/Title.exe"],
        "Title-1.0/bin/Title.exe",
    )

    _ = _install(lib, "2.0", ["Launcher.exe", "bin/Title.exe"], game_id=game_id)

    assert _exe(game_id) == str(lib / "Title" / "2.0" / "bin" / "Title.exe")


@pytest.mark.parametrize(
    ("old_files", "choice", "new_files", "expected"),
    [
        (
            ["readme.txt", "Title-1.0/Launcher.exe", "Title-1.0/bin/Title.exe"],
            "Title-1.0/bin/Title.exe",
            ["readme.txt", "Title-2.0/Launcher.exe", "Title-2.0/bin/Title.exe"],
            "Title-2.0/bin/Title.exe",
        ),
        # The longer path wins over the same name in the top folder.
        (
            ["Title.exe", "Title-1.0/bin/Title.exe"],
            "Title-1.0/bin/Title.exe",
            ["Title.exe", "Title-2.0/bin/Title.exe"],
            "Title-2.0/bin/Title.exe",
        ),
        # The archive got an outer folder.
        (
            ["Launcher.exe", "bin/Title.exe"],
            "bin/Title.exe",
            ["readme.txt", "Title-2.0/Launcher.exe", "Title-2.0/bin/Title.exe"],
            "Title-2.0/bin/Title.exe",
        ),
        (
            ["readme.txt", "Title-1.0/Title.exe", "Title-1.0/Title_DX9.exe"],
            "Title-1.0/Title_DX9.exe",
            ["readme.txt", "Title-2.0/Title.exe", "Title-2.0/Title_DX9.exe"],
            "Title-2.0/Title_DX9.exe",
        ),
    ],
)
def test_file_and_saves_follow_a_renamed_outer_folder(
    lib, old_files, choice, new_files, expected
):
    game_id = _game_with(lib, old_files, choice)
    saves = (lib / "Title" / "1.0" / choice).parent / "saves"
    saves.mkdir()
    _ = (saves / "1.sav").write_text("progress")

    result = _install(lib, "2.0", new_files, game_id=game_id)

    exe = lib / "Title" / "2.0" / expected
    assert _exe(game_id) == str(exe)
    assert (exe.parent / "saves" / "1.sav").read_text() == "progress"
    assert result["removed_old"] is True


def test_same_path_in_two_folders_is_not_guessed(tmp_path):
    from core.archive_install import _pick_exe

    for name in ("Launcher.exe", "A/bin/Title.exe", "B/bin/Title.exe"):
        path = tmp_path / "new" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(name)
    old = tmp_path / "old"

    picked = _pick_exe(
        str(tmp_path / "new"), str(old / "C" / "bin" / "Title.exe"), str(old)
    )

    assert picked == str(tmp_path / "new" / "Launcher.exe")


def test_game_added_by_hand_keeps_its_file_and_saves(lib):
    # wLib does not know the install folder of this game, only the program's.
    old = lib.parent / "Games" / "Title v1" / "bin"
    (old / "saves").mkdir(parents=True)
    _ = (old / "Title.exe").write_text("1.0")
    _ = (old / "saves" / "1.sav").write_text("progress")
    game_id = database.add_game("Title", str(old / "Title.exe"), version="1.0")
    assert game_id is not None

    _ = _install(lib, "2.0", ["Launcher.exe", "bin/Title.exe"], game_id=int(game_id))

    new = lib / "Title" / "2.0"
    assert _exe(int(game_id)) == str(new / "bin" / "Title.exe")
    assert (new / "bin" / "saves" / "1.sav").read_text() == "progress"


def test_game_added_by_hand_follows_a_renamed_outer_folder(lib):
    old = lib.parent / "Games" / "Title v1" / "bin"
    old.mkdir(parents=True)
    _ = (old / "Title.exe").write_text("1.0")
    game_id = database.add_game("Title", str(old / "Title.exe"), version="1.0")
    assert game_id is not None
    files = ["Launcher.exe", "tools/Title.exe", "Title v2/bin/Title.exe"]

    _ = _install(lib, "2.0", files, game_id=int(game_id))

    new = lib / "Title" / "2.0" / "Title v2" / "bin" / "Title.exe"
    assert _exe(int(game_id)) == str(new)


def test_top_folder_wins_when_the_old_file_was_there(lib):
    game_id = _game_with(lib, ["Title.exe", "b.dat"], "Title.exe")

    _ = _install(lib, "2.0", ["Title.exe", "1.0/Title.exe"], game_id=game_id)

    assert _exe(game_id) == str(lib / "Title" / "2.0" / "Title.exe")


def test_target_beside_the_game_folder_moves_with_the_update(lib):
    files = ["Title/Title.exe", "Extras/Viewer.exe"]
    game_id = _game_with(lib, files, "Title/Title.exe")
    old = lib / "Title" / "1.0"
    viewer = database.add_game_launch_target(
        game_id, "Viewer", str(old / "Extras" / "Viewer.exe")
    )
    assert viewer

    result = _install(lib, "2.0", files, game_id=game_id)

    new = lib / "Title" / "2.0"
    targets = database.list_game_launch_targets(game_id)
    assert [t["exe_path"] for t in targets] == [str(new / "Extras" / "Viewer.exe")]
    assert result["unmoved_targets"] == []
    assert result["removed_old"] is True
    assert not old.exists()


def test_target_that_the_update_lacks_is_listed_and_keeps_the_folder(lib):
    game_id = _game_with(
        lib, ["Title/Title.exe", "Extras/Viewer.exe"], "Title/Title.exe"
    )
    old_viewer = lib / "Title" / "1.0" / "Extras" / "Viewer.exe"
    assert database.add_game_launch_target(game_id, "Viewer", str(old_viewer))

    result = _install(lib, "2.0", ["Title/Title.exe", "c.txt"], game_id=game_id)

    targets = database.list_game_launch_targets(game_id)
    assert [t["exe_path"] for t in targets] == [str(old_viewer)]
    unmoved = result["unmoved_targets"]
    assert isinstance(unmoved, list)
    assert [target["label"] for target in unmoved] == ["Viewer"]
    assert result["removed_old"] is False
    assert old_viewer.is_file()


def _seasons(lib: Path) -> tuple[int, Path]:
    root = lib / "[Dev] Title"
    for season in ("Season 1", "Season 2"):
        (root / season).mkdir(parents=True)
        _ = (root / season / "game.sh").write_text(season)
    game_id = database.add_game(
        "Title", str(root / "Season 1" / "game.sh"), version="1.0", developer="Dev"
    )
    assert game_id is not None
    assert database.add_game_launch_target(
        int(game_id), "Season 2", str(root / "Season 2" / "game.sh")
    )
    return int(game_id), root


def test_archive_with_every_season_replaces_the_whole_folder(lib):
    game_id, root = _seasons(lib)

    result = _install(
        lib,
        "2.0",
        ["Season 1/game.sh", "Season 2/game.sh"],
        game_id=game_id,
        creator="Dev",
        pattern="[{creator}] {title}",
    )

    assert _exe(game_id) == str(root / "Season 1" / "game.sh")
    assert (root / "Season 1" / "game.sh").read_text().startswith("2.0")
    targets = database.list_game_launch_targets(game_id)
    assert [t["exe_path"] for t in targets] == [str(root / "Season 2" / "game.sh")]
    assert (root / "Season 2" / "game.sh").read_text().startswith("2.0")
    assert result["unmoved_targets"] == []
    assert sorted(os.listdir(lib)) == ["[Dev] Title"]


def test_update_of_one_season_leaves_the_other_alone(lib):
    game_id, root = _seasons(lib)

    result = _install(
        lib,
        "2.0",
        ["game.sh", "data.bin"],
        game_id=game_id,
        creator="Dev",
        pattern="[{creator}] {title}/{version}",
    )

    new = root / "2.0" / "game.sh"
    assert _exe(game_id) == str(new)
    assert new.read_text() == "2.0 game.sh"
    targets = database.list_game_launch_targets(game_id)
    assert [t["exe_path"] for t in targets] == [str(root / "Season 2" / "game.sh")]
    assert (root / "Season 2" / "game.sh").read_text() == "Season 2"
    assert result["unmoved_targets"] == []


def test_update_of_a_target_uses_its_own_folder(lib):
    root = lib / "Title"
    for part in ("Ep1", "Ep2"):
        (root / part / "bin").mkdir(parents=True)
        _ = (root / part / "bin" / "Game.sh").write_text(part)
    game_id = database.add_game(
        "Title", str(root / "Ep1" / "bin" / "Game.sh"), version="1.0"
    )
    assert game_id is not None
    target = database.add_game_launch_target(
        int(game_id), "Ep2", str(root / "Ep2" / "bin" / "Game.sh")
    )
    assert target is not None

    _ = _install(
        lib,
        "2.0",
        ["Start.sh", "bin/Game.sh"],
        game_id=int(game_id),
        target_id=target["id"],
    )

    targets = database.list_game_launch_targets(int(game_id))
    assert [t["exe_path"] for t in targets] == [str(root / "2.0" / "bin" / "Game.sh")]
    assert _exe(int(game_id)) == str(root / "Ep1" / "bin" / "Game.sh")
    assert (root / "Ep1" / "bin" / "Game.sh").read_text() == "Ep1"
