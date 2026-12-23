# SPDX-License-Identifier: GPL-3.0-or-later
"""Which data folder wLib uses, which folders it accepts, and its start step."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from core import app_log, app_update, database, game_covers, window_state
from core import data_folder as df
from core import data_folder_check as check
from core import data_folder_move as mv
from core import data_folder_start as start
from core import host_platform as hp
from core.catalog import CatalogClient
from core.instance_lock import acquire_instance_lock
from tests.data_folder_helpers import GAMES, fill, library_games, make_library

ROOT = Path(__file__).resolve().parents[1]
linux_only = pytest.mark.skipif(sys.platform == "win32", reason="Linux only")


@pytest.fixture(autouse=True)
def _own_folders(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
):
    """No override, and temporary folders are not "in memory" (/tmp often is)."""
    monkeypatch.delenv("WLIB_DATA_DIR", raising=False)
    monkeypatch.setenv("WLIB_DEFAULT_DATA_DIR", str(tmp_path / "default" / "wLib"))
    monkeypatch.setattr(check, "is_memory_folder", lambda _path: False)
    monkeypatch.setattr(start, "is_memory_folder", lambda _path: False)
    df.forget_choices()
    yield
    df.forget_choices()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    folder = tmp_path / "default" / "wLib"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def chosen(base: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "drive" / "wLib"
    make_library(folder)
    df.write_choice(str(base), str(folder))
    return folder


# ── The folder in use ────────────────────────────────────────────────────


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_the_folder_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    local = tmp_path / "Local"
    env = (
        {"LOCALAPPDATA": str(local)}
        if platform == "win32"
        else {"XDG_DATA_HOME": str(local)}
    )
    default = local / "wLib"
    default.mkdir(parents=True)

    def folders(extra: dict[str, str] | None = None) -> tuple[str, str]:
        df.forget_choices()
        full = {**env, **(extra or {})}
        home = str(tmp_path / "home")
        return (
            hp.get_base_data_dir(platform=platform, environ=full, home=home),
            hp.get_data_dir(platform=platform, environ=full, home=home),
        )

    assert folders() == (str(default), str(default))
    drive = tmp_path / "drive"
    make_library(drive)
    df.write_choice(str(default), str(drive))
    assert folders() == (str(default), str(drive))
    # The user's own folder wins, also as the base folder.
    other = str(tmp_path / "other")
    assert folders({"WLIB_DATA_DIR": other}) == (other, other)
    # A launcher from before this setting exported the default folder.
    assert folders({"WLIB_DATA_DIR": str(default)}) == (str(default), str(drive))
    # The Linux launchers name the default folder.
    named = str(tmp_path / "named")
    assert folders({"WLIB_DEFAULT_DATA_DIR": named}) == (named, named)
    # A file that cannot be read is not "no choice".
    for text in ("{broken", "[]", '{"version": 1}', '{"path": "relative/path"}'):
        _ = (default / df.CHOICE_FILE).write_text(text)
        assert folders()[1] == str(default)
        assert df.read_choice(str(default)).broken, text
    # The default folder itself is no choice.
    _ = (default / df.CHOICE_FILE).write_text(json.dumps({"path": str(default)}))
    assert df.read_choice(str(default)) == df.Choice()


def test_windows_paths_are_paths_on_every_system(base: Path) -> None:
    _ = (base / df.CHOICE_FILE).write_text(json.dumps({"path": "D:\\wLib"}))
    assert df.read_choice(str(base)) == df.Choice(path="D:\\wLib")


def test_a_choice_needs_a_library(base: Path, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FileNotFoundError):
        df.write_choice(str(base), str(empty))
    assert not (base / df.CHOICE_FILE).exists()


def test_a_choice_does_not_change_under_a_running_wlib(
    base: Path, chosen: Path
) -> None:
    assert hp.get_data_dir() == str(chosen)
    (base / df.CHOICE_FILE).unlink()
    assert hp.get_data_dir() == str(chosen)


def test_what_stays_in_the_default_folder(base: Path, chosen: Path) -> None:
    from core import steam_script

    assert hp.get_data_dir() == str(chosen)
    assert hp.get_extension_dir() == str(base / "extension")
    assert hp.get_steam_script_path() == str(base / "steam" / "wlib-steam")
    if sys.platform != "win32":
        script = steam_script.ensure_launch_script()
        assert script == base / "steam" / "wlib-steam" and script.is_file()
    assert hp.get_proton_dir() == str(chosen / "proton")


# ── Nothing is created in a missing folder ───────────────────────────────


@linux_only
@pytest.mark.parametrize("mount_point", [True, False])
def test_nothing_is_created_while_the_drive_is_away(
    base: Path, chosen: Path, tmp_path: Path, mount_point: bool
) -> None:
    code = (
        "import main\n"
        "from core import database, app_log\n"
        "from core.instance_lock import acquire_instance_lock\n"
        "print(main.data_dir_problem(main.APP_DATA_DIR))\n"
        "app_log.setup_app_log(main.APP_DATA_DIR)\n"
        "for call in (database.get_connection, database.init_db,\n"
        "             lambda: acquire_instance_lock(main.APP_DATA_DIR)):\n"
        "    try:\n"
        "        call()\n"
        "        print('CREATED')\n"
        "    except Exception as exc:\n"
        "        print('refused', type(exc).__name__)\n"
    )
    _ = chosen.rename(tmp_path / "away")
    if mount_point:
        chosen.mkdir()
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "cannot write to its data folder" in result.stdout
    assert result.stdout.count("refused") == 3 and "CREATED" not in result.stdout
    assert list(chosen.iterdir()) == [] if mount_point else not chosen.exists()
    assert not (base / "wlib.db").exists()


def test_nothing_is_written_when_the_drive_went_away(
    chosen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """These run without the user: at the end of wLib and in the background."""
    _ = chosen.rename(tmp_path / "unplugged")
    chosen.mkdir()
    monkeypatch.setattr(database, "DATA_DIR", str(chosen))
    picture = tmp_path / "cover.png"
    _ = picture.write_bytes(b"picture")
    client = CatalogClient(str(chosen), app_version="1")
    with pytest.raises(FileNotFoundError):
        window_state.save(b"geometry", None)
    with pytest.raises(FileNotFoundError):
        client._write_sidecar({})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(FileNotFoundError):
        _ = game_covers.copy_cover_file(str(picture))
    assert list(chosen.iterdir()) == []


def test_a_drive_that_goes_away_while_wlib_runs(
    base: Path, chosen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATA_DIR", str(chosen))
    monkeypatch.setattr(database, "DB_PATH", str(chosen / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR_IS_CHOSEN", True)
    (chosen / "wlib.db").unlink()
    (chosen / "wlib.db").touch()
    database.init_db()
    assert database.get_all_games() == []
    _ = chosen.rename(tmp_path / "away")
    chosen.mkdir()
    with pytest.raises(sqlite3.OperationalError):
        _ = database.get_all_games()
    with pytest.raises(sqlite3.OperationalError):
        database.update_setting("a", "b")
    assert app_log.setup_app_log(str(chosen)) is None
    assert list(chosen.iterdir()) == []


# ── Which folders are allowed ────────────────────────────────────────────


@pytest.fixture
def current(base: Path) -> Path:
    fill(base)
    return base


def validate(
    folder: object,
    current: Path,
    *,
    protected: tuple[tuple[str, str], ...] = (),
    base: Path | None = None,
) -> check.FolderPlan:
    default = base or current
    return check.validate_data_folder(
        folder if folder is None else str(folder),
        base=str(default),
        current=str(current),
        protected=protected,
        contents=lambda: mv.list_data(str(current), is_base=current == default),
    )


def refusal(call: Callable[[], object]) -> check.FolderRefused:
    with pytest.raises(check.FolderRefused) as refused:
        _ = call()
    return refused.value


def test_an_empty_folder_and_a_drive_with_other_files(
    current: Path, tmp_path: Path
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    plan = validate(empty, current)
    assert (plan.action, plan.target) == ("move", str(empty))
    assert plan.bytes > 0 and plan.free > plan.bytes
    drive = tmp_path / "drive"
    (drive / "Photos").mkdir(parents=True)
    plan = validate(drive, current)
    assert (plan.action, plan.target) == ("move", str(drive / "wLib"))
    # The check leaves nothing behind.
    assert list(empty.iterdir()) == [] and [p.name for p in drive.iterdir()] == [
        "Photos"
    ]
    (drive / "wLib").mkdir()
    assert validate(drive, current).target == str(drive / "wLib")
    _ = (drive / "wLib" / "notes.txt").write_text("x")
    assert "already holds other files" in str(refusal(lambda: validate(drive, current)))


def test_a_folder_that_cannot_be_used(current: Path, tmp_path: Path) -> None:
    file = tmp_path / "file"
    _ = file.write_text("x")
    for bad, text in (
        ("", "Choose a folder"),
        (None, "Choose a folder"),
        ("a\0b", "Choose a folder"),
        ("relative/folder", "absolute path"),
        (tmp_path / "not there", "does not exist"),
        (file, "does not exist"),
    ):
        assert text in str(refusal(lambda bad=bad: validate(bad, current)))
    library = tmp_path / "Games"
    inside = library / "Studio" / "Game"
    inside.mkdir(parents=True)
    protected = ((str(library), f"inside your library folder ({library})"),)
    error = refusal(lambda: validate(inside, current, protected=protected))
    assert str(library) in str(error)
    assert "current data folder" in str(
        refusal(lambda: validate(current / "covers", current))
    )
    program = tmp_path / "wLib portable"
    (program / "data").mkdir(parents=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(check, "program_folder", lambda: str(program))
        assert "program folder" in str(
            refusal(lambda: validate(program / "data", current))
        )
        patch.setattr(check, "is_memory_folder", lambda _path: True)
        assert "in memory" in str(refusal(lambda: validate(inside, current)))


def test_the_program_folder_of_each_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    assert check.program_folder() == str(ROOT)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", os.path.join(os.sep, "opt", "wlib", "wlib"))
    assert check.program_folder() == os.path.abspath(
        os.path.join(os.sep, "opt", "wlib")
    )


def test_a_network_folder_is_refused_before_anything_is_written(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(check, "is_network_folder", lambda path: str(share) in path)
    monkeypatch.setattr(check, "write_problem", lambda _path: pytest.fail("written"))
    error = refusal(lambda: validate(share, current))
    assert error.code == "network_folder" and "Sync" in str(error)
    # Also for a library that is already there.
    make_library(share)
    assert refusal(lambda: validate(share, current)).code == "network_folder"


def test_windows_shares_are_refused_without_asking_the_server(
    current: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "is_windows", lambda: True)
    monkeypatch.setattr(os.path, "isdir", lambda _path: pytest.fail("asked"))
    for path in (r"\\nas\share\wLib", "//nas/share/wLib", r"\\?\UNC\nas\share"):
        assert (
            refusal(lambda path=path: validate(path, current)).code == "network_folder"
        )


def test_a_folder_that_cannot_be_written(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "read only"
    folder.mkdir()
    monkeypatch.setattr(check, "write_problem", lambda _path: "wLib cannot write here.")
    assert "cannot write" in str(refusal(lambda: validate(folder, current)))


@linux_only
def test_a_drive_without_links_or_programs(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exfat = tmp_path / "exfat"
    exfat.mkdir()
    monkeypatch.setattr(check, "can_hold_links", lambda _path: False)
    monkeypatch.setattr(check, "can_run_programs", lambda _path: False)
    # Data without a Wine prefix fits on such a drive.
    assert validate(exfat, current).action == "move"
    program = current / "proton" / "wine"
    program.parent.mkdir()
    _ = program.write_text("x")
    program.chmod(0o755)
    assert "Programs cannot start" in str(refusal(lambda: validate(exfat, current)))
    os.symlink("wine", current / "proton" / "wine64")
    assert "links that the Wine prefix" in str(
        refusal(lambda: validate(exfat, current))
    )
    # The Steam script in the default folder does not move.
    for name in ("wine", "wine64"):
        (current / "proton" / name).unlink()
    (current / "steam" / "wlib-steam").chmod(0o755)
    assert validate(exfat, current).action == "move"


@linux_only
def test_the_tests_of_a_normal_drive(tmp_path: Path) -> None:
    folder = str(tmp_path)
    assert check.can_hold_links(folder)
    assert check.can_run_programs(folder)
    assert not check.is_exposed(folder)
    assert check.write_problem(folder) == ""
    assert not check.can_hold_links(folder + "/missing")
    assert not check.can_run_programs(folder + "/missing")
    assert check.write_problem(folder + "/missing")
    # A drive with fixed permissions, such as exFAT.
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".wlib")] == []


@linux_only
def test_a_drive_that_cannot_protect_files_is_named(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "exfat"
    folder.mkdir()
    monkeypatch.setattr(os, "chmod", lambda *_a, **_k: None)
    real = os.stat

    class Open:
        st_mode = 0o100755

    monkeypatch.setattr(
        check.os,
        "stat",
        lambda path, **kw: Open() if ".wlib-test-" in str(path) else real(path, **kw),
    )
    assert check.is_exposed(str(folder))


def test_windows_folders_outside_the_profile_are_exposed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "is_windows", lambda: True)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    assert not check.is_exposed(str(tmp_path / "me" / "wLib"))
    assert check.is_exposed(str(tmp_path / "wLib"))


def test_not_enough_space(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "small"
    folder.mkdir()
    monkeypatch.setattr(check, "free_space", lambda _path: 1024 * 1024)
    error = refusal(lambda: validate(folder, current))
    assert error.code == "no_space"
    assert "missing" in str(error) and "MB" in str(error)


def test_an_existing_library_is_offered_and_checked(
    current: Path, tmp_path: Path
) -> None:
    drive = tmp_path / "drive"
    make_library(drive / "wLib", 3)
    _ = (drive / "other.txt").write_text("x")
    for choice in (drive, drive / "wLib"):
        plan = validate(choice, current)
        assert (plan.action, plan.target) == ("use", str(drive / "wLib"))
    lock = acquire_instance_lock(str(drive / "wLib"))
    assert lock is not None
    assert "in use by another wLib" in str(refusal(lambda: validate(drive, current)))
    lock.close()
    assert library_games(drive / "wLib") == 3
    with sqlite3.connect(drive / "wLib" / "wlib.db") as conn:
        _ = conn.execute("DROP TABLE games")
    conn.close()
    assert "not a wLib library" in str(refusal(lambda: validate(drive, current)))
    for side in ("-wal", "-shm"):
        (drive / "wLib" / f"wlib.db{side}").unlink(missing_ok=True)
    _ = (drive / "wLib" / "wlib.db").write_bytes(b"SQLite format 3\0" + b"\xff" * 9000)
    assert "library in" in str(refusal(lambda: validate(drive, current)))


@linux_only
def test_the_folder_in_use_is_recognized_through_a_link(
    current: Path, tmp_path: Path
) -> None:
    alias = tmp_path / "alias"
    os.symlink(current, alias)
    assert validate(alias, current).action == "same"
    assert validate(current, current).action == "same"
    assert validate(current.parent, current).action == "same"


def test_back_to_the_default_folder(base: Path, tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    fill(drive)
    for name in ("steam", "extension"):
        (base / name).mkdir()
    _ = (base / "wlib-launch.log").write_text("log")
    df.write_choice(str(base), str(drive))
    plan = validate(base, drive, base=base)
    assert (plan.action, plan.target) == ("move", str(base))
    # The folder around it leads to the same place.
    assert validate(base.parent, drive, base=base).target == str(base)
    assert "default data folder" in str(
        refusal(lambda: validate(base / "steam", drive, base=base))
    )
    _ = (base / "left.bin").write_text("x")
    assert "left.bin" in str(refusal(lambda: validate(base, drive, base=base)))
    (base / "left.bin").unlink()
    # An older wLib made a library there in the meantime.
    make_library(base, 1)
    assert validate(base, drive, base=base).action == "use"


# ── The start step ───────────────────────────────────────────────────────


class Ended(Exception):
    pass


@pytest.fixture
def restarts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    done: list[str] = []

    def restart() -> None:
        done.append("restart")
        raise SystemExit(0)

    monkeypatch.setattr(start, "_restart", restart)
    return done


class Windows:
    """Answers the windows of the step."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from core import data_folder_ui

        self.answers: list[str] = []
        self.picks: list[str] = []
        self.confirms: list[bool] = []
        self.errors: list[str] = []
        self.texts: list[str] = []
        self.questions: list[str] = []

        def ask_folder(
            title: str, text: str, folder: str, *, error: str, retry: bool
        ) -> str:
            self.texts.append(f"{title} {text} {folder} retry={retry}")
            self.errors.append(error)
            return self.answers.pop(0)

        def ask(title: str, text: str, _yes: str, _no: str) -> bool:
            self.questions.append(f"{title} {text}")
            return self.confirms.pop(0)

        monkeypatch.setattr(data_folder_ui, "ask_folder", ask_folder)
        monkeypatch.setattr(data_folder_ui, "ask", ask)
        monkeypatch.setattr(
            data_folder_ui, "pick_folder", lambda _start: self.picks.pop(0)
        )


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> Windows:
    return Windows(monkeypatch)


def test_no_choice_needs_no_step(base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_library(base)
    opened: list[str] = []
    real = open

    def count(path: object, *args: object, **kwargs: object) -> object:
        opened.append(str(path))
        return real(path, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("builtins.open", count)
    assert not df.needs_start_step()
    assert [os.path.basename(path) for path in opened] == [
        df.CHOICE_FILE,
        df.RECORD_FILE,
    ]


def test_when_the_step_is_needed(
    base: Path, chosen: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not df.needs_start_step()
    record = df.MoveRecord(str(base), str(chosen))
    for state, needed in (
        ("requested", True),
        ("moving", True),
        ("moved", False),
        ("undo", False),
        ("ended", False),
    ):
        df.write_record(
            str(base),
            df.MoveRecord(record.source, record.target, state=state),  # type: ignore[arg-type]
        )
        assert df.needs_start_step() is needed, state
    (chosen / "wlib.db").unlink()
    assert df.needs_start_step()
    monkeypatch.setenv("WLIB_DATA_DIR", str(base.parent / "mine"))
    assert not df.needs_start_step()


def test_a_missing_folder_retry_and_quit(
    base: Path, chosen: Path, tmp_path: Path, windows: Windows, restarts: list[str]
) -> None:
    away = tmp_path / "away"
    _ = chosen.rename(away)
    chosen.mkdir()
    windows.answers = ["retry", "quit"]
    with pytest.raises(SystemExit) as ended:
        start.run([])
    assert ended.value.code == 1 and not restarts
    assert str(chosen) in windows.texts[0] and "retry=True" in windows.texts[0]
    assert windows.errors == ["", "The folder is still not available."]
    assert list(chosen.iterdir()) == [] and not (base / "wlib.db").exists()
    chosen.rmdir()
    _ = away.rename(chosen)
    df.forget_choices()
    start.run([])  # It is back: a normal start.
    assert not restarts


def test_retry_after_the_drive_is_back(
    base: Path,
    chosen: Path,
    tmp_path: Path,
    windows: Windows,
    restarts: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import data_folder_ui

    away = tmp_path / "away"
    _ = chosen.rename(away)

    def connect(*_args: object, **_kwargs: object) -> str:
        _ = away.rename(chosen)
        return "retry"

    monkeypatch.setattr(data_folder_ui, "ask_folder", connect)
    with pytest.raises(SystemExit) as ended:
        start.run([])
    assert ended.value.code == 0 and restarts == ["restart"]
    assert df.read_choice(str(base)).path == str(chosen)


def test_a_lost_drive_and_a_new_library(
    base: Path, chosen: Path, tmp_path: Path, windows: Windows, restarts: list[str]
) -> None:
    _ = chosen.rename(tmp_path / "lost")
    other = tmp_path / "other"
    (other / "stuff").mkdir(parents=True)
    windows.answers = ["choose"] * 4
    windows.picks = ["", str(chosen), str(other), str(other)]
    windows.confirms = [False, True]
    with pytest.raises(SystemExit) as ended:
        start.run([])
    assert ended.value.code == 0 and restarts == ["restart"]
    assert windows.errors[2] == "This folder does not exist."
    assert "new library" in windows.questions[0]
    assert str(chosen) in windows.questions[0]
    df.forget_choices()
    assert df.chosen_folder(str(base)) == str(other / "wLib")
    created = other / "wLib" / "wlib.db"
    assert created.stat().st_size == 0
    if sys.platform != "win32":
        assert created.stat().st_mode & 0o777 == 0o600


def test_the_default_folder_needs_a_question(
    base: Path, chosen: Path, tmp_path: Path, windows: Windows, restarts: list[str]
) -> None:
    make_library(base, 2)
    _ = chosen.rename(tmp_path / "lost")
    windows.answers = ["default", "quit"]
    windows.confirms = [False]
    with pytest.raises(SystemExit):
        start.run([])
    assert "Use this library" in windows.questions[0]
    df.forget_choices()
    assert df.read_choice(str(base)).path == str(chosen)
    windows.answers, windows.confirms = ["default"], [True]
    with pytest.raises(SystemExit):
        start.run([])
    df.forget_choices()
    assert df.chosen_folder(str(base)) == ""
    assert library_games(base) == 2


def test_a_broken_choice_never_opens_the_default_folder(
    base: Path, chosen: Path, windows: Windows, restarts: list[str]
) -> None:
    _ = (base / df.CHOICE_FILE).write_text("{broken")
    df.forget_choices()
    assert df.needs_start_step()
    windows.answers, windows.picks = ["choose"], [str(chosen)]
    windows.confirms = [True]
    with pytest.raises(SystemExit):
        start.run([])
    df.forget_choices()
    assert df.chosen_folder(str(base)) == str(chosen)
    assert not (base / "wlib.db").exists()


def test_a_confirmed_library_is_used_without_a_copy(
    base: Path, tmp_path: Path, restarts: list[str]
) -> None:
    make_library(base, 2)
    other = tmp_path / "other"
    make_library(other, 5)
    df.write_record(str(base), df.MoveRecord(str(base), str(other), "use"))
    start.run([])
    assert not restarts, "no window was shown, so this process goes on"
    df.forget_choices()
    assert hp.get_data_dir() == str(other)
    record = df.read_record(str(base))
    assert record is not None and (record.state, record.result) == ("ended", "used")
    assert library_games(base) == 2 and library_games(other) == 5


def test_a_confirmed_library_that_is_damaged_meanwhile(
    base: Path, tmp_path: Path
) -> None:
    make_library(base, 2)
    other = tmp_path / "other"
    other.mkdir()
    _ = (other / "wlib.db").write_text("nonsense")
    df.write_record(str(base), df.MoveRecord(str(base), str(other), "use"))
    start.run([])
    record = df.read_record(str(base))
    assert record is not None and record.result == "failed" and record.error
    df.forget_choices()
    assert hp.get_data_dir() == str(base)


def test_an_interrupted_move_is_told_and_wlib_starts(
    base: Path, tmp_path: Path
) -> None:
    make_library(base)
    df.write_record(
        str(base),
        df.MoveRecord(str(base), str(tmp_path / "usb"), state="moving"),
    )
    start.run([])
    record = df.read_record(str(base))
    assert record is not None and (record.state, record.result) == ("undo", "failed")
    assert not df.needs_start_step()


# ── The wish of the Windows setup ────────────────────────────────────────


@pytest.fixture
def msi(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    monkeypatch.setattr(df, "is_windows", lambda: True)
    monkeypatch.setattr(start, "is_windows", lambda: True)

    def wish(folder: str) -> None:
        monkeypatch.setattr(
            start._handle_msi_request, "__defaults__", (lambda: folder,)
        )

    return wish


def test_msi_new_library(
    tmp_path: Path, msi: Callable[[str], None], restarts: list[str], windows: Windows
) -> None:
    base = tmp_path / "default" / "wLib"
    wanted = tmp_path / "D" / "Apps" / "wLib"
    msi(str(wanted))
    assert df.needs_start_step()
    start.run([])
    assert not restarts and not windows.texts and not windows.questions
    df.forget_choices()
    assert df.chosen_folder(str(base)) == str(wanted)
    assert df.current_choice(str(base)).created
    assert not (base / "wlib.db").exists()
    assert not df.needs_start_step()
    # Settings has the word from now on.
    msi(str(tmp_path / "elsewhere"))
    start.run([])
    df.forget_choices()
    assert df.chosen_folder(str(base)) == str(wanted)


def test_msi_without_a_wish_or_with_the_default(
    tmp_path: Path, msi: Callable[[str], None], windows: Windows
) -> None:
    base = tmp_path / "default" / "wLib"
    for wish in ("", str(base), str(base) + os.sep):
        msi(wish)
        start.run([])
        assert not base.exists()


def test_msi_wish_is_ignored_once_a_library_exists(
    base: Path, tmp_path: Path, msi: Callable[[str], None]
) -> None:
    make_library(base)
    msi(str(tmp_path / "D"))
    assert not df.needs_start_step()
    start.run([])
    assert not (tmp_path / "D").exists()


def test_msi_existing_library_is_asked(
    base: Path,
    tmp_path: Path,
    msi: Callable[[str], None],
    restarts: list[str],
    windows: Windows,
) -> None:
    wanted = tmp_path / "D"
    make_library(wanted, 4)
    msi(str(wanted))
    windows.confirms, windows.answers = [False], ["quit"]
    with pytest.raises(SystemExit):
        start.run([])
    df.forget_choices()
    assert df.chosen_folder(str(base)) == "" and "retry=False" in windows.texts[0]
    windows.confirms = [True]
    with pytest.raises(SystemExit):
        start.run([])
    df.forget_choices()
    assert restarts and df.chosen_folder(str(base)) == str(wanted)
    assert library_games(wanted) == 4


def test_msi_refused_folder_offers_another_one_or_the_default(
    base: Path,
    tmp_path: Path,
    msi: Callable[[str], None],
    restarts: list[str],
    windows: Windows,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wanted = tmp_path / "Z" / "wLib"
    monkeypatch.setattr(check, "is_network_folder", lambda path: "Z" in path)
    msi(str(wanted))
    windows.answers, windows.confirms = ["default"], [True]
    with pytest.raises(SystemExit) as ended:
        start.run([])
    assert ended.value.code == 0 and restarts
    assert "network drive" in windows.errors[0]
    # The empty library in the default folder ends the wish.
    df.forget_choices()
    assert (base / "wlib.db").is_file() and not df.needs_start_step()
    assert not wanted.exists()


# ── Starting again ───────────────────────────────────────────────────────


def test_the_restart_command_of_each_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = tmp_path / "opt"
    app.mkdir()
    launcher = app / "wlib"
    launcher.touch()
    wait = [app_update.AFTER_UPDATE_ARG, "42"]

    def command(**options: object) -> list[str]:
        values: dict[str, object] = {
            "environ": {},
            "frozen": True,
            "executable": str(app / "wlib-bin"),
            "platform": "linux",
            "flatpak": False,
            **options,
        }
        return app_update.restart_command(42, **values)  # type: ignore[arg-type]

    env = {"WLIB_LAUNCHER": str(launcher)}
    # deb, rpm and AUR.
    assert command(environ=env) == [str(launcher), *wait]
    assert command() == [str(app / "wlib-bin"), *wait]
    # Nix is not frozen, and its launcher is beside main.py.
    assert command(
        environ=env, frozen=False, executable="/py", source_dir=str(app)
    ) == [str(launcher), *wait]
    assert command(environ={**env, "APPIMAGE": "/home/u/wLib.AppImage"}) == [
        "/home/u/wLib.AppImage",
        *wait,
    ]
    windows = str(app / "wLib.exe")
    assert command(executable=windows, platform="win32") == [windows, *wait]
    # A source run, also one that inherited a launcher from another wLib.
    assert command(environ=env, frozen=False, executable="/py") == [
        "/py",
        str(ROOT / "main.py"),
        *wait,
    ]
    monkeypatch.setattr(hp, "is_flatpak", lambda: True)
    flatpak = command(flatpak=True)
    assert flatpak[-3:] == ["flatpak", "run", "io.github.kirin_3.wLib"]
    assert "--host" in flatpak and "--watch-bus" not in flatpak


def test_the_move_process_starts_wlib_again_without_its_locks(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_library(base)
    target = tmp_path / "new"
    spawned: list[list[str]] = []

    def spawn(command: list[str]) -> int:
        for folder in (base, target):
            lock = acquire_instance_lock(str(folder))
            assert lock is not None, "the new wLib needs this lock"
            lock.close()
        assert start.runner_problem(str(base)) == ""
        spawned.append(command)
        return 1

    from core import data_folder_ui

    def no_window(target: str, make: object, work: object) -> None:
        raise ImportError("no Qt")

    monkeypatch.setattr(data_folder_ui, "run_with_progress", no_window)
    monkeypatch.setattr(app_update, "spawn_detached", spawn)
    df.write_record(str(base), df.MoveRecord(str(base), str(target)))
    with pytest.raises(SystemExit) as ended:
        start.run(["main.py"])
    assert ended.value.code == 0
    assert spawned == [app_update.restart_command(os.getpid())]
    df.forget_choices()
    assert hp.get_data_dir() == str(target) and library_games(target) == GAMES


@linux_only
def test_main_refuses_a_steam_launch_without_the_data_folder(
    base: Path, chosen: Path, tmp_path: Path
) -> None:
    script = base / "steam" / "wlib-steam"
    script.parent.mkdir()
    seen = tmp_path / "seen"
    _ = script.write_text(f'#!/bin/sh\necho "$@|$WLIB_LAUNCH_ERROR" > "{seen}"\n')
    script.chmod(0o755)
    _ = chosen.rename(tmp_path / "away")
    chosen.mkdir()
    result = subprocess.run(
        [sys.executable, "main.py", "--launch", "5"],
        cwd=ROOT,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    assert seen.read_text() == (
        f"--show-launch-error 5|wLib's data folder is not available: {chosen}\n"
    )
    assert list(chosen.iterdir()) == []
    assert not (base / "wlib.db").exists()


@linux_only
def test_the_smoke_test_skips_the_step(base: Path, chosen: Path) -> None:
    (chosen / "wlib.db").unlink()
    result = subprocess.run(
        [sys.executable, "main.py", "--smoke-test"],
        cwd=ROOT,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert "folder is missing" not in result.stdout + result.stderr
    assert not (chosen / "wlib.db").exists() and not (base / "wlib.db").exists()
