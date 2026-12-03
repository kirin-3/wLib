# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from core import unity_decensor as dec
from core.game_tools import GameToolError
from core.unity_decensor_scan import ScanResult

FIXTURES = Path(__file__).parent / "fixtures" / "unity_decensor"
SW_FILES = ("SW_Decensor_BE5.dll", "SW_Decensor_BE6.dll", "SW_Decensor_il2cpp.dll")
UUD5_FILES = (
    "CombinedMeshDemosaic.dll",
    "CubismModelDemosaic.dll",
    "DumbRendererDemosaic.dll",
    "DumbTypeDemosaic.dll",
    "MaterialReplaceDemosaic.dll",
    "ShaderReplaceDemosaic.dll",
)


def release_json(pack: str) -> dict[str, object]:
    return json.loads((FIXTURES / f"release_{pack}.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _fresh_release_cache() -> None:
    dec.clear_release_cache()


def make_zip(path: Path, names: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in names.items():
            archive.writestr(name, data)
    return path


def sw_zip(tmp_path: Path) -> Path:
    return make_zip(
        tmp_path / "SW_Decensor_v0.7.4.2.zip",
        {name: f"sw:{name}".encode() for name in SW_FILES},
    )


def uud_zip(tmp_path: Path) -> Path:
    names = {name: f"uud:{name}".encode() for name in UUD5_FILES}
    names["LICENSE"] = b"GPL"
    names["README.md"] = b"readme"
    return make_zip(tmp_path / "UniversalUnityDemosaics_BepInEx5_v1.7.zip", names)


def game(tmp_path: Path) -> str:
    folder = tmp_path / "Game"
    (folder / "BepInEx" / "plugins").mkdir(parents=True)
    (folder / "BepInEx" / "config").mkdir()
    return str(folder)


def loadable(folder: str) -> set[str]:
    base = dec.plugin_dir(folder)
    return {p.name for p in base.iterdir() if p.name.endswith(".dll")}


def scan(**fields: object) -> ScanResult:
    result = ScanResult()
    for key, value in fields.items():
        setattr(result, key, value)
    return result


# ── 3.1 catalog, releases and targets ──


def test_parse_recorded_releases() -> None:
    sw = dec.parse_release(release_json("sw"))
    uud = dec.parse_release(release_json("uud"))
    assert sw.version == "0.7.4.2"
    assert sw.url.startswith("https://github.com/trimmerpop/SW_Decensor/")
    assert uud.version == "1.7"
    for target in (
        dec.TARGET_BE5_MONO,
        dec.TARGET_BE6_MONO,
        dec.TARGET_BE6_IL2CPP,
        dec.TARGET_BE6_IL2CPP_PRE1,
    ):
        asset = dec.find_asset(sw, dec.CATALOG[("sw", target)])
        assert asset is not None and asset.name == "SW_Decensor_v0.7.4.2.zip"
        assert len(asset.sha256) == 64
    expected = {
        dec.TARGET_BE5_MONO: "UniversalUnityDemosaics_BepInEx5_v1.7.zip",
        dec.TARGET_BE6_IL2CPP: "UniversalUnityDemosaics_BepInEx6_IL2CPP_net6_v1.7.zip",
        dec.TARGET_BE6_IL2CPP_PRE1: "UniversalUnityDemosaics_BepInEx6_IL2CPP_pre1_v1.7.zip",
    }
    for target, name in expected.items():
        asset = dec.find_asset(uud, dec.CATALOG[("uud", target)])
        assert asset is not None and asset.name == name
    assert ("uud", dec.TARGET_BE6_MONO) not in dec.CATALOG


def test_release_cache_and_failures() -> None:
    calls: list[str] = []
    clock = [100.0]

    def fetch(url: str) -> object:
        calls.append(url)
        return release_json("sw")

    release, error = dec.get_release("sw", fetch, lambda: clock[0])
    assert release is not None and not error
    assert calls == [
        "https://api.github.com/repos/trimmerpop/SW_Decensor/releases/latest"
    ]
    clock[0] += 599
    _ = dec.get_release("sw", fetch, lambda: clock[0])
    assert len(calls) == 1
    clock[0] += 2
    _ = dec.get_release("sw", fetch, lambda: clock[0])
    assert len(calls) == 2

    def offline(_url: str) -> object:
        raise OSError("Network is unreachable")

    release, error = dec.get_release("uud", offline, lambda: clock[0])
    assert release is None and "could not be loaded" in error


def test_pack_rows_availability() -> None:
    releases = {
        "sw": (dec.parse_release(release_json("sw")), ""),
        "uud": (dec.parse_release(release_json("uud")), ""),
    }
    be6_mono = dec.select_target(
        "mono", {"major": 6, "backend": "mono", "complete": True, "version": "6.0.0"}
    )
    rows = {r["id"]: r for r in dec.pack_rows(be6_mono, releases)}
    assert rows["sw"]["available"] is True
    assert rows["uud"]["available"] is False
    assert rows["uud"]["reason"] == "Needs BepInEx 5 for Mono games"

    be5 = dec.select_target("mono", None)
    rows = {r["id"]: r for r in dec.pack_rows(be5, releases)}
    assert rows["uud"]["available"] is True and rows["uud"]["options"] == 6
    assert rows["sw"]["version"] == "0.7.4.2"

    # A missing asset and an unreachable API affect only that pack.
    broken = release_json("uud")
    broken["assets"] = []
    releases = {
        "sw": (None, "The release could not be loaded: offline"),
        "uud": (dec.parse_release(broken), ""),
    }
    rows = {r["id"]: r for r in dec.pack_rows(be5, releases)}
    assert rows["sw"]["available"] is False
    assert rows["sw"]["reason_code"] == "release_unavailable"
    assert rows["uud"]["reason_code"] == "asset_missing"


@pytest.mark.parametrize(
    ("backend", "installed", "target", "needs"),
    [
        ("mono", None, dec.TARGET_BE5_MONO, True),
        ("il2cpp", None, dec.TARGET_BE6_IL2CPP, True),
        (
            "mono",
            {"major": 5, "backend": "mono", "complete": True, "version": "5.4.23"},
            dec.TARGET_BE5_MONO,
            False,
        ),
        (
            "mono",
            {"major": 6, "backend": "mono", "complete": True, "version": "6.0.0"},
            dec.TARGET_BE6_MONO,
            False,
        ),
        (
            "il2cpp",
            {
                "major": 6,
                "backend": "il2cpp",
                "complete": True,
                "version": "6.0.0-be.754",
            },
            dec.TARGET_BE6_IL2CPP,
            False,
        ),
        (
            "il2cpp",
            {
                "major": 6,
                "backend": "il2cpp",
                "complete": True,
                "version": "6.0.0-pre.1",
            },
            dec.TARGET_BE6_IL2CPP_PRE1,
            False,
        ),
        (
            "mono",
            {"major": 6, "backend": "mono", "complete": False, "version": "6.0.0"},
            dec.TARGET_BE5_MONO,
            True,
        ),
    ],
)
def test_select_target(
    backend: str, installed: dict[str, object] | None, target: str, needs: bool
) -> None:
    selected = dec.select_target(backend, installed)
    assert selected == dec.Target(target, needs)


def test_unknown_backend_has_no_target() -> None:
    assert dec.select_target("", None) is None
    rows = dec.pack_rows(None, {})
    assert all(r["available"] is False for r in rows)


# ── 3.2 recommendation ──


def test_rule_il2cpp() -> None:
    result = dec.recommend(
        scan(asset_names=["FX/Censor"], uud_keyword=True), "il2cpp", None
    )
    assert result["pack"] == "sw"
    assert result["reasons"] == [
        {"code": "il2cpp", "detail": ""},
        {"code": "name", "detail": "FX/Censor"},
    ]


def test_rule_bepinex6_mono() -> None:
    installed = {"major": 6, "backend": "mono", "complete": True, "version": "6.0.0"}
    result = dec.recommend(
        scan(asset_names=["MosaicField"], uud_keyword=True), "mono", installed
    )
    assert result["pack"] == "sw"
    assert result["reasons"][0] == {"code": "bepinex6_mono", "detail": ""}


def test_rule_live2d() -> None:
    result = dec.recommend(scan(live2d=True), "mono", None)
    assert result["pack"] == "uud"
    assert result["uud_start"] == dec.UUD_CUBISM_OPTION


def test_rule_sw_only_names() -> None:
    result = dec.recommend(
        scan(asset_names=["Moza_Body", "モザイク用"], uud_keyword=False), "mono", None
    )
    assert result["pack"] == "sw"
    assert result["reasons"][0] == {"code": "romaji", "detail": ""}


def test_rule_mono_with_names() -> None:
    result = dec.recommend(
        scan(asset_names=["MosaicField"], uud_keyword=True), "mono", None
    )
    assert result["pack"] == "uud"
    assert result["reasons"][0] == {"code": "uud_log", "detail": ""}
    assert result["uud_start"] == 0
    installed5 = {"major": 5, "backend": "mono", "complete": True, "version": "5.4"}
    assert (
        dec.recommend(
            scan(asset_names=["MosaicField"], uud_keyword=True), "mono", installed5
        )["pack"]
        == "uud"
    )


def test_romaji_mozaiku_is_matched_by_uud() -> None:
    # "Mozaiku" holds UUD's "mozaik", so rule 4 does not apply (see design.md).
    result = dec.recommend(
        scan(asset_names=["AM_En01_Success_Mozaiku"], uud_keyword=True), "mono", None
    )
    assert result["pack"] == "uud"


def test_rule_default() -> None:
    result = dec.recommend(scan(), "mono", None)
    assert result["pack"] == "sw"
    assert result["reasons"] == [{"code": "wider_search", "detail": ""}]


def test_uud_start_code_names_only() -> None:
    result = dec.recommend(
        scan(code_names=["MosaicEffect"], uud_keyword=True), "mono", None
    )
    assert result["pack"] == "uud"
    assert result["uud_start"] == dec.UUD_DUMB_TYPE_OPTION
    assert result["reasons"][1] == {"code": "code_name", "detail": "MosaicEffect"}


def test_reasons_show_at_most_three_names() -> None:
    names = ["Mosaic1", "Mosaic2", "Mosaic3", "Mosaic4"]
    result = dec.recommend(scan(asset_names=names, uud_keyword=True), "mono", None)
    assert [r["detail"] for r in result["reasons"][1:]] == names[:3]


def test_low_chance() -> None:
    assert dec.low_chance(scan()) is True
    assert dec.low_chance(scan(unreadable_bundles=120)) is False
    assert dec.low_chance(scan(live2d=True)) is False
    assert dec.low_chance(scan(code_names=["Mosaic"])) is False


# ── 3.3 install ──


def test_install_sw_be5(tmp_path: Path) -> None:
    folder = game(tmp_path)
    result = dec.install_pack(
        folder, "sw", dec.TARGET_BE5_MONO, str(sw_zip(tmp_path)), "0.7.4.2"
    )
    assert result["option"] == 0
    base = dec.plugin_dir(folder)
    assert sorted(p.name for p in base.iterdir()) == [
        "SW_Decensor_BE5.dll",
        "wlib-decensor.json",
    ]
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert manifest.pack == "sw" and manifest.version == "0.7.4.2"
    assert manifest.tried == [("sw", 0)]
    assert manifest.files[0]["sha256"]


def test_install_ignores_unexpected_entries_and_paths(tmp_path: Path) -> None:
    folder = game(tmp_path)
    names = {f"nested/deep/{n}": n.encode() for n in UUD5_FILES}
    names["../../evil.dll"] = b"x"
    names["BepInEx/core/BepInEx.dll"] = b"x"
    names["LICENSE"] = b"GPL"
    archive = make_zip(tmp_path / "uud.zip", names)
    dec.install_pack(folder, "uud", dec.TARGET_BE5_MONO, str(archive), "1.7")
    base = dec.plugin_dir(folder)
    assert not (tmp_path / "evil.dll").exists()
    assert not (Path(folder) / "BepInEx" / "core").exists()
    assert {p.name for p in base.iterdir()} == {
        "DumbRendererDemosaic.dll",
        "wlib-decensor.json",
        *(n + dec.OFF_SUFFIX for n in UUD5_FILES if n != "DumbRendererDemosaic.dll"),
    }


def test_install_without_expected_dll_fails(tmp_path: Path) -> None:
    folder = game(tmp_path)
    archive = make_zip(tmp_path / "bad.zip", {"README.md": b"x"})
    with pytest.raises(GameToolError, match="does not contain"):
        dec.install_pack(folder, "sw", dec.TARGET_BE5_MONO, str(archive), "1")
    assert not dec.plugin_dir(folder).exists()


def test_install_starts_at_given_option(tmp_path: Path) -> None:
    folder = game(tmp_path)
    dec.install_pack(
        folder,
        "uud",
        dec.TARGET_BE5_MONO,
        str(uud_zip(tmp_path)),
        "1.7",
        start=dec.UUD_DUMB_TYPE_OPTION,
    )
    assert loadable(folder) == {"DumbTypeDemosaic.dll"}


def test_install_replaces_earlier_pack(tmp_path: Path) -> None:
    folder = game(tmp_path)
    other = dec.plugin_dir(folder).parent / "OtherPlugin.dll"
    other.write_bytes(b"mine")
    dec.install_pack(folder, "sw", dec.TARGET_BE5_MONO, str(sw_zip(tmp_path)), "1")
    dec.install_pack(folder, "uud", dec.TARGET_BE5_MONO, str(uud_zip(tmp_path)), "1.7")
    names = {p.name for p in dec.plugin_dir(folder).iterdir()}
    assert not any(n.startswith("SW_Decensor") for n in names)
    assert "DumbRendererDemosaic.dll" in names
    assert other.read_bytes() == b"mine"
    manifest = dec.read_manifest(folder)
    assert manifest is not None and manifest.pack == "uud"


def test_digest_mismatch_writes_nothing(tmp_path: Path) -> None:
    from core import unity_tools

    folder = game(tmp_path)
    source = sw_zip(tmp_path)

    class Response:
        headers = {"Content-Length": str(source.stat().st_size)}

        def __init__(self) -> None:
            self._data = source.read_bytes()

        def read(self, size: int) -> bytes:
            chunk, self._data = self._data[:size], self._data[size:]
            return chunk

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    with pytest.raises(GameToolError, match="SHA-256 mismatch"):
        unity_tools.download_cached(
            "https://example.test/SW_Decensor_v1.zip",
            "SW_Decensor_v1.zip",
            str(tmp_path / "cache"),
            "0" * 64,
            opener=lambda *_a, **_k: Response(),
        )
    assert not (tmp_path / "cache" / "SW_Decensor_v1.zip").exists()
    assert not dec.plugin_dir(folder).exists()


def test_install_refuses_symbolic_link(tmp_path: Path) -> None:
    folder = game(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        os.symlink(elsewhere, dec.plugin_dir(folder), target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available")
    with pytest.raises(GameToolError, match="symbolic link"):
        dec.install_pack(folder, "sw", dec.TARGET_BE5_MONO, str(sw_zip(tmp_path)), "1")
    assert list(elsewhere.iterdir()) == []


# ── 3.4 ladder and removal ──


def uud_installed(tmp_path: Path, start: int = 0) -> str:
    folder = game(tmp_path)
    dec.install_pack(
        folder, "uud", dec.TARGET_BE5_MONO, str(uud_zip(tmp_path)), "1.7", start=start
    )
    return folder


def test_second_uud_option_files(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    kind, pack, index = dec.plan_next(manifest, dec.OtherPack("sw", 0, 1))
    assert (kind, pack, index) == ("switch", "uud", 1)
    updated = dec.set_option(folder, index)
    assert loadable(folder) == {"CombinedMeshDemosaic.dll", "DumbRendererDemosaic.dll"}
    assert updated.option == 1 and updated.tried == [("uud", 0), ("uud", 1)]
    assert dec.option_labels(updated) == ["CombinedMesh", "DumbRenderer"]


def test_ladder_wraps_from_start_option(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path, start=dec.UUD_DUMB_TYPE_OPTION)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert dec.plan_next(manifest, None) == ("switch", "uud", 0)
    dec.set_option(folder, 0)
    assert loadable(folder) == {"DumbRendererDemosaic.dll"}


def test_ladder_moves_to_other_pack_with_tried(tmp_path: Path) -> None:
    folder = game(tmp_path)
    dec.install_pack(folder, "sw", dec.TARGET_BE5_MONO, str(sw_zip(tmp_path)), "1")
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    kind, pack, index = dec.plan_next(manifest, dec.OtherPack("uud", 0, 6))
    assert (kind, pack, index) == ("move", "uud", 0)
    dec.install_pack(
        folder,
        "uud",
        dec.TARGET_BE5_MONO,
        str(uud_zip(tmp_path)),
        "1.7",
        start=index,
        tried=manifest.tried,
    )
    moved = dec.read_manifest(folder)
    assert moved is not None
    assert moved.tried == [("sw", 0), ("uud", 0)]
    assert not any(n.startswith("SW_") for n in loadable(folder))


def test_ladder_exhausted(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    for index in range(1, 6):
        dec.set_option(folder, index)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    manifest.tried.append(("sw", 0))
    with pytest.raises(dec.DecensorExhausted):
        dec.plan_next(manifest, dec.OtherPack("sw", 0, 1))
    # The other pack's untried option comes next.
    manifest.tried.remove(("sw", 0))
    assert dec.plan_next(manifest, dec.OtherPack("sw", 0, 1)) == ("move", "sw", 0)
    # Without another pack, the last option of this pack is the end.
    with pytest.raises(dec.DecensorExhausted):
        dec.plan_next(manifest, None)


def test_remove_only_installed_files(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    plugins = dec.plugin_dir(folder).parent
    (plugins / "OtherPlugin.dll").write_bytes(b"mine")
    config = Path(folder) / "BepInEx" / "config" / "manlymarco.DumbRendererDemosaic.cfg"
    config.write_text("[General]\n")
    core = Path(folder) / "BepInEx" / "core"
    core.mkdir()
    (core / "BepInEx.dll").write_bytes(b"x")
    result = dec.remove(folder)
    assert result == {"removed": True, "folder_removed": True}
    assert not dec.plugin_dir(folder).exists()
    assert (plugins / "OtherPlugin.dll").read_bytes() == b"mine"
    assert config.exists() and (core / "BepInEx.dll").exists()


def test_remove_keeps_user_files_in_folder(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    base = dec.plugin_dir(folder)
    (base / "notes.txt").write_text("mine")
    (base / "ShaderReplaceDemosaic.dll.wlib-off").write_bytes(b"changed by user")
    result = dec.remove(folder)
    assert result["folder_removed"] is False
    assert sorted(p.name for p in base.iterdir()) == [
        "ShaderReplaceDemosaic.dll.wlib-off",
        "notes.txt",
    ]


def test_switch_with_missing_file_fails(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    (dec.plugin_dir(folder) / ("CombinedMeshDemosaic.dll" + dec.OFF_SUFFIX)).unlink()
    with pytest.raises(GameToolError, match="missing"):
        dec.set_option(folder, 1)


def test_invalid_manifest_is_ignored(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    path = dec.plugin_dir(folder) / dec.MANIFEST
    data = json.loads(path.read_text(encoding="utf-8"))
    data["files"][0]["name"] = "../../evil.dll"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert dec.read_manifest(folder) is None


# ── 3.5 log summary ──

BE5_LOG = """[Message:   BepInEx] BepInEx 5.4.23.2 - Game (2024-01-01)
[Info   :   BepInEx] Running under Unity v2021.3.5
[Info   :   BepInEx] 1 plugins to load
[Info   :   BepInEx] Loading [Dumb Renderer Demosaic 1.7]
[Info   :Dumb Renderer Demosaic] Removing mozaic material Mosaic (Instance) from renderer Body/Mosaic
[Info   :Dumb Renderer Demosaic] Removing mozaic material Mosaic (Instance) from renderer Body/Mosaic2
[Info   :Dumb Renderer Demosaic] Disabling mozaic renderer Root/MosaicQuad
[Message:   BepInEx] Chainloader startup complete
"""

BE6_LOG = """[Message:   BepInEx] BepInEx 6.0.0-be.754 - Game
[Info   :   BepInEx] Loading [SW_Decensor_il2cpp 0.7.4.2]
[Error  :SW_Decensor_il2cpp] NullReferenceException: Object reference not set
[Error  :SW_Decensor_il2cpp] at Decensor.Update ()
[Fatal  :SW_Decensor_il2cpp] third
[Error  :SW_Decensor_il2cpp] fourth
[Error  :OtherPlugin] not ours
"""


def write_log(folder: str, text: str, newer: bool = True) -> None:
    log = Path(folder) / "BepInEx" / "LogOutput.log"
    log.write_text(text, encoding="utf-8")
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    stamp = manifest.changed_at + (10 if newer else -10)
    os.utime(log, (stamp, stamp))


def test_log_uud_loaded_and_changed(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    write_log(folder, BE5_LOG)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert dec.log_summary(folder, manifest) == {
        "state": "loaded",
        "changed": 3,
        "errors": [],
    }


def test_log_not_played(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert dec.log_summary(folder, manifest)["state"] == "not_played"
    write_log(folder, BE5_LOG, newer=False)
    assert dec.log_summary(folder, manifest)["state"] == "not_played"


def test_log_not_loaded(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    dec.set_option(folder, 1)  # CombinedMesh + DumbRenderer
    write_log(folder, BE5_LOG)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    summary = dec.log_summary(folder, manifest)
    assert summary["state"] == "not_loaded"


def test_log_be6_errors_for_sw(tmp_path: Path) -> None:
    folder = game(tmp_path)
    dec.install_pack(
        folder, "sw", dec.TARGET_BE6_IL2CPP, str(sw_zip(tmp_path)), "0.7.4.2"
    )
    assert loadable(folder) == {"SW_Decensor_il2cpp.dll"}
    write_log(folder, BE6_LOG)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    summary = dec.log_summary(folder, manifest)
    assert summary["state"] == "loaded"
    assert summary["changed"] is None
    assert summary["errors"] == [
        "NullReferenceException: Object reference not set",
        "at Decensor.Update ()",
        "third",
    ]


def test_log_chainloader_error_names_plugin(tmp_path: Path) -> None:
    folder = game(tmp_path)
    dec.install_pack(folder, "sw", dec.TARGET_BE5_MONO, str(sw_zip(tmp_path)), "1")
    write_log(
        folder,
        "[Error  :   BepInEx] Could not load [SW_Decensor 0.7.4.2] because it has "
        "missing dependencies\n",
    )
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    summary = dec.log_summary(folder, manifest)
    assert summary["state"] == "not_loaded"
    assert summary["errors"] and "Could not load" in summary["errors"][0]


def test_log_reads_only_the_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dec, "LOG_TAIL", 200)
    folder = uud_installed(tmp_path)
    write_log(folder, BE5_LOG + "x" * 1000 + "\n")
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert dec.log_summary(folder, manifest)["state"] == "not_loaded"


def test_changed_at_is_recent(tmp_path: Path) -> None:
    folder = uud_installed(tmp_path)
    manifest = dec.read_manifest(folder)
    assert manifest is not None
    assert abs(manifest.changed_at - time.time()) < 60
