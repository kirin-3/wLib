# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import threading
from pathlib import Path

import pytest

from core.api import Api
from core.database import add_game, init_db
from core.game_tools import detect_engine, game_tool_folder
from test_renpy_tools import build_rpa
from test_rgss_tools import build_rgss_v3
from test_rpgm_tools import KEY, PNG, encrypt, system_json


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path_factory, monkeypatch):
    db_dir = tmp_path_factory.mktemp("tools-db")
    monkeypatch.setattr("core.database.DB_PATH", str(db_dir / "tools.db"))
    init_db()


def renpy_game(tmp_path: Path) -> tuple[Path, int]:
    folder = tmp_path / "RenPy"
    (folder / "renpy").mkdir(parents=True)
    (folder / "game").mkdir()
    exe = folder / "game.sh"
    exe.touch()
    game_id = add_game("RenPy", str(exe))
    assert game_id is not None
    return folder, game_id


def mv_game(tmp_path: Path) -> tuple[Path, int]:
    folder = tmp_path / "MV"
    root = folder / "www"
    system_json(root)
    for rel in ("img/faces/Actor1.rpgmvp", "audio/bgm/Theme.rpgmvo"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encrypt(PNG))
    exe = folder / "Game.exe"
    exe.touch()
    game_id = add_game("MV", str(exe))
    assert game_id is not None
    return folder, game_id


# ── 1.1 Folder and engine detection ──


def test_detect_engine_variants(tmp_path):
    renpy, _ = renpy_game(tmp_path)
    mv, _ = mv_game(tmp_path)
    mz = tmp_path / "MZ"
    system_json(mz)
    unity = tmp_path / "Unity"
    (unity / "Game_Data").mkdir(parents=True)

    assert detect_engine(str(renpy)) == "renpy"
    assert detect_engine(str(mv)) == "rpgm"
    assert detect_engine(str(mz)) == "rpgm"
    assert detect_engine(str(unity)) == ""
    assert detect_engine(str(tmp_path / "missing")) == ""
    assert detect_engine("") == ""
    with pytest.raises(ValueError):
        _ = game_tool_folder({"exe_path": ""})
    assert game_tool_folder({"exe_path": str(renpy / "game.sh")}) == str(renpy)


def test_detect_engine_rgss_variants(tmp_path):
    # VX Ace with archive
    vxace = tmp_path / "VXAce"
    vxace.mkdir()
    (vxace / "Game.rgss3a").write_bytes(b"RGSSAD\x00\x03")
    assert detect_engine(str(vxace)) == "rgss"

    # XP after switch (backup archive + Data/Scripts.rxdata)
    xp_switched = tmp_path / "XP"
    (xp_switched / "Data").mkdir(parents=True)
    (xp_switched / "Game.RGSSAD.wlib-backup").write_bytes(b"RGSSAD\x00\x01")
    (xp_switched / "Data" / "Scripts.rxdata").write_bytes(b"scripts")
    assert detect_engine(str(xp_switched)) == "rgss"

    # Loose scripts only (case-insensitive)
    loose = tmp_path / "LooseRGSS"
    (loose / "data").mkdir(parents=True)
    (loose / "data" / "scripts.rvdata2").write_bytes(b"scripts")
    assert detect_engine(str(loose)) == "rgss"

    # MV game with a stray .rgss3a stays "rpgm"
    mv, _ = mv_game(tmp_path)
    (mv / "Stray.rgss3a").write_bytes(b"RGSSAD\x00\x03")
    assert detect_engine(str(mv)) == "rpgm"

    # RPG Maker 2003 folder has no engine
    rm2k3 = tmp_path / "RM2003"
    rm2k3.mkdir()
    (rm2k3 / "RPG_RT.exe").touch()
    (rm2k3 / "RPG_RT.ldb").write_bytes(b"ldb")
    (rm2k3 / "RPG_RT.lmt").write_bytes(b"lmt")
    assert detect_engine(str(rm2k3)) == ""


# ── 1.3 Support ──


def test_tool_support(tmp_path):
    api = Api()
    _, renpy_id = renpy_game(tmp_path)
    _, mv_id = mv_game(tmp_path)
    unity = tmp_path / "Unity"
    unity.mkdir()
    unity_id = add_game("Unity", str(unity / "game.exe"))
    wishlist_id = add_game("Wish", "")

    assert api.get_game_tool_support(renpy_id) == {"success": True, "engine": "renpy"}
    assert api.get_game_tool_support(mv_id) == {"success": True, "engine": "rpgm"}
    assert api.get_game_tool_support(unity_id)["engine"] == ""
    (unity / "UnityPlayer.dll").touch()
    assert api.get_game_tool_support(unity_id)["engine"] == "unity"
    assert api.get_game_tool_support(wishlist_id) == {"success": True, "engine": ""}
    assert api.get_game_tool_support(999)["success"] is False
    assert api.get_game_tool_support(None)["success"] is False
    assert api.get_game_tools(999)["success"] is False


# ── 1.2 Status, busy rule, running games ──


def test_tool_run_rejects_second_run_and_resets_on_error(tmp_path):
    from core.game_tools import GameToolError

    api = Api()
    with api._tool_run(1, "extract"):
        assert api.get_game_tool_status(1)["running"] is True
        assert api.get_game_tool_status(1)["action"] == "extract"
        with pytest.raises(GameToolError, match="already running"):
            with api._tool_run(1, "decrypt"):
                pytest.fail("second run must be rejected")
        with api._tool_run(2, "decrypt"):
            pass
    assert api.get_game_tool_status(1)["running"] is False

    with pytest.raises(RuntimeError):
        with api._tool_run(1, "extract"):
            raise RuntimeError("boom")
    assert api.get_game_tool_status(1)["running"] is False
    with api._tool_run(1, "extract"):
        pass


def test_tool_run_rejects_running_game(tmp_path, monkeypatch):
    from core.game_tools import GameToolError

    api = Api()
    monkeypatch.setattr(api, "get_running_games", lambda: [5])
    with pytest.raises(GameToolError, match="Close the game"):
        with api._tool_run(5, "decrypt"):
            pytest.fail("running game must be rejected")
    assert api.get_game_tool_status(5)["running"] is False


def test_cancel_sets_flag_the_callback_reads():
    api = Api()
    assert api.cancel_game_tool(1)["success"] is False
    with api._tool_run(1, "extract"):
        cancelled = api._tool_cancelled(1)
        progress = api._tool_progress(1)
        assert cancelled() is False
        progress(3, 10, "a.png")
        status = api.get_game_tool_status(1)
        assert (status["done"], status["total"], status["current"]) == (3, 10, "a.png")
        assert api.cancel_game_tool(1)["success"] is True
        assert cancelled() is True
    assert api.get_game_tool_status(1)["cancel"] is False


def test_actions_refuse_running_game_and_change_nothing(tmp_path, monkeypatch):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    result = api.set_renpy_console(game_id, True, False)
    assert result["success"] is False
    assert "Close the game" in str(result["error"])
    assert not (folder / "game" / "zzz_wlib_console.rpy").exists()


# ── 2.2 Console ──


def test_console_api(tmp_path):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    rpy = folder / "game" / "zzz_wlib_console.rpy"

    assert api.set_renpy_console(game_id, True, False)["state"] == "on"
    assert "config.console = True" in rpy.read_text(encoding="utf-8")
    assert api.get_game_tools(game_id)["renpy"]["console"] == "on"
    assert api.set_renpy_console(game_id, True, True)["state"] == "developer"
    assert api.set_renpy_console(game_id, False, False)["state"] == "off"
    assert not rpy.exists()

    assert api.set_renpy_console(game_id, "yes", False)["success"] is False
    assert api.set_renpy_console(999, True, False)["success"] is False
    _, mv_id = mv_game(tmp_path)
    rejected = api.set_renpy_console(mv_id, True, False)
    assert rejected["success"] is False
    assert not (tmp_path / "MV" / "game").exists()


# ── 3.4 Extraction ──


def test_extract_api_both_modes_and_listing(tmp_path):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    build_rpa(folder / "game" / "images.rpa", {"bg/room.png": b"png", "s.rpyc": b"c"})
    (folder / "game" / "bad.rpa").write_bytes(b"RPA-9.9 0\n")
    build_rpa(folder / "game" / "0x52_URM.rpa", {"u": b"u"})

    tools = api.get_game_tools(game_id)
    listed = {a["name"]: a for a in tools["renpy"]["archives"]}
    assert set(listed) == {"images.rpa", "bad.rpa"}
    assert listed["images.rpa"]["format"] == "RPA-3.0"
    assert "path" not in listed["images.rpa"]
    assert tools["renpy"]["urm"]["renpy"] is True

    out = tmp_path / "rip"
    out.mkdir()
    result = api.extract_renpy_archives(game_id, {"mode": "folder", "output": str(out)})
    assert result["success"] is True
    assert result["files"] == 2
    assert result["unsupported"] == ["bad.rpa"]
    assert (out / "images" / "bg" / "room.png").read_bytes() == b"png"
    assert api.get_game_tool_status(game_id)["running"] is False

    placed = api.extract_renpy_archives(game_id, {"mode": "in_place"})
    assert placed["success"] is True
    assert placed["files"] == 1
    assert placed["skipped_scripts"] == 1
    assert (folder / "game" / "bg" / "room.png").read_bytes() == b"png"


@pytest.mark.parametrize("limit_names", [False, True])
def test_extract_api_reports_files_that_failed_to_write(
    tmp_path, monkeypatch, limit_names
):
    from core import renpy_tools

    monkeypatch.setattr(renpy_tools, "drive_limits_names", lambda _folder: limit_names)
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    # The second entry cannot be written: its parent path is already a file on disk.
    # Pre-creating the blocker avoids NameMapper numbering an in-archive collision
    # on Windows or exFAT drives.
    build_rpa(folder / "game" / "images.rpa", {"ok": b"1", "a/b": b"2"})
    out = tmp_path / "rip"
    (out / "images").mkdir(parents=True)
    (out / "images" / "a").write_bytes(b"blocker")

    result = api.extract_renpy_archives(game_id, {"mode": "folder", "output": str(out)})

    assert result["success"] is True
    assert result["files"] == 1
    assert result["failed"] == 1
    assert "1 failed" in str(result["message"])
    assert (out / "images" / "ok").read_bytes() == b"1"


def test_extract_api_rejects_bad_output_and_non_renpy(tmp_path):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    build_rpa(folder / "game" / "images.rpa", {"a": b"1"})
    for options in (
        {"mode": "folder", "output": str(folder / "game")},
        {"mode": "folder", "output": "relative"},
        {"mode": "folder", "output": str(tmp_path / "missing")},
        {"mode": "folder"},
        {"mode": "weird"},
        None,
    ):
        assert api.extract_renpy_archives(game_id, options)["success"] is False
    assert sorted(p.name for p in (folder / "game").iterdir()) == ["images.rpa"]
    _, mv_id = mv_game(tmp_path)
    assert api.extract_renpy_archives(mv_id, {"mode": "in_place"})["success"] is False


def test_extract_api_blocks_a_concurrent_run(tmp_path):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    build_rpa(folder / "game" / "images.rpa", {"a": b"1"})
    with api._tool_run(game_id, "decrypt"):
        result = api.extract_renpy_archives(game_id, {"mode": "in_place"})
    assert result["success"] is False
    assert "already running" in str(result["error"])
    assert not (folder / "game" / "a").exists()


# ── 4.4 RPG Maker ──


def test_rpgm_api_decrypt_and_switch(tmp_path):
    api = Api()
    folder, game_id = mv_game(tmp_path)
    root = folder / "www"
    system_path = root / "data" / "System.json"

    state = api.get_game_tools(game_id)["rpgm"]
    assert state == {
        "encrypted": 2,
        "images": 1,
        "audio": 1,
        "missing": 2,
        "key_source": "system",
        "use_decrypted": False,
        "backup": False,
    }
    refused = api.set_rpgm_use_decrypted(game_id, True)
    assert refused["success"] is False
    assert "2 encrypted" in str(refused["error"])
    assert json.loads(system_path.read_text())["hasEncryptedImages"] is True

    result = api.decrypt_rpgm_assets(game_id)
    assert result["success"] is True
    assert result["decrypted"] == 2
    assert (root / "img/faces/Actor1.png").read_bytes() == PNG
    assert api.get_game_tools(game_id)["rpgm"]["missing"] == 0

    on = api.set_rpgm_use_decrypted(game_id, True)
    assert on == {"success": True, "use_decrypted": True}
    after = api.get_game_tools(game_id)["rpgm"]
    assert after["use_decrypted"] is True and after["backup"] is True
    assert json.loads(system_path.read_text())["encryptionKey"] == KEY

    off = api.set_rpgm_use_decrypted(game_id, False)
    assert off["use_decrypted"] is False
    assert api.set_rpgm_use_decrypted(game_id, "on")["success"] is False


def test_rpgm_api_rejects_non_rpgm_and_unknown(tmp_path):
    api = Api()
    _, renpy_id = renpy_game(tmp_path)
    assert api.decrypt_rpgm_assets(renpy_id)["success"] is False
    assert api.set_rpgm_use_decrypted(renpy_id, True)["success"] is False
    assert api.decrypt_rpgm_assets(999)["success"] is False


def test_rpgm_api_nothing_to_decrypt_and_key_recovery(tmp_path):
    api = Api()
    folder = tmp_path / "Plain"
    system_json(folder / "www")
    (folder / "Game.exe").touch()
    plain_id = add_game("Plain", str(folder / "Game.exe"))
    result = api.decrypt_rpgm_assets(plain_id)
    assert result["success"] is False
    assert "not encrypted" in str(result["error"])

    mv, mv_id = mv_game(tmp_path)
    system_json(mv / "www", encryptionKey="")
    assert api.get_game_tools(mv_id)["rpgm"]["key_source"] == "recovered"
    recovered = api.decrypt_rpgm_assets(mv_id)
    assert recovered["key_source"] == "recovered"
    assert "key recovered" in str(recovered["message"])


def test_rpgm_api_survives_malformed_system_json(tmp_path):
    api = Api()
    folder = tmp_path / "Deep"
    data = folder / "www" / "data"
    data.mkdir(parents=True)
    (data / "System.json").write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")
    (folder / "Game.exe").touch()
    game_id = add_game("Deep", str(folder / "Game.exe"))

    state = api.get_game_tools(game_id)
    assert state["success"] is True
    assert state["rpgm"]["use_decrypted"] is False
    assert state["rpgm"]["key_source"] == ""

    refused = api.set_rpgm_use_decrypted(game_id, True)
    assert refused["success"] is False
    assert "System.json" in str(refused["error"])


def test_status_is_visible_while_a_run_is_in_flight(tmp_path, monkeypatch):
    api = Api()
    folder, game_id = renpy_game(tmp_path)
    build_rpa(folder / "game" / "images.rpa", {f"f{i}": b"x" for i in range(3)})
    out = tmp_path / "rip"
    out.mkdir()
    gate = threading.Event()
    reached = threading.Event()
    from core import renpy_tools

    real = renpy_tools._write_entry

    def slow(*args, **kwargs):
        reached.set()
        assert gate.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(renpy_tools, "_write_entry", slow)
    results: list[dict[str, object]] = []
    thread = threading.Thread(
        target=lambda: results.append(
            api.extract_renpy_archives(game_id, {"mode": "folder", "output": str(out)})
        )
    )
    thread.start()
    assert reached.wait(5)
    status = api.get_game_tool_status(game_id)
    assert status["running"] is True and status["total"] == 3
    assert api.cancel_game_tool(game_id)["success"] is True
    gate.set()
    thread.join(5)
    assert results[0]["success"] is True
    assert results[0]["cancelled"] is True


def test_unity_api_guards_and_catalog(tmp_path, monkeypatch):
    from core import unity_tools

    api = Api()
    folder = tmp_path / "Unity"
    folder.mkdir()
    exe = folder / "Game.exe"
    exe.touch()
    (folder / "UnityPlayer.dll").touch()
    (folder / "GameAssembly.dll").touch()
    game_id = add_game("Unity", str(exe))
    assert api.get_game_tool_support(game_id)["engine"] == "unity"
    state = api.get_game_tools(game_id)
    assert state["unity"]["build"]["backend"] == "il2cpp"
    assert api.install_bepinex(game_id, {"build_id": "x"})["success"] is False
    monkeypatch.setattr(unity_tools, "_pe_arch", lambda _: "x64")
    calls = []
    builds = [
        {
            "id": "6.0.0-be.1",
            "major": 6,
            "backend": "il2cpp",
            "channel": "be",
            "url": "https://example.test/a",
            "file_name": "a.zip",
            "sha256": "",
        }
    ]

    def fetch(*args):
        calls.append(args)
        return builds, ["warning"]

    monkeypatch.setattr(unity_tools, "list_versions", fetch)
    response = api.list_bepinex_versions(game_id)
    assert response["recommended"]["id"] == "6.0.0-be.1" and response["warnings"] == [
        "warning"
    ]
    api.list_bepinex_versions(game_id)
    assert len(calls) == 1
    assert api.install_bepinex(game_id, {"build_id": "missing"})["success"] is False
    with api._tool_run(game_id, "other"):
        assert api.uninstall_bepinex(game_id, {})["success"] is False
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    assert api.restore_bepinex(game_id)["success"] is False
    assert api.install_bepinex(999, {"build_id": "x"})["success"] is False


def test_unity_linux_actions_rejected(tmp_path):
    api = Api()
    folder = tmp_path / "UnityLinux"
    folder.mkdir()
    (folder / "UnityPlayer.so").touch()
    game_id = add_game("Unity", str(folder / "Game.x86_64"))
    assert api.get_game_tools(game_id)["unity"]["platform"] == "linux"
    assert api.uninstall_bepinex(game_id, {})["success"] is False
    assert api.restore_bepinex(game_id)["success"] is False


def test_unity_install_api_result_and_mismatch(tmp_path, monkeypatch):
    import zipfile
    from core import unity_tools

    folder = tmp_path / "UnityInstall"
    folder.mkdir()
    exe = folder / "Game.exe"
    exe.touch()
    (folder / "UnityPlayer.dll").touch()
    (folder / "GameAssembly.dll").touch()
    game_id = add_game("Unity", str(exe))
    monkeypatch.setattr(unity_tools, "_pe_arch", lambda _: "x64")
    archive = tmp_path / "build.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("BepInEx/core/BepInEx.Core.dll", "x")
        z.writestr("BepInEx/core/BepInEx.Unity.IL2CPP.dll", "x")
        z.writestr("winhttp.dll", "x")
    builds = [
        {
            "id": "bad",
            "major": 5,
            "backend": "mono",
            "channel": "stable",
            "url": "https://example.test/a",
            "file_name": "a.zip",
            "sha256": "",
        },
        {
            "id": "good",
            "major": 6,
            "backend": "il2cpp",
            "channel": "be",
            "url": "https://example.test/a",
            "file_name": "a.zip",
            "sha256": "",
        },
    ]
    monkeypatch.setattr(unity_tools, "list_versions", lambda *args: (builds, []))
    monkeypatch.setattr(unity_tools, "download_cached", lambda *args, **kwargs: archive)
    api = Api()
    assert api.install_bepinex(game_id, {"build_id": "bad"})["success"] is False
    result = api.install_bepinex(game_id, {"build_id": "good"})
    assert result["success"] is True and "internet" in result["warning"]
    assert (folder / "winhttp.dll").exists()
    assert (
        api.uninstall_bepinex(game_id, {"remove_user_data": False})["success"] is True
    )
    assert api.restore_bepinex(game_id)["success"] is True


# ── RGSS API ──


def rgss_game(tmp_path: Path) -> tuple[Path, int]:
    folder = tmp_path / "VXAce"
    folder.mkdir()
    (folder / "Game.ini").write_text("[Game]\nTitle=VXAce\n", encoding="utf-8")
    build_rgss_v3(
        folder / "Game.rgss3a",
        [
            ("Data\\Scripts.rvdata2", b"scripts"),
            ("Graphics\\Pictures\\title.png", b"png123"),
        ],
    )
    exe = folder / "Game.exe"
    exe.touch()
    game_id = add_game("VXAce", str(exe))
    assert game_id is not None
    return folder, game_id


def test_rgss_api_state_extract_and_switch(tmp_path):
    api = Api()
    folder, game_id = rgss_game(tmp_path)

    assert api.get_game_tool_support(game_id) == {"success": True, "engine": "rgss"}
    tools = api.get_game_tools(game_id)
    assert tools["success"] is True
    assert tools["engine"] == "rgss"
    state = tools["rgss"]
    assert state["missing"] == 2
    assert state["differs"] == 0
    assert state["use_extracted"] is False
    assert state["backup"] is False
    assert state["archives"][0]["name"] == "Game.rgss3a"
    assert state["archives"][0]["format"] == "RGSSAD v3"
    assert state["archives"][0]["supported"] is True
    assert state["archives"][0]["entries"] == 2

    # Switch refuses before extraction
    refused = api.set_rgss_use_extracted(game_id, True)
    assert refused["success"] is False
    assert "2" in str(refused["error"])

    # Folder extraction leaves game untouched
    out = tmp_path / "rip"
    out.mkdir()
    folder_res = api.extract_rgss_archives(
        game_id, {"mode": "folder", "output": str(out)}
    )
    assert folder_res["success"] is True
    assert folder_res["files"] == 2
    assert "Extracted 2 files" in str(folder_res["message"])
    assert (out / "Game" / "Data" / "Scripts.rvdata2").read_bytes() == b"scripts"
    assert not (folder / "Data" / "Scripts.rvdata2").exists()

    # In-place extraction writes into game folder
    in_place = api.extract_rgss_archives(game_id, {"mode": "in_place"})
    assert in_place["success"] is True
    assert in_place["files"] == 2
    assert (folder / "Data" / "Scripts.rvdata2").read_bytes() == b"scripts"

    # Switch on and off
    on = api.set_rgss_use_extracted(game_id, True)
    assert on == {"success": True, "use_extracted": True}
    assert (folder / "Game.rgss3a.wlib-backup").is_file()
    assert not (folder / "Game.rgss3a").exists()
    assert api.get_game_tools(game_id)["rgss"]["use_extracted"] is True

    off = api.set_rgss_use_extracted(game_id, False)
    assert off == {"success": True, "use_extracted": False}
    assert (folder / "Game.rgss3a").is_file()
    assert not (folder / "Game.rgss3a.wlib-backup").exists()


def test_rgss_api_refusals(tmp_path, monkeypatch):
    api = Api()
    folder, game_id = rgss_game(tmp_path)
    _, renpy_id = renpy_game(tmp_path)

    # Wrong engine refusal
    wrong_extract = api.extract_rgss_archives(renpy_id, {"mode": "in_place"})
    assert wrong_extract["success"] is False
    assert "RPG Maker XP/VX/VX Ace" in str(wrong_extract["error"])
    wrong_switch = api.set_rgss_use_extracted(renpy_id, True)
    assert wrong_switch["success"] is False
    assert "RPG Maker XP/VX/VX Ace" in str(wrong_switch["error"])

    # Non-boolean enabled refusal
    bad_bool = api.set_rgss_use_extracted(game_id, "yes")
    assert bad_bool["success"] is False
    assert "boolean" in str(bad_bool["error"]).lower()
    assert api.set_rgss_use_extracted(game_id, 1)["success"] is False

    # Running-game refusal
    _ = api.extract_rgss_archives(game_id, {"mode": "in_place"})
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    running_extract = api.extract_rgss_archives(game_id, {"mode": "in_place"})
    assert running_extract["success"] is False
    assert "Close the game" in str(running_extract["error"])
    running_switch = api.set_rgss_use_extracted(game_id, True)
    assert running_switch["success"] is False
    assert "Close the game" in str(running_switch["error"])
    assert (folder / "Game.rgss3a").is_file()
    assert not (folder / "Game.rgss3a.wlib-backup").exists()


# ── RPG Maker plugin manager ──


def plugin_game(tmp_path: Path, engine: str = "mz") -> tuple[Path, int]:
    from test_rpgm_plugins import entry, make_game, write_plugin

    root = make_game(
        tmp_path, [entry("Core"), entry("User"), entry("Off", False)], engine=engine
    )
    write_plugin(root, "User", "/*:\n * @base Core\n */\n")
    (root / "js" / "plugins.js").write_text(
        (root / "js" / "plugins.js")
        .read_text(encoding="utf-8")
        .replace('"description":""', '"description":"x\\ud800"', 1),
        encoding="utf-8",
    )
    exe = root / "Game.exe"
    exe.touch()
    game_id = add_game("Plugins", str(exe))
    assert game_id is not None
    return root, game_id


@pytest.mark.parametrize("engine", ["mv", "mz"])
def test_rpgm_plugins_api_success(tmp_path, engine):
    api = Api()
    root, game_id = plugin_game(tmp_path, engine)
    state = api.get_rpgm_plugins(game_id)
    assert state["success"] is True
    assert state["engine"] == engine
    entries = state["entries"]
    assert [e["name"] for e in entries] == ["Core", "User", "Off"]
    assert entries[0]["needed_by"] == (["User"] if engine == "mz" else [])
    assert entries[0]["description"] == "x�"
    _ = json.dumps(state, ensure_ascii=False).encode("utf-8")

    result = api.set_rpgm_plugin_enabled(game_id, 0, False, state["revision"])
    assert result["success"] is True
    assert result["entries"][0]["enabled"] is False
    assert result["backup"]["state"] == "toggles"
    issues = result["entries"][1]["issues"]
    assert [i["code"] for i in issues] == (
        ["missing_dependency"] if engine == "mz" else []
    )
    restored = api.restore_rpgm_plugins(game_id, result["revision"], False)
    assert restored["success"] is True
    assert restored["backup"]["state"] == "same"
    assert (root / "js" / "plugins.js.wlib-backup").exists()
    assert api.get_game_tool_status(game_id)["running"] is False


def test_rpgm_plugins_api_rejects_bad_input(tmp_path):
    api = Api()
    _root, game_id = plugin_game(tmp_path)
    revision = api.get_rpgm_plugins(game_id)["revision"]
    assert api.get_rpgm_plugins(999)["error"] == "Game not found"
    assert api.set_rpgm_plugin_enabled(999, 0, False, revision)["success"] is False
    renpy_folder, renpy_id = renpy_game(tmp_path)
    assert "not an RPG Maker" in str(api.get_rpgm_plugins(renpy_id)["error"])
    assert "not made with RPG Maker" in str(
        api.set_rpgm_plugin_enabled(renpy_id, 0, False, "")["error"]
    )
    for args in (
        (True, False, revision),
        ("0", False, revision),
        (0.0, False, revision),
        (0, "false", revision),
        (0, False, None),
    ):
        result = api.set_rpgm_plugin_enabled(game_id, *args)
        assert result["success"] is False
    assert api.restore_rpgm_plugins(game_id, None, True)["success"] is False
    assert api.restore_rpgm_plugins(game_id, revision, "yes")["success"] is False
    assert api.set_rpgm_plugin_enabled(game_id, 7, False, revision)["success"] is False


def test_rpgm_plugins_api_stale_and_refused_restore(tmp_path):
    api = Api()
    root, game_id = plugin_game(tmp_path)
    path = root / "js" / "plugins.js"
    state = api.get_rpgm_plugins(game_id)
    path.write_bytes(path.read_bytes() + b"\n")
    result = api.set_rpgm_plugin_enabled(game_id, 0, False, state["revision"])
    assert result["success"] is False
    assert result["code"] == "stale"
    assert not (root / "js" / "plugins.js.wlib-backup").exists()
    assert api.restore_rpgm_plugins(game_id, "x", False)["code"] == "stale"

    (root / "js" / "plugins.js.wlib-backup").write_text(
        'var $plugins = [{"name":"Core","status":true}];', encoding="utf-8"
    )
    revision = api.get_rpgm_plugins(game_id)["revision"]
    before = path.read_bytes()
    refused = api.restore_rpgm_plugins(game_id, revision, False)
    assert refused["success"] is False
    assert "code" not in refused
    assert path.read_bytes() == before


@pytest.mark.parametrize("busy", ["running", "installing", "moving", "tool"])
def test_rpgm_plugins_api_refused_while_busy(tmp_path, monkeypatch, busy):
    api = Api()
    root, game_id = plugin_game(tmp_path)
    path = root / "js" / "plugins.js"
    before = path.read_bytes()
    revision = api.get_rpgm_plugins(game_id)["revision"]
    if busy == "running":
        monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    elif busy == "installing":
        api._archive_install_status["running"] = True
        api._archive_install_game_id = game_id
    elif busy == "moving":
        monkeypatch.setattr(
            api, "_game_files_busy_reason", lambda _gid, **_kw: "Moving"
        )
    else:
        api._tool_status[game_id] = {"running": True, "action": "decrypt"}
    result = api.set_rpgm_plugin_enabled(game_id, 0, False, revision)
    assert result["success"] is False
    restore = api.restore_rpgm_plugins(game_id, revision, True)
    assert restore["success"] is False
    assert path.read_bytes() == before
    assert not (root / "js" / "plugins.js.wlib-backup").exists()


def test_launch_refused_during_plugin_write(tmp_path, monkeypatch):
    from core import rpgm_plugins

    api = Api()
    _root, game_id = plugin_game(tmp_path)
    revision = api.get_rpgm_plugins(game_id)["revision"]
    seen: list[str | None] = []
    real = rpgm_plugins.set_plugin_enabled

    def spy(*args, **kwargs):
        with api._status_lock:
            seen.append(api._game_busy_reason(game_id))
        return real(*args, **kwargs)

    monkeypatch.setattr(rpgm_plugins, "set_plugin_enabled", spy)
    assert api.set_rpgm_plugin_enabled(game_id, 0, False, revision)["success"] is True
    assert seen and "mod tool" in str(seen[0])
    with api._status_lock:
        assert api._game_busy_reason(game_id) is None


def test_rpgm_plugin_install_bridge_validation_running_stale_target_and_damaged_shelf(
    tmp_path, monkeypatch
):
    import os

    from core import database as db
    from core import host_platform

    api = Api()
    root, game_id = plugin_game(tmp_path / "main")
    state = api.get_rpgm_plugins(game_id)
    assert state["success"] is True
    assert state["shelf"]["available"] is True
    assert state["add_again"] == []
    assert all(e["added"] is False for e in state["entries"])

    src = tmp_path / "FpsLimit.js"
    src.write_text(
        "/*:\n * @target MZ\n * @plugindesc Limit FPS\n * @param Limit\n * @default 60\n */\n",
        encoding="utf-8",
    )

    # Wrong argument types on every new bridge method
    assert api.inspect_rpgm_plugin(game_id, "not-a-dict")["success"] is False
    assert api.inspect_rpgm_plugin(game_id, {"path": str(src)}, 123)["success"] is False
    assert api.add_rpgm_plugin(game_id, "bad", {})["success"] is False
    assert api.add_rpgm_plugin(game_id, {"path": str(src)}, "bad")["success"] is False
    assert (
        api.add_rpgm_plugin(
            game_id,
            {"path": str(src)},
            {"name": 1, "sha256": "x", "revision": "r"},
        )["success"]
        is False
    )
    assert (
        api.add_rpgm_plugin(
            game_id,
            {"path": str(src)},
            {
                "name": "FpsLimit",
                "sha256": "x",
                "revision": "r",
                "replace_shelf": "yes",
            },
        )["success"]
        is False
    )
    assert api.add_rpgm_plugins_again(game_id, 123)["success"] is False
    assert api.remove_rpgm_plugin(game_id, True, "rev")["success"] is False
    assert api.remove_rpgm_plugin(game_id, 0, 123)["success"] is False
    assert api.delete_shelf_rpgm_plugin(123)["success"] is False
    assert api.delete_shelf_rpgm_plugin("   ")["success"] is False

    # Inspect and add
    preview = api.inspect_rpgm_plugin(game_id, {"path": str(src)})
    assert preview["success"] is True
    assert preview["can_add"] is True

    # Running game refuses add, add_again, remove, dismiss
    with monkeypatch.context() as mp:
        mp.setattr(api, "get_running_games", lambda: [game_id])
        for res in (
            api.add_rpgm_plugin(
                game_id,
                {"path": str(src)},
                {
                    "name": "FpsLimit",
                    "sha256": preview["sha256"],
                    "revision": preview["revision"],
                },
            ),
            api.add_rpgm_plugins_again(game_id, preview["revision"]),
            api.remove_rpgm_plugin(game_id, 0, preview["revision"]),
            api.dismiss_rpgm_plugins(game_id),
        ):
            assert res["success"] is False
            assert "Close the game" in str(res["error"])

    # Stale revision returns code == "stale"
    stale_add = api.add_rpgm_plugin(
        game_id,
        {"path": str(src)},
        {
            "name": "FpsLimit",
            "sha256": preview["sha256"],
            "revision": "0" * 64,
        },
    )
    assert stale_add["success"] is False
    assert stale_add["code"] == "stale"

    # Real add succeeds
    added = api.add_rpgm_plugin(
        game_id,
        {"path": str(src)},
        {
            "name": "FpsLimit",
            "sha256": preview["sha256"],
            "revision": preview["revision"],
        },
    )
    assert added["success"] is True
    assert any(e["name"] == "FpsLimit" and e["added"] is True for e in added["entries"])
    assert len(added["shelf"]["plugins"]) == 1

    # Shelf conflict requires replace_shelf=True
    alt_root, alt_game_id = plugin_game(tmp_path / "alt")
    src2 = tmp_path / "FpsLimit_v2.js"
    src2.write_text("/*:\n * @target MZ\n */\n// v2\n", encoding="utf-8")
    p2 = api.inspect_rpgm_plugin(alt_game_id, {"path": str(src2)}, "FpsLimit")
    assert p2["shelf_conflict"] is not None
    conflict = api.add_rpgm_plugin(
        alt_game_id,
        {"path": str(src2)},
        {"name": "FpsLimit", "sha256": p2["sha256"], "revision": p2["revision"]},
    )
    assert conflict["success"] is False
    assert conflict["code"] == "shelf_conflict"
    replaced = api.add_rpgm_plugin(
        alt_game_id,
        {"path": str(src2)},
        {
            "name": "FpsLimit",
            "sha256": p2["sha256"],
            "revision": p2["revision"],
            "replace_shelf": True,
        },
    )
    assert replaced["success"] is True

    # target_id works for an alternate version of the same game
    from test_rpgm_plugins import entry, make_game

    v2_root = make_game(tmp_path / "v2", [entry("Base")], engine="mz")
    v2_exe = v2_root / "Game.exe"
    v2_exe.write_bytes(b"")
    v2_target = db.add_game_launch_target(
        game_id, "v2", str(v2_exe), version_kind="installed", version="2.0"
    )
    assert v2_target is not None
    v2_target_id = v2_target["id"]
    v2_state = api.get_rpgm_plugins(game_id, target_id=v2_target_id)
    assert v2_state["success"] is True
    assert [a["name"] for a in v2_state["add_again"]] == ["FpsLimit"]
    v2_again = api.add_rpgm_plugins_again(
        game_id, v2_state["revision"], target_id=v2_target_id
    )
    assert v2_again["success"] is True
    assert any(
        e["name"] == "FpsLimit" and e["added"] is True for e in v2_again["entries"]
    )

    # Remove (with target_id and on default version) and delete shelf plugin
    v2_fps_idx = next(
        e["index"] for e in v2_again["entries"] if e["name"] == "FpsLimit"
    )
    v2_removed = api.remove_rpgm_plugin(
        game_id, v2_fps_idx, v2_again["revision"], target_id=v2_target_id
    )
    assert v2_removed["success"] is True
    assert all(e["name"] != "FpsLimit" for e in v2_removed["entries"])

    alt_fps_idx = next(
        e["index"] for e in replaced["entries"] if e["name"] == "FpsLimit"
    )
    removed = api.remove_rpgm_plugin(alt_game_id, alt_fps_idx, replaced["revision"])
    assert removed["success"] is True
    assert all(e["name"] != "FpsLimit" for e in removed["entries"])
    deleted = api.delete_shelf_rpgm_plugin("FpsLimit")
    assert deleted["success"] is True
    assert deleted["deleted"] is True
    assert deleted["shelf"]["plugins"] == []

    # Damaged shelf leaves listing, switching and restoring working
    shelf_dir = host_platform.get_rpgm_plugins_dir()
    os.makedirs(shelf_dir, exist_ok=True)
    shelf_file = os.path.join(shelf_dir, "shelf.json")
    with open(shelf_file, "w", encoding="utf-8") as handle:
        handle.write("{damaged")
    dmg_state = api.get_rpgm_plugins(game_id)
    assert dmg_state["success"] is True
    assert dmg_state["readable"] is True
    assert dmg_state["shelf"]["available"] is False
    toggled = api.set_rpgm_plugin_enabled(game_id, 0, False, dmg_state["revision"])
    assert toggled["success"] is True
    assert toggled["shelf"]["available"] is False
    restored = api.restore_rpgm_plugins(game_id, toggled["revision"], True)
    assert restored["success"] is True
    assert restored["shelf"]["available"] is False
    assert (root / "js" / "plugins.js").exists()
    assert (alt_root / "js" / "plugins.js").exists()


# ── Files that tools write are not the user's (core/added_files.py) ──

# Every method that runs a tool action in a game folder, and what the list of
# installed files needs around it: "scan" the folder, look at a few "known"
# files, or "nothing" because the action writes no game file. Other code that
# writes to a game folder needs no entry: the install writes the list itself,
# and saves, mods and `.wlib-*` files never count as added.
TOOL_WRITERS = {
    "install_bepinex": "scan",
    "uninstall_bepinex": "scan",
    "restore_bepinex": "scan",
    "scan_unity_decensor": "nothing",
    "install_unity_decensor": "scan",
    "next_unity_decensor_option": "scan",
    "remove_unity_decensor": "scan",
    "set_renpy_console": "scan",
    "extract_renpy_archives": "scan",
    "decrypt_rpgm_assets": "scan",
    "set_rpgm_use_decrypted": "scan",
    "extract_rgss_archives": "scan",
    "set_rgss_use_extracted": "scan",
    "set_rpgm_plugin_enabled": "known",
    "restore_rpgm_plugins": "known",
    "add_rpgm_plugin": "scan",
    "add_rpgm_plugins_again": "scan",
    "remove_rpgm_plugin": "scan",
    "dismiss_rpgm_plugins": "nothing",
    "set_urm_installed": "known",
    "_run_web_media_job": "scan",
}


def test_every_tool_action_handles_the_list_of_installed_files():
    import ast

    import core.api_mixins

    runners = ("_run_game_tool", "_run_plugin_write", "tool_writes")
    # The shared helpers pass the choice of their callers on.
    helpers = ("_run_game_tool", "_run_plugin_write")
    found: dict[str, str] = {}
    for path in Path(core.api_mixins.__path__[0]).glob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef) or function.name in helpers:
                continue
            for call in ast.walk(function):
                if not isinstance(call, ast.Call):
                    continue
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                if name not in runners:
                    continue
                chosen = next(
                    (k.value for k in call.keywords if k.arg in ("writes", "only")),
                    None,
                )
                if chosen is None:
                    kind = "scan"
                elif isinstance(chosen, ast.Lambda):
                    assert ast.unparse(chosen.body) == "()"
                    kind = "nothing"
                else:
                    kind = "known"
                found[function.name] = kind
    assert found == TOOL_WRITERS


def _listed(tmp_path, folder: Path):
    from core import added_files
    from core.database import update_setting

    update_setting("library_folders", json.dumps([str(tmp_path)]))
    scan = added_files.scan_files(str(folder))
    assert added_files.save_installed_list(str(folder), scan)


def _added(tmp_path, folder: Path) -> tuple[list[str], list[str]]:
    from core import added_files

    found = added_files.find_added_files(str(folder), str(folder), [str(tmp_path)])
    assert found is not None
    return [f.path for f in found.keep], [f.path for f in found.changed]


@pytest.mark.parametrize("cancel", [False, True])
def test_extracted_files_are_not_added_by_hand(tmp_path, monkeypatch, cancel):
    folder, game_id = renpy_game(tmp_path)
    build_rpa(
        folder / "game" / "images.rpa",
        {"a.png": b"a", "b.png": b"b", "c.png": b"c"},
    )
    _listed(tmp_path, folder)
    (folder / "game" / "walkthrough.rpy").write_text("mine")
    api = Api()
    if cancel:
        asked = 0

        def cancelled():
            nonlocal asked
            asked += 1
            return asked > 2

        monkeypatch.setattr(api, "_tool_cancelled", lambda _gid: cancelled)
    result = api.extract_renpy_archives(game_id, {"mode": "in_place"})
    assert result["success"] is True and result["cancelled"] is cancel, result
    written = [p.name for p in (folder / "game").glob("[abc].png")]
    assert (0 < len(written) < 3) if cancel else len(written) == 3
    assert _added(tmp_path, folder) == (["game/walkthrough.rpy"], [])


def test_urm_and_a_plugin_switch_do_not_scan_the_folder(tmp_path, monkeypatch):
    from core import added_files
    from core.database import update_setting

    renpy, renpy_id = renpy_game(tmp_path)
    source = tmp_path / "urm.rpa"
    source.write_bytes(b"urm")
    update_setting("urm_rpa_path", str(source))
    mv, mv_id = plugin_game(tmp_path, "mv")
    for folder in (renpy, mv):
        _listed(tmp_path, folder)
    api = Api()
    revision = api.get_rpgm_plugins(mv_id)["revision"]
    with monkeypatch.context() as patched:
        patched.setattr(
            added_files, "scan_files", lambda *_a, **_k: pytest.fail("scanned")
        )
        assert api.set_urm_installed(renpy_id, True)["success"] is True
        switched = api.set_rpgm_plugin_enabled(mv_id, 0, False, revision)
        assert switched["success"] is True, switched
    assert _added(tmp_path, renpy) == ([], [])
    assert _added(tmp_path, mv) == ([], [])
