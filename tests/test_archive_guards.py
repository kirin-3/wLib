# SPDX-License-Identifier: GPL-3.0-or-later
"""The checks between an archive or an update and the user's other files."""

import os
from pathlib import Path
from typing import Any

import pytest

import core.archive_install as ai
from core.archive_install import ArchiveSafetyError, can_remove_old_folder
from core.archive_volumes import volume_set


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """A home folder with a library, Downloads and two installs of one game."""
    home = tmp_path / "home"
    old = home / "Games" / "Game" / "1.0"
    for folder in (old, home / "Games" / "Game" / "2.0", home / "Downloads"):
        folder.mkdir(parents=True)
    (old / "Game.exe").write_text("x")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _reason(folder: object, **changes: Any) -> str:
    arguments = {"new_destination": "", **changes}
    result = can_remove_old_folder(str(folder), **arguments)
    assert result["removable"] is (result["reason"] == "")
    return str(result["reason"])


def test_an_old_install_can_be_removed(folders):
    old = folders / "Games" / "Game" / "1.0"
    assert (
        _reason(
            old,
            new_destination=str(folders / "Games" / "Game" / "2.0"),
            library_folders=[str(folders / "Games")],
            downloads_folder=str(folders / "Downloads"),
            other_paths=["", str(folders / "Games" / "Other" / "Other.exe")],
            old_exe=str(old / "Game.exe"),
        )
        == ""
    )


# Each folder here is wrong for one reason only, so no other check can stand in
# for the one that is meant.
def test_a_folder_with_other_files_is_never_removed(folders):
    games = folders / "Games"
    downloads = folders / "Downloads"
    assert "unknown" in _reason("")
    assert "remove a drive root" in _reason(os.path.abspath(os.sep))
    assert "remove your home folder" in _reason(folders)
    assert "contains your home folder" in _reason(folders.parent)
    assert "remove the library folder" in _reason(games, library_folders=[str(games)])
    assert "contains a library folder" in _reason(
        games, library_folders=[str(games / "Game")]
    )
    assert "remove the Downloads folder" in _reason(
        downloads, downloads_folder=str(downloads)
    )
    assert "contains the Downloads folder" in _reason(
        games, downloads_folder=str(games / "Game")
    )
    assert "parent of the new install" in _reason(
        games / "Game", new_destination=str(games / "Game" / "2.0")
    )
    assert "another library game" in _reason(
        games / "Game", other_paths=[str(games / "Game" / "2.0" / "Game.exe")]
    )
    assert "missing" in _reason(games / "Gone")


def test_the_old_folder_must_still_hold_the_game(folders):
    old = folders / "Games" / "Game" / "1.0"
    exe = old / "Game.exe"
    elsewhere = folders / "Games" / "Game" / "2.0" / "Game.exe"
    elsewhere.write_text("x")
    assert _reason(old, old_exe=str(exe)) == ""
    # The executable exists, but in another folder.
    assert "executable" in _reason(old, old_exe=str(elsewhere))
    exe.unlink()
    assert "executable" in _reason(old, old_exe=str(exe))


def test_a_folder_name_is_not_a_prefix(tmp_path):
    """`Game 2` is not inside `Game`, though its path starts the same."""
    game, second = str(tmp_path / "Game"), str(tmp_path / "Game 2")
    assert not ai.is_within_real(second, game)
    assert ai.is_within_real(os.path.join(game, "data"), game)
    # A drive root already ends with the separator.
    assert ai.is_within_real(game, os.path.abspath(os.sep))
    assert ai.relative_inside(second, game) is None
    assert ai.relative_inside(os.path.join(game, "data"), game) == "data"

    assert ai._target_inside_staging(game, "data") == os.path.join(game, "data")
    with pytest.raises(ArchiveSafetyError):
        ai._target_inside_staging(game, "../Game 2/evil.txt")


def test_saves_outside_the_old_folder_are_not_carried_over(tmp_path):
    game, second = tmp_path / "Game", tmp_path / "Game 2"
    assert ai.override_relpath(str(game / "saves"), str(game)) == "saves"
    assert ai.override_relpath(str(game), str(game)) == "."
    assert ai.override_relpath(str(second / "saves"), str(game)) is None
    assert ai.override_relpath("", str(game)) is None


@pytest.mark.skipif(os.name == "nt", reason="needs the right to make symlinks")
def test_a_link_to_a_folder_with_a_longer_name_is_outside(tmp_path):
    staging = tmp_path / "staging"
    (tmp_path / "staging-2").mkdir()
    staging.mkdir()
    (staging / "link").symlink_to(tmp_path / "staging-2")
    with pytest.raises(ArchiveSafetyError, match="outside"):
        ai.check_symlinks_inside_staging(str(staging))


@pytest.mark.parametrize("name", ["con", "Con.txt", "nul"])
def test_reserved_names_are_found_in_any_case(name):
    assert ai.sanitize_path_segment(name) == f"_{name}"


@pytest.mark.parametrize(
    ("links", "entries", "message"),
    [
        # The folder just above the archive, without anything after it.
        ([("link", "..", False)], ["link"], "outside"),
        # A link at the top of the archive.
        ([("link", "data", False)], ["data/a", "link/b"], "through a link"),
        # A link listed with Windows separators or a leading "./".
        ([("a\\link", "data", False)], ["a/link/b"], "through a link"),
        ([("./link", "data", False)], ["link/b"], "through a link"),
    ],
)
def test_listed_links_that_reach_outside_are_refused(links, entries, message):
    with pytest.raises(ArchiveSafetyError, match=message):
        ai.check_archive_links_safe(links, entries)


@pytest.mark.parametrize(
    ("first", "size", "second", "finished"),
    [
        ("G.part1.rar", 5, "G.part2.rar", True),
        # Parts of one size probably continue, but a spanned zip names its last.
        ("G.part1.rar", 4, "G.part2.rar", False),
        ("G.z01", 4, "G.zip", True),
    ],
)
def test_a_split_archive_is_offered_once_its_parts_are_done(
    tmp_path: Path, first, size, second, finished
):
    now = 1_000_000.0
    for name, length in ((first, size), (second, 4)):
        (tmp_path / name).write_bytes(b"x" * length)
        os.utime(tmp_path / name, (now - 60, now - 60))
    volumes = volume_set(str(tmp_path / first))
    assert volumes is not None
    assert ai._volume_set_finished(volumes, set(), now) is finished
    if not finished:
        return
    # The next part of this archive is on its way; another archive's is not.
    following = first.lower().replace("1", "3")
    assert not ai._volume_set_finished(volumes, {following}, now)
    assert ai._volume_set_finished(volumes, {"x" + following}, now)
    os.utime(tmp_path / second, (now - 5, now - 5))
    assert not ai._volume_set_finished(volumes, set(), now)


@pytest.mark.parametrize(
    ("label", "name", "matches"),
    [
        ("Walkthrough Mod", "Walkthrough-1.0.zip", True),
        ("Mod Download", "Mod-Download.zip", False),
        # Three of four words are enough, two of three are not.
        ("Better Gallery Unlock Plus", "Better-Unlock-Gallery-1.0.zip", True),
        ("Better Gallery Unlock", "Better-Unlock-1.0.zip", False),
    ],
)
def test_a_mod_file_is_matched_by_the_words_of_its_label(label, name, matches):
    assert ai._mod_label_matches(label, name) is matches


@pytest.mark.parametrize(
    ("version", "latest", "expected"),
    [("1.0", "v1.0", True), ("1.0", "1.1", False), ("", "", False), ("", "1.0", False)],
)
def test_an_unknown_version_is_never_the_latest(monkeypatch, version, latest, expected):
    monkeypatch.setattr(ai, "_latest_version", lambda _game: latest)
    assert ai.is_latest_version({}, version) is expected
