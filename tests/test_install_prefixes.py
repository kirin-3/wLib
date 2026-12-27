# SPDX-License-Identifier: GPL-3.0-or-later
"""An update or a version uninstall never deletes the Wine prefix a game uses."""

import os
import sys
import zipfile
from pathlib import Path

import pytest

import core.database as database
from core.archive_install import install_archive
from core.install_prefixes import PREFIX_IN_FOLDER, own_wine_prefixes, prefix_relpath

NEW_FOLDER = "{title}/{version}"
SAME_FOLDER = "{title}"
SAVE = "drive_c/users/me/AppData/save.dat"
FILES = ["Title.exe", "data/a.dat"]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "prefixes.db"))
    database.init_db()
    folder = tmp_path / "lib"
    folder.mkdir()
    database.update_setting("library_folder", str(folder))
    return folder


def _install(
    lib: Path, version: str, files: list[str] = FILES, **options: object
) -> dict[str, object]:
    archive = lib.parent / f"Title-{version}.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for name in files:
            handle.writestr(name, f"{version} {name}")
    return install_archive(
        str(archive),
        **{  # pyright: ignore[reportArgumentType]
            "library_folder": str(lib),
            "pattern": NEW_FOLDER,
            "title": "Title",
            "version": version,
            **options,
        },
    )


def _make_prefix(folder: Path) -> Path:
    save = folder / SAVE
    save.parent.mkdir(parents=True)
    _ = save.write_text("progress")
    _ = (folder / "system.reg").write_text("WINE REGISTRY Version 2")
    return folder


def _game(lib: Path, pattern: str, fields: dict[str, object], prefix="pfx"):
    first = _install(lib, "1.0", pattern=pattern)
    game_id, root = int(str(first["game_id"])), Path(str(first["destination"]))
    path = _make_prefix(root / prefix)
    given = {key: str(value).format(prefix=path) for key, value in fields.items()}
    _ = database.update_game(game_id, given)
    return game_id, root, path


def _row(game_id: int) -> dict[str, object]:
    row = database.get_game(game_id)
    assert row is not None
    return row


SETTINGS = [
    {"custom_prefix": "{prefix}"},
    {"command_line_args": "WINEPREFIX={prefix} %command%"},
]


@pytest.mark.skipif(sys.platform == "win32", reason="Wine prefixes are Linux only")
@pytest.mark.parametrize("fields", SETTINGS)
def test_update_keeps_the_old_folder_with_the_prefix(lib, fields):
    game_id, old, prefix = _game(lib, NEW_FOLDER, fields)

    result = _install(lib, "2.0", game_id=game_id, remove_old=True)

    assert result["removed_old"] is False
    assert result["kept_old_folder_reason"] == PREFIX_IN_FOLDER
    assert (prefix / SAVE).read_text() == "progress"
    assert own_wine_prefixes(_row(game_id)) == [str(prefix)]
    assert _row(game_id)["exe_path"] == str(lib / "Title" / "2.0" / "Title.exe")
    # The prefix stays in use, so nothing of it is copied as an added file.
    assert result["added_files_kept"] == 0
    assert old.is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="Wine prefixes are Linux only")
@pytest.mark.parametrize("fields", SETTINGS)
@pytest.mark.parametrize("remove_old", [True, False])
def test_same_folder_update_moves_the_prefix_to_its_old_path(lib, fields, remove_old):
    game_id, root, prefix = _game(lib, SAME_FOLDER, fields, "wine/pfx")
    _ = (root / "added.txt").write_text("mine")

    result = _install(
        lib, "2.0", game_id=game_id, pattern=SAME_FOLDER, remove_old=remove_old
    )

    assert (root / "Title.exe").read_text() == "2.0 Title.exe"
    assert (prefix / SAVE).read_text() == "progress"
    assert own_wine_prefixes(_row(game_id)) == [str(prefix)]
    assert result["added_files_kept"] == 1
    assert result["removed_old"] is remove_old
    backups = [entry for entry in lib.iterdir() if ".wlib-old-" in entry.name]
    assert len(backups) == (0 if remove_old else 1)
    assert not any((backup / "wine" / "pfx").exists() for backup in backups)


def test_same_folder_update_keeps_the_backup_when_the_prefix_cannot_move(lib):
    game_id, root, prefix = _game(lib, SAME_FOLDER, {"custom_prefix": "{prefix}"})

    result = _install(
        lib, "2.0", [*FILES, "pfx/readme.txt"], game_id=game_id, pattern=SAME_FOLDER
    )

    assert result["success"] is True
    assert result["removed_old"] is False
    kept = Path(str(_row(game_id)["custom_prefix"]))
    assert kept != prefix
    assert (kept / SAVE).read_text() == "progress"
    assert str(kept) in str(result["kept_old_folder_reason"])
    assert (root / "pfx" / "readme.txt").is_file()


def test_saves_folder_follows_a_prefix_that_cannot_move(lib):
    game_id, _root, prefix = _game(lib, SAME_FOLDER, {"custom_prefix": "{prefix}"})
    saves = (prefix / SAVE).parent
    _ = database.update_game(game_id, {"save_path_override": str(saves)})

    _ = _install(
        lib, "2.0", [*FILES, "pfx/readme.txt"], game_id=game_id, pattern=SAME_FOLDER
    )

    kept = Path(str(_row(game_id)["custom_prefix"]))
    now = Path(str(_row(game_id)["save_path_override"]))
    assert now == kept / saves.relative_to(prefix)
    assert (now / "save.dat").read_text() == "progress"


@pytest.mark.skipif(sys.platform == "win32", reason="Wine prefixes are Linux only")
@pytest.mark.parametrize(
    ("custom", "argument"),
    [
        ("{lib}/Title/wine/pfx", "{link}/Title/wine/pfx"),
        ("{link}/Title/wine/pfx", "{lib}/Title/wine/pfx"),
        ("{lib}/Title/wine", "{lib}/Title/wine/pfx"),
        ("{lib}/Title/wine/pfx", "{lib}/Title/wine"),
    ],
)
@pytest.mark.parametrize("blocked", [False, True])
def test_two_settings_for_one_prefix(lib, custom, argument, blocked):
    link = lib.parent / "link"
    link.symlink_to(lib)
    places = {"lib": lib, "link": link}
    fields: dict[str, object] = {
        "custom_prefix": custom.format(**places),
        "command_line_args": f"WINEPREFIX={argument.format(**places)} %command%",
    }
    game_id, _root, prefix = _game(lib, SAME_FOLDER, fields, "wine/pfx")
    files = [*FILES, "wine/pfx/readme.txt"] if blocked else FILES

    result = _install(lib, "2.0", files, game_id=game_id, pattern=SAME_FOLDER)

    now = str(_row(game_id)["custom_prefix"])
    assert (now == fields["custom_prefix"]) is not blocked
    inside = SAVE if now.endswith("pfx") else f"pfx/{SAVE}"
    assert (Path(now) / inside).read_text() == "progress"
    assert result["removed_old"] is not blocked
    if not blocked:
        assert (prefix / SAVE).is_file()
        assert result["kept_old_folder_reason"] == ""


def test_failed_same_folder_update_puts_the_prefix_back(lib, monkeypatch):
    game_id, root, prefix = _game(lib, SAME_FOLDER, {"custom_prefix": "{prefix}"})

    def fail(*_args: object, **_kwargs: object):
        raise OSError("database is locked")

    monkeypatch.setattr(database, "update_game", fail)
    with pytest.raises(Exception, match="previous version was restored"):
        _ = _install(lib, "2.0", game_id=game_id, pattern=SAME_FOLDER)

    assert (root / "Title.exe").read_text() == "1.0 Title.exe"
    assert (prefix / SAVE).read_text() == "progress"


@pytest.mark.parametrize("pattern", [NEW_FOLDER, SAME_FOLDER])
def test_saves_folder_in_the_prefix_stays_there(lib, pattern):
    game_id, _root, prefix = _game(lib, pattern, {"custom_prefix": "{prefix}"})
    saves = (prefix / SAVE).parent
    _ = database.update_game(game_id, {"save_path_override": str(saves)})

    _ = _install(lib, "2.0", game_id=game_id, pattern=pattern)

    assert _row(game_id)["save_path_override"] == str(saves)
    assert _row(game_id)["custom_prefix"] == str(prefix)
    assert (saves / "save.dat").read_text() == "progress"
    copies = [path for path in lib.rglob("save.dat")]
    assert copies == [saves / "save.dat"]


@pytest.mark.parametrize("fields", [{}, {"custom_prefix": "{prefix}-gone"}])
def test_update_removes_the_old_folder_without_a_prefix_in_use(lib, fields):
    game_id, old, _prefix = _game(lib, NEW_FOLDER, fields)

    result = _install(lib, "2.0", game_id=game_id, keep_added_files=False)

    assert result["removed_old"] is True
    assert not old.exists()


def test_prefix_beside_the_install_folder_does_not_count(lib):
    game_id = int(str(_install(lib, "1.0")["game_id"]))
    prefix = _make_prefix(lib / "Title" / "pfx")
    _ = database.update_game(game_id, {"custom_prefix": str(prefix)})

    result = _install(lib, "2.0", game_id=game_id)

    assert result["removed_old"] is True
    assert (prefix / SAVE).is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_link_to_a_prefix_elsewhere_counts(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    outside = _make_prefix(tmp_path / "prefixes" / "one")
    (game / "pfx").symlink_to(outside)

    assert prefix_relpath(str(game / "pfx"), str(game)) == "pfx"
    assert prefix_relpath(str(outside), str(game)) is None
    assert prefix_relpath(str(game) + os.sep, str(game)) == ""


def test_update_window_says_why_the_old_folder_stays(lib):
    from core.api import Api

    game_id, _old, prefix = _game(
        lib, NEW_FOLDER, {"custom_prefix": "{prefix}", "latest_version": "2.0"}
    )
    archive = lib.parent / "Title-2.0.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("Title.exe", "2.0")
    database.update_setting("library_folder_pattern", NEW_FOLDER)
    api = Api()

    info = api.inspect_archive(str(archive), game_id)
    added = api.get_added_game_files(game_id)

    assert info["removable"] is False
    assert info["remove_reason"] == PREFIX_IN_FOLDER
    assert (added["status"], added["count"], added["not_kept_count"]) == ("ok", 0, 0)
    assert prefix.is_dir()


def _hooks():
    from core.game_files import UninstallHooks

    return UninstallHooks(
        running=lambda _game_id: False,
        busy=lambda _game_id: "",
        saves_folder=lambda _game_id: "",
        reserve=lambda _game_id: None,
        release=lambda _game_id: None,
        backup_saves=lambda _game_id: None,
        backup_save_files=lambda _game_id, _folder, _files=None: None,
        remove_entry=lambda _game_id: None,
    )


def _with_kept_version(lib: Path, prefix_in: str) -> tuple[int, int, Path]:
    game_id = int(str(_install(lib, "1.0")["game_id"]))
    _ = _install(lib, "2.0", game_id=game_id, old_version="keep")
    prefix = _make_prefix(lib / "Title" / prefix_in / "pfx")
    _ = database.update_game(game_id, {"custom_prefix": str(prefix)})
    (kept,) = database.list_game_launch_targets(game_id)
    return game_id, kept["id"], prefix


def _uninstall(game_id: int, target_id: int | None) -> dict[str, object]:
    from core.game_files import run_uninstall

    (result,) = run_uninstall(
        [game_id],
        {},
        target_id=target_id,
        backup=False,
        remove_from_library=False,
        hooks=_hooks(),
    )
    return result


def test_removing_a_version_leaves_the_prefix_that_the_game_uses(lib):
    from core.game_files import plan_uninstall

    game_id, version, prefix = _with_kept_version(lib, "1.0")

    (plan,) = plan_uninstall([game_id], {}, _hooks(), target_id=version)
    result = _uninstall(game_id, version)

    assert plan["removable"] is False
    assert plan["reason"] == PREFIX_IN_FOLDER
    assert result["success"] is False
    assert result["error"] == PREFIX_IN_FOLDER
    assert (prefix / SAVE).read_text() == "progress"
    assert [t["id"] for t in database.list_game_launch_targets(game_id)] == [version]


def test_removing_a_version_ignores_a_prefix_in_another_version(lib):
    game_id, version, prefix = _with_kept_version(lib, "2.0")

    assert _uninstall(game_id, version)["success"] is True

    assert (prefix / SAVE).is_file()
    assert not (lib / "Title" / "1.0").exists()
    assert database.list_game_launch_targets(game_id) == []


@pytest.mark.parametrize("prefix_in", ["1.0", "2.0"])
def test_uninstalling_the_whole_game_takes_the_prefix_along(lib, prefix_in):
    game_id, _version, prefix = _with_kept_version(lib, prefix_in)

    assert _uninstall(game_id, None)["success"] is True

    assert not prefix.exists()
    assert not (lib / "Title" / "1.0").exists()
    assert not (lib / "Title" / "2.0").exists()


def test_automatic_cleanup_names_the_prefix_as_the_reason(lib):
    from core.game_files import prune_kept_versions

    game_id, _version, prefix = _with_kept_version(lib, "1.0")

    pruned, notes = prune_kept_versions(game_id, 0)

    assert pruned == []
    assert len(notes) == 1
    assert PREFIX_IN_FOLDER in notes[0]
    assert (prefix / SAVE).is_file()
