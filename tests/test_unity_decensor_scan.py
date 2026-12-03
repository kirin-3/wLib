# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import struct
from pathlib import Path

import pytest

from core import unity_decensor_scan as scan_mod
from unity_bundle_fixtures import (
    LZ4,
    LZ4HC,
    LZMA,
    NONE,
    serialized_file,
    unity_string,
    unityfs_bundle,
)


def _data(tmp_path: Path) -> Path:
    data = tmp_path / "Game_Data"
    data.mkdir()
    return data


def _snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in folder.rglob("*")
        if p.is_file()
    }


# 2.1 serialized-file name search


def test_length_prefixed_name_is_found(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = b"\x01\x02" + unity_string("MosaicField") + b"\xff\x00"
    (data / "sharedassets0.assets").write_bytes(serialized_file(payload))
    result = scan_mod.scan(str(data))
    assert result.asset_names == ["MosaicField"]
    assert result.uud_keyword is True
    assert result.files_read == 1


def test_old_serialized_header_is_read(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "level0").write_bytes(serialized_file(unity_string("FX/Censor"), 17))
    assert scan_mod.scan(str(data)).asset_names == ["FX/Censor"]


def test_name_without_length_prefix_is_not_found(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = b"\x00\x00\x00\x00Licensor of this\x00"
    payload += b"\x05\x00\x00\x00censorship\x00"
    (data / "resources.assets").write_bytes(serialized_file(payload))
    assert scan_mod.scan(str(data)).asset_names == []


def test_generic_effect_names_are_ignored(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = unity_string("PIXELSNAP_ON") + unity_string(
        "NANINOVEL_TRANSITION_PIXELATE"
    )
    payload += unity_string("Hidden/PostProcessing/Pixelate")
    payload += unity_string("SubpixelMorphologicalAntialiasing")
    payload += unity_string("UI/SaveLoad/DemoSave") + unity_string("m_gizmoSize")
    (data / "sharedassets1.assets").write_bytes(serialized_file(payload))
    result = scan_mod.scan(str(data))
    assert result.asset_names == []
    assert result.uud_keyword is False


def test_romaji_name_is_found(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = unity_string("AM_En01_Success_Mozaiku") + unity_string("モザイク用")
    (data / "level1").write_bytes(serialized_file(payload))
    result = scan_mod.scan(str(data))
    assert result.asset_names == ["AM_En01_Success_Mozaiku", "モザイク用"]
    # "Mozaiku" holds UniversalUnityDemosaics' "mozaik".
    assert result.uud_keyword is True


def test_sw_only_names_do_not_set_uud_keyword(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = unity_string("Moza_Body") + unity_string("モザイク用")
    (data / "level1").write_bytes(serialized_file(payload))
    result = scan_mod.scan(str(data))
    assert result.asset_names == ["Moza_Body", "モザイク用"]
    assert result.uud_keyword is False


def test_names_are_capped_and_deduplicated(tmp_path: Path) -> None:
    data = _data(tmp_path)
    payload = b"".join(unity_string(f"Mosaic_{i:03}") for i in range(80))
    payload += unity_string("Mosaic_000") * 3
    (data / "sharedassets2.assets").write_bytes(serialized_file(payload))
    names = scan_mod.scan(str(data)).asset_names
    assert len(names) == scan_mod.NAME_CAP
    assert len(set(names)) == len(names)


def test_name_split_across_chunks_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_mod, "_CHUNK", 64)
    data = _data(tmp_path)
    payload = b"\x00" * 50 + unity_string("CensorEffectMat_A") + b"\x00" * 100
    (data / "level2").write_bytes(serialized_file(payload))
    assert scan_mod.scan(str(data)).asset_names == ["CensorEffectMat_A"]


def test_files_that_are_not_unity_files_are_skipped(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "notes.txt").write_bytes(unity_string("MosaicField"))
    (data / "random.bin").write_bytes(b"\x00" * 64 + unity_string("MosaicField"))
    result = scan_mod.scan(str(data))
    assert result.asset_names == []
    assert result.files_read == 0
    assert result.unreadable_bundles == 0


# 2.2 UnityFS reader


@pytest.mark.parametrize("kind", [NONE, LZMA, LZ4, LZ4HC])
@pytest.mark.parametrize("info_kind", [NONE, LZMA, LZ4])
def test_bundle_compression_types(tmp_path: Path, kind: int, info_kind: int) -> None:
    data = _data(tmp_path)
    asset = serialized_file(b"\x07" * 300 + unity_string("FX/Censor") + b"\x00" * 40)
    bundle = unityfs_bundle(
        [("CAB-1234", asset)], kind=kind, info_kind=info_kind, block_size=128
    )
    (data / "data.unity3d").write_bytes(bundle)
    result = scan_mod.scan(str(data))
    assert result.asset_names == ["FX/Censor"]
    assert result.unreadable_bundles == 0
    assert result.files_read == 1


@pytest.mark.parametrize("version", [6, 7])
def test_bundle_with_blocks_info_at_end(tmp_path: Path, version: int) -> None:
    data = _data(tmp_path)
    asset = serialized_file(unity_string("MosaicsPE"))
    bundle = unityfs_bundle(
        [("CAB-a", asset)], kind=LZ4, version=version, info_at_end=True
    )
    (data / "data.unity3d").write_bytes(bundle)
    assert scan_mod.scan(str(data)).asset_names == ["MosaicsPE"]


@pytest.mark.parametrize("kind", [NONE, LZMA, LZ4])
def test_keyword_only_in_media_node_is_not_found(tmp_path: Path, kind: int) -> None:
    data = _data(tmp_path)
    asset = serialized_file(unity_string("Body_Material"))
    media = b"\x00" * 64 + unity_string("CensorTexture") + b"\x00" * 64
    bundle = unityfs_bundle(
        [("CAB-1", asset), ("CAB-1.resS", media), ("CAB-1.resource", media)],
        kind=kind,
    )
    (data / "data.unity3d").write_bytes(bundle)
    result = scan_mod.scan(str(data))
    assert result.asset_names == []
    assert result.unreadable_bundles == 0
    # Only the serialized node was searched.
    assert result.bytes_read == len(asset)


def test_damaged_bundle_counts_as_unreadable(tmp_path: Path) -> None:
    data = _data(tmp_path)
    bundle = bytearray(unityfs_bundle([("CAB-1", serialized_file(b"x" * 400))]))
    bundle[-50:] = b"\xff" * 50
    (data / "data.unity3d").write_bytes(bytes(bundle))
    result = scan_mod.scan(str(data))
    assert result.unreadable_bundles == 1


def test_unsupported_compression_counts_as_unreadable(tmp_path: Path) -> None:
    data = _data(tmp_path)
    bundle = bytearray(unityfs_bundle([("CAB-1", b"abc")], kind=NONE, info_kind=NONE))
    flags_at = bundle.index(b"2021.3.5f1\x00") + 11 + 16
    struct.pack_into(">I", bundle, flags_at, 4 | 0x40)  # LZHAM blocks info
    (data / "data.unity3d").write_bytes(bytes(bundle))
    assert scan_mod.scan(str(data)).unreadable_bundles == 1


# 2.3 unreadable bundles, code names, Live2D, progress and cancel


def test_encrypted_streaming_bundle_counts_as_unreadable(tmp_path: Path) -> None:
    data = _data(tmp_path)
    folder = data / "StreamingAssets" / "aa" / "StandaloneWindows64"
    folder.mkdir(parents=True)
    (folder / "chars_assets_all.bundle").write_bytes(b"PKABENC" + os.urandom(200))
    (folder / "noext").write_bytes(b"PKABENC" + os.urandom(200))
    (data / "StreamingAssets" / "aa" / "catalog.json").write_text("{}")
    (data / "StreamingAssets" / "movie.mp4").write_bytes(os.urandom(200))
    result = scan_mod.scan(str(data))
    assert result.unreadable_bundles == 2


def test_code_names_from_il2cpp_metadata(tmp_path: Path) -> None:
    data = _data(tmp_path)
    metadata = data / "il2cpp_data" / "Metadata"
    metadata.mkdir(parents=True)
    strings = b"\x00".join([b"", b"Player", b"enableMosaic", b"mosaicMinPx", b""])
    (metadata / "global-metadata.dat").write_bytes(
        b"\xaf\x1b\xb1\xfa" + strings + b"half enableMosaicX"
    )
    folder = data / "StreamingAssets"
    folder.mkdir()
    for index in range(3):
        (folder / f"b{index}.bundle").write_bytes(b"PKABENC" + os.urandom(64))
    result = scan_mod.scan(str(data))
    assert result.code_names == ["enableMosaic", "mosaicMinPx"]
    assert result.asset_names == []
    assert result.unreadable_bundles == 3
    assert result.live2d is False


def test_code_names_from_assembly_csharp(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "Managed").mkdir()
    (data / "Managed" / "Assembly-CSharp.dll").write_bytes(
        b"MZ\x00MosaicEffect\x00_mosaicSize\x00Q\\Assets\\Mosaic.cs\x00"
        + b"\x00<IsMosaic>k__BackingField\x00"
    )
    (data / "Managed" / "Assembly-CSharp-firstpass.dll").write_bytes(
        b"MZ\x00PixelPerfectCamera\x00"
    )
    (data / "Managed" / "UnityEngine.dll").write_bytes(b"\x00MosaicNot\x00")
    result = scan_mod.scan(str(data))
    assert result.code_names == [
        "<IsMosaic>k__BackingField",
        "_mosaicSize",
        "MosaicEffect",
    ]


def test_live2d_from_managed_dll(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "Managed").mkdir()
    (data / "Managed" / "Live2D.Cubism.Core.dll").write_bytes(b"MZ")
    assert scan_mod.scan(str(data)).live2d is True


def test_live2d_from_code_names(tmp_path: Path) -> None:
    data = _data(tmp_path)
    metadata = data / "il2cpp_data" / "Metadata"
    metadata.mkdir(parents=True)
    (metadata / "global-metadata.dat").write_bytes(b"\x00CubismModel\x00Foo\x00")
    assert scan_mod.scan(str(data)).live2d is True


def test_progress_and_cancel_between_files(tmp_path: Path) -> None:
    data = _data(tmp_path)
    for index in range(5):
        (data / f"level{index}").write_bytes(
            serialized_file(unity_string(f"Mosaic{index}"))
        )
    seen: list[tuple[int, int, str]] = []

    def progress(done: int, total: int, current: str) -> None:
        seen.append((done, total, current))

    # The user presses Cancel while the third file is shown.
    result = scan_mod.scan(str(data), progress, lambda: len(seen) >= 3)
    assert result.cancelled is True
    assert result.files_read == 2
    assert [entry[:2] for entry in seen] == [(0, 5), (1, 5), (2, 5)]
    assert seen[0][2] == "level0"


def test_scan_reports_progress_to_the_end(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "level0").write_bytes(serialized_file(unity_string("Mosaic")))
    seen: list[tuple[int, int, str]] = []
    result = scan_mod.scan(str(data), lambda d, t, c: seen.append((d, t, c)))
    assert result.cancelled is False
    assert seen[-1] == (1, 1, "")


def test_scan_changes_no_file(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "level0").write_bytes(serialized_file(unity_string("Mosaic")))
    (data / "data.unity3d").write_bytes(
        unityfs_bundle([("CAB", serialized_file(unity_string("FX/Censor")))])
    )
    before = _snapshot(tmp_path)
    _ = scan_mod.scan(str(data))
    assert _snapshot(tmp_path) == before


def test_missing_folder_gives_empty_result(tmp_path: Path) -> None:
    result = scan_mod.scan(str(tmp_path / "missing"))
    assert result.asset_names == [] and result.files_read == 0
