# SPDX-License-Identifier: GPL-3.0-or-later
"""Installs of a game that is one launch file (install-single-file-games)."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from core import archive_install as ai
from core import database as db
from core import game_mods_staging as gms
from core import game_mods as gm
from core.added_files import LIST_FILE
from core.archive_install import ArchiveInstallError, InstallCancelled, install_archive
from core.downloads import roots

JOB = "0123456789abcdef0123456789abcdef"
PATTERN = "{title}/{version}"


@pytest.fixture
def library(tmp_path: Path) -> Path:
    folder = tmp_path / "games"
    folder.mkdir()
    db.init_db()
    db.update_setting("library_folder", str(folder))
    return folder


def _file(folder: Path, name: str = "Game.exe", data: bytes = b"MZ new") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    _ = path.write_bytes(data)
    return path


def _install(library: Path, source: Path, **options: object) -> dict[str, object]:
    values: dict[str, object] = {
        "library_folder": str(library),
        "pattern": PATTERN,
        "title": "Game",
        "version": "1.0",
        "source_kind": "file",
        **options,
    }
    return install_archive(str(source), **values)  # pyright: ignore[reportArgumentType]


def _files(folder: Path) -> set[str]:
    return {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file() and path.name != LIST_FILE
    }


def _leftovers(library: Path) -> list[str]:
    return [p.name for p in library.iterdir() if p.name.startswith(".wlib-staging")]


def _installed(library: Path, tmp_path: Path, version: str = "0.9") -> int:
    source = _file(tmp_path / "first", data=b"MZ old")
    result = _install(library, source, version=version)
    return int(str(result["game_id"]))


# --- New game ----------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["Game.exe", "GAME.EXE", "My Game.swf", "Game.jar", "Story.html", "a.htm"]
)
def test_new_game_starts_the_file(library: Path, tmp_path: Path, name: str) -> None:
    source = _file(tmp_path / "in", name)
    result = _install(library, source)
    folder = library / "Game" / "1.0"
    assert _files(folder) == {name}
    assert result["exe_path"] == str(folder / name)
    assert result["needs_executable"] is False
    (game,) = db.get_all_games()
    assert game["exe_path"] == str(folder / name) and game["version"] == "1.0"
    assert source.exists() and (folder / LIST_FILE).exists()


@pytest.mark.parametrize(
    "name", ["Updater.exe", "python.exe", "unins000.exe", "readme.html"]
)
@pytest.mark.parametrize("update", [False, True])
def test_a_helpers_name_is_the_game_here(
    library: Path, tmp_path: Path, name: str, update: bool
) -> None:
    options = {"game_id": _installed(library, tmp_path)} if update else {}
    result = _install(library, _file(tmp_path / "in", name), **options)
    assert os.path.basename(str(result["exe_path"])) == name
    assert db.get_all_games()[0]["exe_path"] == result["exe_path"]


def test_the_path_decides_the_kind(library: Path, tmp_path: Path) -> None:
    result = _install(library, _file(tmp_path / "in"), source_kind="archive")
    assert os.path.basename(str(result["exe_path"])) == "Game.exe"
    archive = tmp_path / "Other.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Inside.exe", b"MZ")
    result = _install(library, archive, title="Other", source_kind="file")
    assert os.path.basename(str(result["exe_path"])) == "Inside.exe"


def test_a_chosen_launch_file_is_ignored(library: Path, tmp_path: Path) -> None:
    result = _install(library, _file(tmp_path / "in"), exe_relpath="Other.exe")
    assert os.path.basename(str(result["exe_path"])) == "Game.exe"


@pytest.mark.parametrize("name", ["Game.apk", "Game.sh", "Game", "Game.txt"])
def test_other_types_are_refused(library: Path, tmp_path: Path, name: str) -> None:
    with pytest.raises(ArchiveInstallError, match=r"\.exe.*\.html or \.htm"):
        _ = _install(library, _file(tmp_path / "in", name))
    assert db.get_all_games() == [] and list(library.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "engine"), [("G.swf", "Flash"), ("G.html", "HTML"), ("G.exe", "")]
)
def test_engine_in_the_folder_pattern(
    library: Path, tmp_path: Path, name: str, engine: str
) -> None:
    result = _install(
        library, _file(tmp_path / "in", name), pattern="{engine}/{title}/{version}"
    )
    parts = [part for part in (engine, "Game", "1.0", name) if part]
    assert result["exe_path"] == str(library.joinpath(*parts))
    assert (db.get_all_games()[0]["engine"] or "") == engine


@pytest.mark.skipif(sys.platform == "win32", reason="Linux only")
def test_appimage_becomes_executable(library: Path, tmp_path: Path) -> None:
    source = _file(tmp_path / "in", "Game-1.0.AppImage", b"\x7fELF\x02\x01\x01\0AI\x02")
    source.chmod(0o444)
    result = _install(library, source)
    mode = os.stat(str(result["exe_path"])).st_mode
    assert mode & stat.S_IXUSR and mode & stat.S_IWUSR
    assert not os.stat(source).st_mode & stat.S_IXUSR


def test_appimage_is_refused_on_windows(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.archive_formats._runs_appimages", lambda _platform=None: False
    )
    source = _file(tmp_path / "in", "Game.AppImage", b"\x7fELF")
    with pytest.raises(ArchiveInstallError, match="only on Linux"):
        _ = _install(library, source)
    assert list(library.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="links need a privilege there")
def test_a_link_is_followed_and_its_content_copied(
    library: Path, tmp_path: Path
) -> None:
    real = _file(tmp_path / "in", "Real.exe")
    link = tmp_path / "Game.exe"
    link.symlink_to(real)
    result = _install(library, link)
    exe = Path(str(result["exe_path"]))
    assert exe.name == "Game.exe" and not exe.is_symlink()
    assert exe.read_bytes() == real.read_bytes()


# --- Updates, versions and parts ---------------------------------------------


@pytest.mark.parametrize("old_version", ["remove", "keep", "try", "leave"])
def test_update_follows_the_old_version_choice(
    library: Path, tmp_path: Path, old_version: str
) -> None:
    game_id = _installed(library, tmp_path)
    source = _file(tmp_path / "in", "Back to the FU.exe")
    result = _install(library, source, game_id=game_id, old_version=old_version)
    new = library / "Game" / "1.0"
    assert _files(new) == {"Back to the FU.exe"}
    game = db.get_game(game_id) or {}
    assert game["exe_path"] == str(new / "Back to the FU.exe")
    assert game["version"] == "1.0"
    assert result["removed_old"] is (old_version == "remove")
    assert (library / "Game" / "0.9").exists() is (old_version != "remove")
    kinds = [t["version_kind"] for t in db.list_game_launch_targets(game_id)]
    assert kinds == (["kept"] if old_version in ("keep", "try") else [])


def test_update_carries_saves(library: Path, tmp_path: Path) -> None:
    game_id = _installed(library, tmp_path)
    _ = _file(library / "Game" / "0.9" / "saves", "slot1.save", b"progress")
    result = _install(library, _file(tmp_path / "in", "Game-0.2.exe"), game_id=game_id)
    new = library / "Game" / "1.0"
    assert result["removed_old"] is True
    assert _files(new) == {"Game-0.2.exe", "saves/slot1.save"}


def test_in_place_update(library: Path, tmp_path: Path) -> None:
    source = _file(tmp_path / "first", data=b"MZ old")
    game_id = int(str(_install(library, source, pattern="{title}")["game_id"]))
    _ = _file(library / "Game" / "saves", "slot1.save", b"progress")
    result = _install(
        library, _file(tmp_path / "in"), pattern="{title}", game_id=game_id
    )
    assert result["exe_path"] == str(library / "Game" / "Game.exe")
    assert (library / "Game" / "Game.exe").read_bytes() == b"MZ new"
    assert (library / "Game" / "saves" / "slot1.save").read_bytes() == b"progress"
    # The old folder is deleted in the background.
    deadline = time.monotonic() + 10
    while list(library.glob(".wlib-trash-*")) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [p.name for p in library.iterdir()] == ["Game"]


def test_update_moves_mods_and_keeps_added_files(library: Path, tmp_path: Path) -> None:
    game_id = _installed(library, tmp_path)
    old = library / "Game" / "0.9"
    mod = tmp_path / "mod"
    _ = _file(mod, "translation.txt", b"mod")
    _ = gm.add_staged_mod(
        str(old),
        game_id,
        gms.stage_folder(str(old), str(mod)),
        mod_root="",
        target="",
        name="Mod",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    _ = _file(old, "cheats.ini", b"mine")
    result = _install(library, _file(tmp_path / "in"), game_id=game_id)
    assert result["mods_moved"] == 1 and result["mods_turned_off"] == 1
    assert result["added_files_kept"] == 1
    assert (library / "Game" / "1.0" / "Game.exe").read_bytes() == b"MZ new"


def test_another_version(library: Path, tmp_path: Path) -> None:
    game_id = _installed(library, tmp_path)
    result = _install(
        library,
        _file(tmp_path / "in"),
        game_id=game_id,
        mode="version",
        version_name="Beta",
    )
    (target,) = db.list_game_launch_targets(game_id)
    assert target["exe_path"] == result["exe_path"]
    assert target["label"] == "Beta" and target["version_kind"] == "installed"
    assert (db.get_game(game_id) or {})["version"] == "0.9"


def test_another_part(library: Path, tmp_path: Path) -> None:
    game_id = _installed(library, tmp_path)
    result = _install(
        library,
        _file(tmp_path / "in", "Season2.exe"),
        game_id=game_id,
        mode="part",
        part="Season 2",
        installed_part="Season 1",
    )
    (target,) = db.list_game_launch_targets(game_id)
    assert target["label"] == "Season 2" and target["exe_path"] == result["exe_path"]


# --- Names -------------------------------------------------------------------


@pytest.fixture
def staging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "wlib downloads"
    folder.mkdir()
    monkeypatch.setattr(roots, "known_roots", lambda: [folder])
    return folder


@pytest.mark.parametrize(
    ("staged", "installed"),
    [
        (f"Game-{JOB}.exe", "Game.exe"),
        (f"{JOB}-RJ01.exe", "RJ01.exe"),
        (f"{JOB}-RJ01-{JOB}-1.exe", "RJ01.exe"),
        ("Game-1234.exe", "Game-1234.exe"),
        (f"{JOB}.exe", f"{JOB}.exe"),
        (f"Game-{JOB.upper()}.exe", f"Game-{JOB.upper()}.exe"),
    ],
)
def test_job_id_is_removed_from_a_wlib_download(
    library: Path, staging: Path, staged: str, installed: str
) -> None:
    result = _install(library, _file(staging, staged), delete_archive=True)
    assert os.path.basename(str(result["exe_path"])) == installed
    assert list(staging.iterdir()) == []


@pytest.mark.parametrize("name", [f"Game-{JOB}.exe", f"{JOB}-RJ01.exe"])
def test_a_users_file_keeps_its_name(
    library: Path, tmp_path: Path, staging: Path, name: str
) -> None:
    assert staging.exists()
    source = _file(tmp_path / "own", name)
    neighbour = _file(tmp_path / "own", "Other.exe")
    result = _install(library, source, delete_archive=True)
    assert os.path.basename(str(result["exe_path"])) == name
    assert not source.exists() and neighbour.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the name cannot exist there")
def test_name_that_the_drive_does_not_allow(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _file(tmp_path / "in", "What: a Game?.exe")
    result = _install(library, source, title="Free")
    assert os.path.basename(str(result["exe_path"])) == "What: a Game?.exe"
    monkeypatch.setattr(ai, "drive_limits_names", lambda _folder: True)
    result = _install(library, source, title="Limited")
    assert os.path.basename(str(result["exe_path"])) == "What_ a Game_.exe"
    assert os.path.isfile(str(result["exe_path"]))


# --- Failures ----------------------------------------------------------------


def test_progress_and_cancel_during_the_copy(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_id = _installed(library, tmp_path)
    before = db.get_game(game_id)
    monkeypatch.setattr(ai, "_COPY_CHUNK", 4)
    ticks = iter(range(10_000))

    class Clock:
        """One second for each block, only for the installer."""

        monotonic = staticmethod(lambda: float(next(ticks)))

        def __getattr__(self, name: str) -> object:
            return getattr(time, name)

    monkeypatch.setattr(ai, "time", Clock())
    source = _file(tmp_path / "in", data=b"MZ" + b"x" * 398)
    cancel = threading.Event()
    seen: list[tuple[int, int]] = []

    def report(done: int, total: int) -> None:
        seen.append((done, total))
        if done >= 40:
            cancel.set()

    stages: list[str] = []
    with pytest.raises(InstallCancelled):
        _ = _install(
            library,
            source,
            game_id=game_id,
            cancel=cancel,
            bytes_cb=report,
            progress_cb=stages.append,
        )
    assert seen[0] == (4, 400) and seen[-1] == (40, 400)
    assert stages[-1] == "copying"
    assert db.get_game(game_id) == before
    assert _leftovers(library) == [] and source.stat().st_size == 400
    assert not (library / "Game" / "1.0").exists()


def test_not_enough_space_copies_nothing(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _file(tmp_path / "in")
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        ai.shutil,
        "disk_usage",
        lambda _path: usage._replace(free=source.stat().st_size),
    )
    _ = _install(library, source, title="Fits")
    monkeypatch.setattr(ai.shutil, "disk_usage", lambda _path: usage._replace(free=2))
    with pytest.raises(ArchiveInstallError, match="Not enough free space"):
        _ = _install(library, source)
    assert not (library / "Game").exists() and _leftovers(library) == []


def test_drive_that_fills_up_during_the_copy(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _file(tmp_path / "in")

    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ai, "_check_cancel", lambda _cancel: None)
    monkeypatch.setattr(ai, "open", _failing_open(source, full), raising=False)
    with pytest.raises(ArchiveInstallError, match="Not enough free space"):
        _ = _install(library, source)
    assert _leftovers(library) == [] and db.get_all_games() == []


def _failing_open(source: Path, fail):
    """`open()` whose written files fail on the first block."""

    def opened(path, mode="r", *args, **kwargs):
        stream = open(path, mode, *args, **kwargs)
        if "x" in mode and os.path.basename(str(path)) == source.name:

            class Failing:
                def __enter__(self):
                    return self

                def __exit__(self, *_exc: object) -> None:
                    stream.close()

                write = staticmethod(fail)

            return Failing()
        return stream

    return opened


def test_source_that_disappears(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _file(tmp_path / "in")
    create = ai.create_staging_dir

    def create_then_lose(folder: str) -> str:
        source.unlink()
        return create(folder)

    monkeypatch.setattr(ai, "create_staging_dir", create_then_lose)
    with pytest.raises(ArchiveInstallError, match="Could not copy the file"):
        _ = _install(library, source)
    assert _leftovers(library) == [] and db.get_all_games() == []


def test_copied_file_that_a_scanner_removes(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_id = _installed(library, tmp_path)
    before = db.get_game(game_id)

    def remove_all(root: str) -> int:
        for name in os.listdir(root):
            os.unlink(os.path.join(root, name))
        return 0

    monkeypatch.setattr(ai, "apply_execute_bits", remove_all)
    with pytest.raises(ArchiveInstallError, match="virus scanner"):
        _ = _install(library, _file(tmp_path / "in"), game_id=game_id)
    assert db.get_game(game_id) == before and _leftovers(library) == []


def test_source_that_shrinks_during_the_copy(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _file(tmp_path / "in", data=b"MZ" + b"x" * 100)
    fstat = os.fstat

    class Longer:
        def __init__(self, info: os.stat_result) -> None:
            self._info = info
            self.st_size = info.st_size + 1

        def __getattr__(self, name: str) -> object:
            return getattr(self._info, name)

    monkeypatch.setattr(ai.os, "fstat", lambda fd: Longer(fstat(fd)))
    with pytest.raises(ArchiveInstallError, match="changed while"):
        _ = _install(library, source)
    assert _leftovers(library) == []


def test_network_folder(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ai, "is_network_filesystem", lambda _path: True)
    game_id = _installed(library, tmp_path)
    result = _install(library, _file(tmp_path / "in"), game_id=game_id)
    assert result["removed_old"] is True
    assert _files(library / "Game" / "1.0") == {"Game.exe"}


def test_the_step_of_a_copied_folder_is_translated(tmp_path: Path, in_language) -> None:
    source = tmp_path / "torrent"
    staging = tmp_path / "staging"
    source.mkdir()
    staging.mkdir()
    _ = _file(source)
    stages: list[str] = []
    _ = ai._place_folder(  # pyright: ignore[reportPrivateUsage]
        str(source),
        str(staging),
        seeding=True,
        workers=1,
        cancel=None,
        progress=stages.append,
    )
    assert stages == ["copying"]
    assert in_language()(stages) == ["⟦copying⟧"]
