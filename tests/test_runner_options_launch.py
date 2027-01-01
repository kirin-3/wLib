# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripts and NW.js versions at the start of an RPG Maker MV or MZ game."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import game_sandbox, nwjs_versions, rpgmaker_runner, runner_scripts
from core.host_platform import get_data_dir
from core.launcher import Launcher

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The RPG Maker Linux runner runs only on Linux"
)

PACKAGE = {
    "name": "RPG Maker MV/MZ (cicpoffs mount)",
    "inject_js_start": "packagefiles/jspatches/bg.js",
    "inject_js_end": "packagefiles/jspatches/injectjsend.js",
    "main": "www/index.html",
}


def add_version(files: Path, version: str, *, sdk: bool = False) -> Path:
    folder = files / "nwjs" / f"nwjs-{'sdk-' if sdk else ''}v{version}-linux-x64"
    (folder / "lib").mkdir(parents=True)
    (folder / "nw").write_text("binary")
    return folder


@pytest.fixture
def runner(tmp_path, monkeypatch):
    """A runner with all scripts in the default folder of a temporary HOME."""
    home = tmp_path / "home"
    files = home / "desktopapps" / "nwjs" / "nwjs"
    scripts = files / "packagefiles" / "jspatches" / "js-scripts"
    scripts.mkdir(parents=True)
    for name in runner_scripts.SCRIPT_FILES.values():
        (scripts / name).write_text("//")
    (files / "packagefiles" / "package.json").write_text(json.dumps(PACKAGE))
    (scripts.parent / "bg.js").write_text("// start\n")
    start = files / "packagefiles" / "nwjsstart-cicpoffs.sh"
    start.write_text("#!/bin/sh\n")
    start.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("NWJSPATH", raising=False)
    monkeypatch.delenv("PACKAGEJSONPATH", raising=False)
    return files


@pytest.fixture
def settings(runner, monkeypatch):
    values = {
        "rpgmaker_linux_runner_path": str(
            runner / "packagefiles" / "nwjsstart-cicpoffs.sh"
        )
    }
    monkeypatch.setattr("core.launcher.get_setting", lambda key: values.get(key, ""))
    return values


def make_game(tmp_path, engine: str) -> Path:
    folder = tmp_path / "games" / engine
    if engine == "mv":
        (folder / "www" / "js").mkdir(parents=True)
        (folder / "www" / "js" / "plugins.js").touch()
        (folder / "package.json").touch()
    elif engine == "mz":
        (folder / "data").mkdir(parents=True)
        (folder / "js").mkdir()
        (folder / "js" / "plugins.js").touch()
        (folder / "package.json").touch()
    else:
        folder.mkdir(parents=True)
        (folder / "Game.ini").touch()
    (folder / "Game.exe").touch()
    return folder / "Game.exe"


def start(exe: Path, **options):
    """(command, environment) of a launch, or its error payload."""
    options.setdefault("launch_mode", "rpgmaker_linux")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(str(exe), **options)
    if not result["success"]:
        popen.assert_not_called()
        return result
    return popen.call_args.args[0], popen.call_args.kwargs["env"]


def base(settings, exe):
    return [settings["rpgmaker_linux_runner_path"], "--gamepath", str(exe.parent)]


def test_the_loader_has_the_same_scripts():
    text = Path(runner_scripts._LOADER).read_text(encoding="utf-8")
    pairs = re.findall(r"id: '(\w+)',\s+file: '([^']+)'", text)
    assert pairs == list(runner_scripts.SCRIPT_FILES.items())
    assert runner_scripts.SCRIPTS_ENV in text


def test_no_script_and_one_version_give_the_old_command(tmp_path, runner, settings):
    add_version(runner, "0.112.0")
    for engine in ("mv", "mz", "xp"):
        exe = make_game(tmp_path, engine)
        command, env = start(exe)
        assert command == base(settings, exe)
        assert runner_scripts.SCRIPTS_ENV not in env
        assert "NWJSPATH" not in env
    assert not os.path.exists(runner_scripts.loader_folder())


def package_file() -> str:
    return os.path.join(get_data_dir(), "runner-scripts", "package.json")


@pytest.mark.parametrize(
    ("engine", "default", "own", "loaded"),
    [
        ("mv", "cheat_menu,save_slots", "", "cheat_menu,save_slots"),
        ("mz", "cheat_menu,save_slots", "", "cheat_menu"),
        ("mz", "cheat_menu", "text_hooker", "text_hooker"),
        ("mz", "", "message_skip", "message_skip"),
        ("mv", "cheat_menu", "none", ""),
        ("mz", "save_slots", "", ""),
        ("mv", "none", "", ""),
        ("xp", "cheat_menu", "cheat_menu", ""),
    ],
)
def test_which_scripts_load(tmp_path, settings, engine, default, own, loaded):
    settings["rpgmaker_runner_scripts"] = default
    exe = make_game(tmp_path, engine)
    command, env = start(exe, runner_scripts=own)
    if not loaded:
        assert command == base(settings, exe)
        assert runner_scripts.SCRIPTS_ENV not in env
        return
    assert command == [
        *base(settings, exe),
        "--custompackagejsonpath",
        package_file(),
    ]
    assert env[runner_scripts.SCRIPTS_ENV] == loaded


@pytest.mark.parametrize(
    "arguments",
    [
        "%command% --useoriginalgamepackagejson",
        "--custompackagejsonpath /my/package.json",
        "PACKAGEJSONPATH=/my/package.json %command%",
    ],
)
def test_the_users_own_package_file_wins(tmp_path, settings, arguments):
    exe = make_game(tmp_path, "mz")
    command, env = start(exe, command_line_args=arguments, runner_scripts="cheat_menu")
    assert package_file() not in command
    assert runner_scripts.SCRIPTS_ENV not in env


def test_a_missing_script_leaves_the_others(tmp_path, runner, settings, capsys):
    os.remove(runner_scripts.script_file(str(runner), "cheat_menu"))
    exe = make_game(tmp_path, "mz")
    _command, env = start(exe, runner_scripts="cheat_menu,message_skip")
    assert env[runner_scripts.SCRIPTS_ENV] == "message_skip"
    assert "missing in the runner: cheat_menu" in capsys.readouterr().out
    command, _env = start(exe, runner_scripts="cheat_menu")
    assert command == base(settings, exe)


def test_a_broken_runner_file_does_not_stop_the_game(tmp_path, runner, settings):
    exe = make_game(tmp_path, "mz")
    for text in ("{", "[]"):
        (runner / "packagefiles" / "package.json").write_text(text)
        command, _env = start(exe, runner_scripts="cheat_menu")
        assert command == base(settings, exe)


def test_auto_detect_with_wine_settings_loads_nothing(tmp_path, runner, settings):
    settings["proton_path"] = "/usr/bin/wine"
    exe = make_game(tmp_path, "mz")
    command, env = start(exe, launch_mode="auto", runner_scripts="cheat_menu")
    assert package_file() in command
    command, env = start(
        exe,
        launch_mode="auto",
        runner_scripts="cheat_menu",
        custom_prefix=str(tmp_path / "prefix"),
        nwjs_version="0.1.0",
    )
    assert settings["rpgmaker_linux_runner_path"] not in command
    assert runner_scripts.SCRIPTS_ENV not in env


def test_the_loader_files(runner):
    target = runner_scripts.write_loader(str(runner))
    package = json.loads(Path(target).read_text())
    loader = os.path.join(os.path.dirname(target), "loader.js")
    start_file = os.path.join(os.path.dirname(target), "start.js")
    assert package == {
        **PACKAGE,
        "inject_js_start": start_file,
        "inject_js_end": loader,
    }
    # The runner replaces the end of the "main" line, with a comma.
    assert list(package)[-1] == "inject_js_end"
    assert '  "main": "www/index.html",\n' in Path(target).read_text()
    assert Path(loader).read_text() == Path(runner_scripts._LOADER).read_text()

    before = os.stat(target).st_mtime_ns, os.stat(target).st_ino
    assert runner_scripts.write_loader(str(runner)) == target
    assert (os.stat(target).st_mtime_ns, os.stat(target).st_ino) == before
    (runner / "packagefiles" / "package.json").write_text(
        json.dumps({**PACKAGE, "js-flags": "--expose-gc"})
    )
    assert runner_scripts.write_loader(str(runner)) == target
    assert json.loads(Path(target).read_text())["js-flags"] == "--expose-gc"
    assert sorted(os.listdir(os.path.dirname(target))) == [
        "loader.js",
        "package.json",
        "start.js",
    ]


def write_plugins(exe: Path, *plugins: tuple[str, bool]) -> None:
    entries = [
        {"name": name, "status": status, "description": "", "parameters": {}}
        for name, status in plugins
    ]
    root = exe.parent / "www" if (exe.parent / "www").is_dir() else exe.parent
    (root / "js" / "plugins.js").write_text(f"var $plugins =\n{json.dumps(entries)};")


# An MV game without a `www` folder has the layout of an MZ game.
@pytest.mark.parametrize("layout", ["mv", "mz"])
@pytest.mark.parametrize("scripts", ["", "cheat_menu"])
def test_a_game_with_a_text_version_check_gets_the_fix(
    tmp_path, settings, layout, scripts
):
    exe = make_game(tmp_path, layout)
    write_plugins(exe, ("Other", True), ("SRD_GameUpgrade", True))
    command, env = start(exe, runner_scripts=scripts)
    assert command == [
        *base(settings, exe),
        "--custompackagejsonpath",
        package_file(),
    ]
    assert env[runner_scripts.VERSION_FIX_ENV] == "1"
    assert env.get(runner_scripts.SCRIPTS_ENV, "") == scripts


def test_other_games_do_not_get_the_version_fix(tmp_path, settings):
    exe = make_game(tmp_path, "mv")
    plugins = exe.parent / "www" / "js" / "plugins.js"
    for write in (
        lambda: write_plugins(exe, ("SRD_GameUpgrade", False), ("Other", True)),
        lambda: plugins.write_text("not a plugin list: SRD_GameUpgrade"),
        lambda: plugins.write_text("[" * 200_000 + "]"),
    ):
        write()
        command, env = start(exe)
        assert command == base(settings, exe)
        assert runner_scripts.VERSION_FIX_ENV not in env
        _command, env = start(exe, runner_scripts="cheat_menu")
        assert env[runner_scripts.SCRIPTS_ENV] == "cheat_menu"
        assert runner_scripts.VERSION_FIX_ENV not in env


def test_the_users_own_package_file_wins_over_the_version_fix(
    tmp_path, settings, capsys
):
    exe = make_game(tmp_path, "mv")
    write_plugins(exe, ("SRD_GameUpgrade", True))
    command, env = start(
        exe, command_line_args="--custompackagejsonpath /my/package.json"
    )
    assert package_file() not in command
    assert runner_scripts.VERSION_FIX_ENV not in env
    assert "NW.js version fix skipped" in capsys.readouterr().out


def test_the_start_file_runs_the_fix_before_the_runners_own_start_script(runner):
    own = runner / "packagefiles" / "jspatches" / "bg.js"
    own.write_text("const runnerStart = 1;\n")
    target = runner_scripts.write_loader(str(runner))
    package = json.loads(Path(target).read_text())
    start_file = Path(target).with_name("start.js")
    assert package["inject_js_start"] == str(start_file)
    fix = Path(runner_scripts._VERSION_FIX).read_text()
    assert start_file.read_text() == f"{fix}\n{own.read_text()}"


def test_the_runner_reads_the_loader_path_unchanged(tmp_path, runner, monkeypatch):
    """The two `sed` calls of the runner's packagejsonfunc()."""
    data = tmp_path / 'my "packagefiles" & é'
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    target = runner_scripts.write_loader(str(runner))
    script = (
        'info=$(cat "$1"); new=$(echo "$info" | sed -e \'s@"name": "",@x@g\' '
        '-e \'s@"main": ".*@"main": "www/index.html",@\'); '
        'echo "$new" | sed -e "s@packagefiles@$2/packagefiles@g"'
    )
    out = subprocess.run(
        ["bash", "-c", script, "bash", target, str(runner)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    package = json.loads(out)
    assert package["inject_js_end"] == str(data / "runner-scripts" / "loader.js")
    assert package["inject_js_start"] == str(data / "runner-scripts" / "start.js")


def test_a_runner_in_a_custom_folder(tmp_path, runner, settings):
    custom = tmp_path / "other place"
    os.rename(runner.parents[1], custom)
    settings["rpgmaker_linux_runner_path"] = str(
        custom / "nwjs" / "nwjs" / "packagefiles" / "nwjsstart-cicpoffs.sh"
    )
    config = tmp_path / "home" / ".config"
    config.mkdir()
    (config / "defrpgmakerlinuxpath.txt").write_text(f"{custom}\n")
    assert rpgmaker_runner.runner_files_dir() == str(custom / "nwjs" / "nwjs")
    exe = make_game(tmp_path, "mz")
    command, env = start(exe, runner_scripts="cheat_menu")
    assert command[-2:] == ["--custompackagejsonpath", package_file()]
    assert env[runner_scripts.SCRIPTS_ENV] == "cheat_menu"


# --- sandbox -----------------------------------------------------------------


def mounted(argv: list[str]) -> list[list[str]]:
    data = get_data_dir()
    return [
        argv[i : i + 3]
        for i, word in enumerate(argv)
        if word in ("--ro-bind", "--bind", "--ro-bind-try", "--overlay-src")
        and argv[i + 1].startswith(data)
    ]


@pytest.mark.parametrize("overlay", [True, False])
@pytest.mark.parametrize("block", [True, False])
def test_the_sandbox_shows_only_the_loader_folder(
    tmp_path, runner, settings, monkeypatch, overlay, block
):
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(
        game_sandbox, "runner_overlay_supported", lambda _b, _r: overlay
    )
    add_version(runner, "0.112.0")
    old = add_version(runner, "0.90.0")
    os.utime(old, (4e9, 4e9))
    exe = make_game(tmp_path, "mz")
    sandbox_home = game_sandbox.sandbox_folder(7)
    options = {"game_id": 7, "sandbox_enabled": True, "block_network": block}

    argv, env = start(exe, runner_scripts="cheat_menu", **options)
    folder = runner_scripts.loader_folder()
    own = [m for m in mounted(argv) if not m[1].startswith(sandbox_home)]
    assert own == [["--ro-bind", folder, folder]]
    assert env[runner_scripts.SCRIPTS_ENV] == "cheat_menu"
    # The old version ran last. Without an overlay the runner cannot see that,
    # and the newest one starts either way.
    assert argv[argv.index("--nwjsversion") + 1] == "0.112.0"
    assert "NWJSPATH" not in argv
    assert ("--unshare-net" in argv) == block

    argv, env = start(exe, runner_scripts="none", **options)
    assert not [m for m in mounted(argv) if not m[1].startswith(sandbox_home)]
    assert runner_scripts.SCRIPTS_ENV not in env


# --- NW.js versions ------------------------------------------------------------


def test_installed_versions(runner):
    assert nwjs_versions.installed_versions(str(runner)) == []
    newest = add_version(runner, "0.112.0")
    normal = add_version(runner, "0.90.0")
    sdk = add_version(runner, "0.90.0", sdk=True)
    only_sdk = add_version(runner, "0.72.0", sdk=True)
    broken = runner / "nwjs" / "nwjs-v0.99.0-linux-x64"
    broken.mkdir()
    (broken / "nw").touch()
    (runner / "nwjs" / "nwjs-v0.98.0-linux-x64").symlink_to(newest)
    (runner / "nwjs" / "www").mkdir()
    (runner / "nwjs" / "nwjs-v0.97.0-linux-x64").touch()
    found = nwjs_versions.installed_versions(str(runner))
    assert [(v.version, v.sdk, v.path) for v in found] == [
        ("0.112.0", False, str(newest)),
        ("0.90.0", False, str(normal)),
        ("0.72.0", True, str(only_sdk)),
    ]
    assert found[1].folders == (str(normal), str(sdk))
    (normal / "www").symlink_to("/")
    assert nwjs_versions.folder_size(str(normal)) < 100


def version_of(command, env):
    given = [
        command[i + 1] for i, word in enumerate(command) if word == "--nwjsversion"
    ]
    return given, env.get("NWJSPATH")


def test_the_version_of_a_game(tmp_path, runner, settings):
    exe = make_game(tmp_path, "mz")
    newest = add_version(runner, "0.112.0")
    assert version_of(*start(exe)) == ([], None)
    assert version_of(*start(exe, nwjs_version="0.112.0")) == (["0.112.0"], None)
    old = add_version(runner, "0.90.0")
    # 0.90.0 ran last, which decides for the runner alone.
    os.utime(newest, (1e9, 1e9))
    os.utime(old, (2e9, 2e9))
    assert version_of(*start(exe)) == (["0.112.0"], None)
    assert version_of(*start(exe, nwjs_version="0.90.0")) == (["0.90.0"], None)
    # mkxp-z runs this one without NW.js.
    assert version_of(*start(make_game(tmp_path, "xp"), nwjs_version="0.9.0")) == (
        [],
        None,
    )


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("%command% --nwjsversion 0.90.0", (["0.90.0"], None)),
        ("--chooselatestnwjs", ([], None)),
        ("--nwjspath /my/nw", ([], None)),
        ("NWJSPATH=/my/nw %command%", ([], "/my/nw")),
    ],
)
def test_launch_arguments_win(tmp_path, runner, settings, arguments, expected):
    exe = make_game(tmp_path, "mv")
    add_version(runner, "0.112.0")
    add_version(runner, "0.90.0")
    for chosen in ("", "0.112.0", "0.50.0"):
        started = start(exe, command_line_args=arguments, nwjs_version=chosen)
        assert version_of(*started) == expected


def test_versions_that_the_argument_cannot_reach(tmp_path, runner, settings):
    exe = make_game(tmp_path, "mv")
    normal = add_version(runner, "0.112.0")
    sdk = add_version(runner, "0.90.0", sdk=True)
    assert version_of(*start(exe, nwjs_version="0.90.0")) == ([], str(sdk))
    (runner / "packagefiles" / "usesdk.txt").touch()
    assert version_of(*start(exe, nwjs_version="0.90.0")) == (["0.90.0"], None)
    assert version_of(*start(exe)) == ([], str(normal))
    os.remove(runner / "packagefiles" / "usesdk.txt")
    # The runner searches 0.100.1 as text and would find 0.100.10 too.
    short = add_version(runner, "0.100.1")
    add_version(runner, "0.100.10")
    assert version_of(*start(exe, nwjs_version="0.100.1")) == ([], str(short))


def test_an_older_version_has_its_own_profile(tmp_path, runner, settings, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("CHROME_CONFIG_HOME", raising=False)
    monkeypatch.delenv("CHROME_USER_DATA_DIR", raising=False)
    exe = make_game(tmp_path, "mz")
    add_version(runner, "0.99.1")
    add_version(runner, "0.123.0")
    for newest in ("", "0.123.0"):
        assert "CHROME_CONFIG_HOME" not in start(exe, nwjs_version=newest)[1]
    _command, env = start(exe, nwjs_version="0.99.1")
    own = tmp_path / "config" / "wLib" / "nwjs-profiles" / "0.99.1"
    assert env["CHROME_CONFIG_HOME"] == str(own)


@pytest.mark.parametrize("variable", ["CHROME_CONFIG_HOME", "CHROME_USER_DATA_DIR"])
def test_the_users_own_profile_wins(tmp_path, runner, settings, monkeypatch, variable):
    monkeypatch.delenv("CHROME_CONFIG_HOME", raising=False)
    monkeypatch.delenv("CHROME_USER_DATA_DIR", raising=False)
    exe = make_game(tmp_path, "mz")
    add_version(runner, "0.99.1")
    add_version(runner, "0.123.0")
    _command, env = start(
        exe, command_line_args=f"{variable}=/mine %command%", nwjs_version="0.99.1"
    )
    names = ("CHROME_CONFIG_HOME", "CHROME_USER_DATA_DIR")
    assert {name: env[name] for name in names if name in env} == {variable: "/mine"}


def test_the_profile_of_a_sandboxed_game_is_in_its_own_home(
    tmp_path, runner, settings, monkeypatch
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(game_sandbox, "runner_overlay_supported", lambda _b, _r: True)
    exe = make_game(tmp_path, "mz")
    add_version(runner, "0.99.1")
    add_version(runner, "0.123.0")
    _command, env = start(exe, nwjs_version="0.99.1", game_id=7, sandbox_enabled=True)
    config = tmp_path / "home" / ".config"
    own = config / "wLib" / "nwjs-profiles" / "0.99.1"
    assert env["CHROME_CONFIG_HOME"] == str(own)
    _command, env = start(exe, game_id=7, sandbox_enabled=True)
    assert "CHROME_CONFIG_HOME" not in env
    # The game can write its home, so wLib's note is not there.
    note = Path(game_sandbox.sandbox_folder(7), "wLib/nwjs-profiles/shared-version")
    assert note.read_text() == "0.123.0"
    assert not (tmp_path / "config" / "wLib").exists()


def test_an_older_version_keeps_off_the_profile_of_a_removed_one(
    tmp_path, runner, settings, monkeypatch
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("CHROME_CONFIG_HOME", raising=False)
    monkeypatch.delenv("CHROME_USER_DATA_DIR", raising=False)
    exe = make_game(tmp_path, "mz")
    add_version(runner, "0.99.1")
    assert "CHROME_CONFIG_HOME" not in start(exe)[1]
    newest = add_version(runner, "0.123.0")
    assert "CHROME_CONFIG_HOME" not in start(exe)[1]
    shutil.rmtree(newest)
    own = tmp_path / "config" / "wLib" / "nwjs-profiles" / "0.99.1"
    for version in ("", "0.99.1"):
        assert start(exe, nwjs_version=version)[1]["CHROME_CONFIG_HOME"] == str(own)
    add_version(runner, "0.123.0")
    assert "CHROME_CONFIG_HOME" not in start(exe)[1]


def test_a_missing_version_stops_the_start(tmp_path, runner, settings):
    add_version(runner, "0.112.0")
    exe = make_game(tmp_path, "mz")
    result = start(exe, nwjs_version="0.90.0")
    assert result["code"] == "nwjs_version_missing"
    assert "NW.js 0.90.0 is not installed" in result["error"]
    assert "download" in result["error"]
    assert "default" in result["error"]


def test_tracked_and_steam_starts_pass_the_choices(tmp_path, runner, monkeypatch):
    """launch_tracked() is the start of the Library and of a Steam shortcut."""
    from core.database import add_game, init_db, update_game, update_setting
    from core.game_launch import launch_tracked, request_from_game
    from core.database import get_game

    init_db()
    update_setting(
        "rpgmaker_linux_runner_path",
        str(runner / "packagefiles" / "nwjsstart-cicpoffs.sh"),
    )
    exe = make_game(tmp_path, "mv")
    game_id = add_game("MV", str(exe))
    update_game(game_id, {"runner_scripts": "cheat_menu", "nwjs_version": "0.90.0"})
    launcher = MagicMock()
    launcher.launch.return_value = {"success": False, "error": "x"}
    request = request_from_game(get_game(game_id) or {})
    _ = launch_tracked(launcher, game_id, request)
    options = launcher.launch.call_args.kwargs
    assert options["runner_scripts"] == "cheat_menu"
    assert options["nwjs_version"] == "0.90.0"
    # The same start with the real launcher, as the Steam runner does it.
    result = launch_tracked(Launcher(), game_id, request)
    assert result["code"] == "nwjs_version_missing"
    update_game(game_id, {"runner_scripts": "", "nwjs_version": ""})
    _ = launch_tracked(launcher, game_id, request)
    options = launcher.launch.call_args.kwargs
    assert "runner_scripts" not in options
    assert "nwjs_version" not in options


def test_a_version_target_with_its_own_mode(tmp_path, runner):
    """The default runs with Wine; the options apply to the version that uses the runner."""
    from core.database import (
        add_game,
        add_game_launch_target,
        init_db,
        update_game,
        update_setting,
    )
    from core.game_launch import launch_tracked

    init_db()
    start_script = str(runner / "packagefiles" / "nwjsstart-cicpoffs.sh")
    update_setting("rpgmaker_linux_runner_path", start_script)
    update_setting("proton_path", "/usr/bin/wine")
    old = make_game(tmp_path, "mv")
    new = make_game(tmp_path, "mz")
    game_id = add_game("Two", str(old))
    update_game(game_id, {"launch_mode": "wine_proton", "runner_scripts": "cheat_menu"})
    _ = add_game_launch_target(game_id, "New", str(new), launch_mode="rpgmaker_linux")
    commands = []
    for exe in (old, new):
        # The start fails after the command is known, so nothing keeps running.
        with patch("subprocess.Popen", side_effect=OSError("stop")) as popen:
            _ = launch_tracked(
                Launcher(),
                game_id,
                {"exe_path": str(exe), "launch_mode": "wine_proton"},
            )
        commands.append(popen.call_args.args[0])
    assert start_script not in commands[0]
    assert package_file() not in commands[0]
    assert commands[1][0] == start_script
    assert package_file() in commands[1]
