# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import os
import threading
import zipfile
from pathlib import Path

import pytest

from core import unity_decensor, unity_tools
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.database import add_game, init_db, update_setting
from unity_bundle_fixtures import serialized_file, unity_string

FIXTURES = Path(__file__).parent / "fixtures" / "unity_decensor"
UUD5_FILES = (
    "CombinedMeshDemosaic.dll",
    "CubismModelDemosaic.dll",
    "DumbRendererDemosaic.dll",
    "DumbTypeDemosaic.dll",
    "MaterialReplaceDemosaic.dll",
    "ShaderReplaceDemosaic.dll",
)
SW_FILES = ("SW_Decensor_BE5.dll", "SW_Decensor_BE6.dll", "SW_Decensor_il2cpp.dll")


@pytest.fixture(autouse=True)
def _setup(monkeypatch: pytest.MonkeyPatch) -> None:
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    unity_decensor.clear_release_cache()
    monkeypatch.setattr(unity_tools, "_pe_arch", lambda _path: "x64")


def _release(pack: str) -> object:
    return json.loads((FIXTURES / f"release_{pack}.json").read_text(encoding="utf-8"))


def _fetch(url: str) -> object:
    if "SW_Decensor" in url:
        return _release("sw")
    if "UniversalUnityDemosaics" in url:
        return _release("uud")
    raise OSError(f"unexpected URL {url}")


def _zips(tmp_path: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    folder = tmp_path / "zips"
    folder.mkdir(exist_ok=True)
    sw = folder / "SW_Decensor_v0.7.4.2.zip"
    with zipfile.ZipFile(sw, "w") as archive:
        for name in SW_FILES:
            archive.writestr(name, f"sw:{name}")
    out[sw.name] = sw
    uud = folder / "UniversalUnityDemosaics_BepInEx5_v1.7.zip"
    with zipfile.ZipFile(uud, "w") as archive:
        for name in UUD5_FILES:
            archive.writestr(name, f"uud:{name}")
        archive.writestr("LICENSE", "GPL")
    out[uud.name] = uud
    bep = folder / "BepInEx_win_x64_5.4.23.2.zip"
    with zipfile.ZipFile(bep, "w") as archive:
        archive.writestr("BepInEx/core/BepInEx.dll", "x")
        archive.writestr("winhttp.dll", "x")
        archive.writestr("doorstop_config.ini", "x")
    out[bep.name] = bep
    return out


BEPINEX_BUILDS = [
    {
        "id": "5.4.23.2",
        "major": 5,
        "backend": "mono",
        "channel": "stable",
        "url": "https://example.test/BepInEx_win_x64_5.4.23.2.zip",
        "file_name": "BepInEx_win_x64_5.4.23.2.zip",
        "sha256": "",
        "date": "",
    }
]


@pytest.fixture
def network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fake GitHub: recorded release JSON and local zips; logs downloads."""
    zips = _zips(tmp_path)
    downloads: list[str] = []

    def download(url: str, file_name: str, *_args: object, **_kwargs: object) -> Path:
        downloads.append(file_name)
        return zips[file_name]

    monkeypatch.setattr(unity_tools, "fetch_json", _fetch)
    monkeypatch.setattr(unity_tools, "download_cached", download)
    monkeypatch.setattr(unity_tools, "list_versions", lambda *_a: (BEPINEX_BUILDS, []))
    return downloads


def mono_game(tmp_path: Path, names: list[str] | None = None) -> tuple[Path, int]:
    folder = tmp_path / "MonoGame"
    data = folder / "Game_Data"
    (data / "Managed").mkdir(parents=True)
    (data / "Managed" / "Assembly-CSharp.dll").write_bytes(b"MZ\x00Player\x00")
    payload = b"".join(unity_string(n) for n in (names or []))
    (data / "level0").write_bytes(serialized_file(payload))
    (folder / "UnityPlayer.dll").write_bytes(b"MZ")
    exe = folder / "Game.exe"
    exe.write_bytes(b"MZ")
    game_id = add_game("Mono", str(exe))
    assert game_id is not None
    return folder, game_id


def il2cpp_game(tmp_path: Path) -> tuple[Path, int]:
    folder = tmp_path / "Il2CppGame"
    data = folder / "Game_Data"
    metadata = data / "il2cpp_data" / "Metadata"
    metadata.mkdir(parents=True)
    (metadata / "global-metadata.dat").write_bytes(b"\xaf\x1b\x00enableMosaic\x00")
    (data / "level0").write_bytes(serialized_file(unity_string("FX/Censor")))
    (folder / "UnityPlayer.dll").write_bytes(b"MZ")
    (folder / "GameAssembly.dll").write_bytes(b"MZ")
    exe = folder / "Game.exe"
    exe.write_bytes(b"MZ")
    game_id = add_game("Il2Cpp", str(exe))
    assert game_id is not None
    return folder, game_id


def install_bepinex5(folder: Path) -> None:
    core = folder / "BepInEx" / "core"
    core.mkdir(parents=True)
    (core / "BepInEx.dll").write_bytes(b"x")
    (folder / "winhttp.dll").write_bytes(b"x")
    (folder / "BepInEx" / "plugins").mkdir()


def loadable(folder: Path) -> set[str]:
    base = unity_decensor.plugin_dir(str(folder))
    return {p.name for p in base.iterdir() if p.name.endswith(".dll")}


# ── Guards ──

METHODS = (
    ("scan_unity_decensor", ()),
    ("install_unity_decensor", ({"pack": "sw"},)),
    ("next_unity_decensor_option", ()),
    ("remove_unity_decensor", ()),
)


@pytest.mark.parametrize(("method", "args"), METHODS)
def test_refuses_unknown_game(method: str, args: tuple[object, ...]) -> None:
    api = Api()
    result = getattr(api, method)(999, *args)
    assert result == {"success": False, "error": "Game not found"}
    assert api.get_unity_decensor_state(999)["success"] is False
    assert api.get_unity_decensor_state("x")["success"] is False


@pytest.mark.parametrize(("method", "args"), METHODS)
def test_refuses_running_game(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    args: tuple[object, ...],
) -> None:
    folder, game_id = mono_game(tmp_path, ["MosaicField"])
    install_bepinex5(folder)
    api = Api()
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    before = sorted(p.name for p in folder.rglob("*"))
    result = getattr(api, method)(game_id, *args)
    assert result["success"] is False
    assert "Close the game" in str(result["error"])
    assert sorted(p.name for p in folder.rglob("*")) == before


@pytest.mark.parametrize(("method", "args"), METHODS)
def test_refuses_second_run(
    tmp_path: Path, method: str, args: tuple[object, ...]
) -> None:
    _folder, game_id = mono_game(tmp_path)
    api = Api()
    with api._tool_run(game_id, "other"):
        result = getattr(api, method)(game_id, *args)
    assert result["success"] is False
    assert "already running" in str(result["error"])


@pytest.mark.parametrize(("method", "args"), METHODS)
def test_refuses_linux_native_unity(
    tmp_path: Path, method: str, args: tuple[object, ...]
) -> None:
    folder = tmp_path / "LinuxGame"
    (folder / "Game_Data").mkdir(parents=True)
    (folder / "UnityPlayer.so").write_bytes(b"\x7fELF")
    game_id = add_game("Linux", str(folder / "Game.x86_64"))
    api = Api()
    result = getattr(api, method)(game_id, *args)
    assert result["success"] is False
    assert "Linux-native" in str(result["error"])
    state = api.get_unity_decensor_state(game_id)
    assert state == {"success": True, "supported": False}


def test_rejects_bad_install_options(tmp_path: Path) -> None:
    _folder, game_id = mono_game(tmp_path)
    api = Api()
    assert api.install_unity_decensor(game_id, None)["success"] is False
    assert api.install_unity_decensor(game_id, {"pack": "evil"})["success"] is False
    assert api.install_unity_decensor(game_id, {"pack": 1})["success"] is False


# ── Flow ──


def test_state_scan_install_next_remove_mono(
    tmp_path: Path, network: list[str]
) -> None:
    folder, game_id = mono_game(tmp_path, ["MosaicField"])
    api = Api()
    state = api.get_unity_decensor_state(game_id)
    assert state["success"] is True and state["supported"] is True
    assert state["scan"] is None and state["recommendation"] is None
    assert state["target"] == "be5-mono" and state["needs_bepinex"] is True
    assert [p["available"] for p in state["packs"]] == [True, True]
    assert not any(p["most_likely"] for p in state["packs"])

    scanned = api.scan_unity_decensor(game_id)
    assert scanned["success"] is True and scanned["cancelled"] is False
    assert scanned["scan"]["asset_names"] == ["MosaicField"]

    state = api.get_unity_decensor_state(game_id)
    rows = {p["id"]: p for p in state["packs"]}
    assert rows["uud"]["most_likely"] is True and rows["sw"]["most_likely"] is False
    assert rows["uud"]["version"] == "1.7"
    assert state["recommendation"]["reasons"][0] == {"code": "uud_log", "detail": ""}
    assert state["low_chance"] is False

    # No BepInEx yet: the install puts BepInEx 5 in first.
    result = api.install_unity_decensor(game_id, {"pack": "sw"})
    assert result["success"] is True, result
    assert (folder / "winhttp.dll").exists()
    assert unity_tools.detect_installed(str(folder)) is not None
    assert loadable(folder) == {"SW_Decensor_BE5.dll"}
    assert network[:2] == ["SW_Decensor_v0.7.4.2.zip", "BepInEx_win_x64_5.4.23.2.zip"]

    state = api.get_unity_decensor_state(game_id)
    installed = state["installed"]
    assert installed["pack"] == "sw" and installed["option"] == 0
    assert installed["options"] == 1 and installed["exhausted"] is False
    assert installed["log"] == {"state": "not_played", "changed": None, "errors": []}

    # "Didn't work" moves to UniversalUnityDemosaics at its first option.
    result = api.next_unity_decensor_option(game_id)
    assert result["success"] is True, result
    assert loadable(folder) == {"DumbRendererDemosaic.dll"}
    result = api.next_unity_decensor_option(game_id)
    assert loadable(folder) == {"CombinedMeshDemosaic.dll", "DumbRendererDemosaic.dll"}
    state = api.get_unity_decensor_state(game_id)
    assert state["installed"]["option"] == 1 and state["installed"]["options"] == 6
    for _ in range(4):
        assert api.next_unity_decensor_option(game_id)["success"] is True
    state = api.get_unity_decensor_state(game_id)
    assert state["installed"]["exhausted"] is True
    result = api.next_unity_decensor_option(game_id)
    assert result["success"] is False
    assert result["error_code"] == "decensor_exhausted"

    # Log after play.
    log = folder / "BepInEx" / "LogOutput.log"
    log.write_text(
        "[Info   :   BepInEx] Loading [Dumb Type Demosaic 1.7]\n"
        "[Info   :Dumb Type Demosaic] Disabling mozaic behaviour X on transform Y\n",
        encoding="utf-8",
    )
    future = unity_decensor.read_manifest(str(folder))
    assert future is not None
    os.utime(log, (future.changed_at + 5, future.changed_at + 5))
    state = api.get_unity_decensor_state(game_id)
    assert state["installed"]["log"] == {"state": "loaded", "changed": 1, "errors": []}

    result = api.remove_unity_decensor(game_id)
    assert result["success"] is True
    assert not unity_decensor.plugin_dir(str(folder)).exists()
    assert unity_tools.detect_installed(str(folder)) is not None
    assert api.get_unity_decensor_state(game_id)["installed"] is None


def test_code_names_only_start_with_dumb_type(
    tmp_path: Path, network: list[str]
) -> None:
    folder, game_id = mono_game(tmp_path)
    (folder / "Game_Data" / "Managed" / "Assembly-CSharp.dll").write_bytes(
        b"MZ\x00MosaicEffect\x00"
    )
    install_bepinex5(folder)
    api = Api()
    assert api.scan_unity_decensor(game_id)["success"] is True
    assert api.install_unity_decensor(game_id, {"pack": "uud"})["success"] is True
    assert loadable(folder) == {"DumbTypeDemosaic.dll"}
    assert api.next_unity_decensor_option(game_id)["success"] is True
    assert loadable(folder) == {"DumbRendererDemosaic.dll"}
    assert "BepInEx_win_x64_5.4.23.2.zip" not in network


def test_il2cpp_state_reasons(tmp_path: Path, network: list[str]) -> None:
    _folder, game_id = il2cpp_game(tmp_path)
    api = Api()
    assert api.scan_unity_decensor(game_id)["success"] is True
    state = api.get_unity_decensor_state(game_id)
    rows = {p["id"]: p for p in state["packs"]}
    assert rows["sw"]["most_likely"] is True
    assert rows["uud"]["available"] is True
    assert state["target"] == "be6-il2cpp"
    assert state["recommendation"]["reasons"][:2] == [
        {"code": "il2cpp", "detail": ""},
        {"code": "name", "detail": "FX/Censor"},
    ]


def test_unreachable_github_keeps_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def offline(_url: str) -> object:
        raise OSError("Network is unreachable")

    monkeypatch.setattr(unity_tools, "fetch_json", offline)
    _folder, game_id = mono_game(tmp_path, ["MosaicField"])
    api = Api()
    assert api.scan_unity_decensor(game_id)["success"] is True
    state = api.get_unity_decensor_state(game_id)
    assert state["success"] is True
    assert state["scan"]["asset_names"] == ["MosaicField"]
    assert all(p["available"] is False for p in state["packs"])
    assert all(p["reason_code"] == "release_unavailable" for p in state["packs"])
    assert not any(p["most_likely"] for p in state["packs"])
    result = api.install_unity_decensor(game_id, {"pack": "uud"})
    assert result["success"] is False and "could not be loaded" in result["error"]


def test_digest_mismatch_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.game_tools import GameToolError

    monkeypatch.setattr(unity_tools, "fetch_json", _fetch)

    def mismatch(*_args: object, **_kwargs: object) -> Path:
        raise GameToolError("Downloaded file SHA-256 mismatch")

    monkeypatch.setattr(unity_tools, "download_cached", mismatch)
    folder, game_id = mono_game(tmp_path)
    before = sorted(str(p) for p in folder.rglob("*"))
    result = Api().install_unity_decensor(game_id, {"pack": "sw"})
    assert result["success"] is False and "mismatch" in str(result["error"])
    assert sorted(str(p) for p in folder.rglob("*")) == before


def test_be6_mono_installed_hides_uud(tmp_path: Path, network: list[str]) -> None:
    folder, game_id = mono_game(tmp_path, ["MosaicField"])
    core = folder / "BepInEx" / "core"
    core.mkdir(parents=True)
    (core / "BepInEx.Core.dll").write_bytes(b"x")
    (folder / "winhttp.dll").write_bytes(b"x")
    api = Api()
    state = api.get_unity_decensor_state(game_id)
    rows = {p["id"]: p for p in state["packs"]}
    assert state["target"] == "be6-mono"
    assert rows["uud"]["available"] is False
    assert rows["uud"]["reason"] == "Needs BepInEx 5 for Mono games"
    result = api.install_unity_decensor(game_id, {"pack": "uud"})
    assert result["success"] is False
    assert api.install_unity_decensor(game_id, {"pack": "sw"})["success"] is True
    assert loadable(folder) == {"SW_Decensor_BE6.dll"}
    # Only SW_Decensor fits: its single option is the last one.
    result = api.next_unity_decensor_option(game_id)
    assert result.get("error_code") == "decensor_exhausted"


def test_cancelled_scan_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def offline(_url: str) -> object:
        raise OSError("Network is unreachable")

    # The state call reads pack releases; keep it off the real GitHub API.
    monkeypatch.setattr(unity_tools, "fetch_json", offline)
    folder, game_id = mono_game(tmp_path, ["MosaicField"])
    for index in range(1, 4):
        (folder / "Game_Data" / f"level{index}").write_bytes(
            serialized_file(unity_string(f"Mosaic{index}"))
        )
    api = Api()
    from core import unity_decensor_scan

    real = unity_decensor_scan.scan
    started = threading.Event()

    def slow_scan(data: str, progress, cancelled):
        def wait_progress(done: int, total: int, current: str) -> None:
            progress(done, total, current)
            if done == 1:
                started.set()
                for _ in range(200):
                    if cancelled():
                        break
                    threading.Event().wait(0.01)

        return real(data, wait_progress, cancelled)

    monkeypatch.setattr(unity_decensor_scan, "scan", slow_scan)
    results: list[dict[str, object]] = []
    thread = threading.Thread(
        target=lambda: results.append(api.scan_unity_decensor(game_id))
    )
    thread.start()
    assert started.wait(5)
    status = api.get_game_tool_status(game_id)
    assert status["running"] is True and status["action"] == "decensor_scan"
    assert api.cancel_game_tool(game_id)["success"] is True
    thread.join(5)
    assert results[0]["success"] is True and results[0]["cancelled"] is True
    state = api.get_unity_decensor_state(game_id)
    assert state["scan"] is None and state["recommendation"] is None


def test_scan_changes_no_game_file(tmp_path: Path) -> None:
    folder, game_id = mono_game(tmp_path, ["MosaicField"])
    before = {str(p): p.stat().st_mtime_ns for p in folder.rglob("*")}
    assert Api().scan_unity_decensor(game_id)["success"] is True
    assert {str(p): p.stat().st_mtime_ns for p in folder.rglob("*")} == before
