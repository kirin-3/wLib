# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import threading
import hashlib
import io
import json
import os
import sqlite3
import sys
import ssl
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import cast
from urllib.error import URLError
from unittest.mock import MagicMock

import pytest

from core.api import Api, normalize_version
from core.messages import msg
from core.scraper import Scraper
from core.database import (
    RPGMAKER_LINUX_RUNNER_SETTING,
    init_db,
    add_game,
    add_game_launch_target,
    get_all_games,
    get_connection,
    get_game_links,
    get_setting,
    replace_game_links,
    update_game,
    update_setting,
)
from api_patching import patch_api_name


class _FakeDownloadResponse:
    def __init__(self, data: bytes):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        _ = (exc_type, exc_value, traceback)
        return None


def test_runner_discovery_native_flatpak_and_dedup(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(tmp_path / "wlib-proton"))
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/wine" if name == "wine" else None
    )
    locations = {
        "wlib-proton/Managed/proton": "Managed",
        ".steam/steam/compatibilitytools.d/SteamGE/proton": "SteamGE (Steam)",
        ".local/share/Steam/steamapps/common/Proton 9/proton": "Proton 9 (Steam)",
        ".var/app/com.valvesoftware.Steam/data/Steam/compatibilitytools.d/FlatGE/proton": "FlatGE (Steam)",
        ".var/app/com.valvesoftware.Steam/.local/share/Steam/compatibilitytools.d/OtherGE/proton": "OtherGE (Steam)",
        ".local/share/lutris/runners/wine/wine-ge/bin/wine": "wine-ge (Lutris)",
        ".var/app/net.lutris.Lutris/data/lutris/runners/wine/flat-wine/bin/wine": "flat-wine (Lutris)",
    }
    for relative in locations:
        path = tmp_path / relative
        path.parent.mkdir(parents=True)
        path.touch()
    result = Api().get_available_runners()
    runners = result["runners"]
    assert {runner["name"] for runner in runners} == {
        "System Wine",
        "GE-Proton (latest)",
        "UMU-Proton",
        *locations.values(),
    }
    assert {runner["path"] for runner in runners} == {
        "wine",
        "GE-Proton",
        "UMU-Proton",
        *(str(tmp_path / relative) for relative in locations),
    }
    assert len({os.path.realpath(runner["path"]) for runner in runners}) == len(runners)
    try:
        (tmp_path / ".steam/root").symlink_to(
            tmp_path / ".local/share/Steam", target_is_directory=True
        )
    except OSError:
        # A Windows junction resolves the same way without symlink privileges.
        import subprocess

        if os.name != "nt":
            raise
        result = subprocess.run(
            [
                "cmd.exe",
                "/c",
                "mklink",
                "/J",
                str(tmp_path / ".steam/root"),
                str(tmp_path / ".local/share/Steam"),
            ],
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0
    runners = Api().get_available_runners()["runners"]
    assert len(runners) == len(locations) + 3


def test_api_running_and_stop_bridge(monkeypatch):
    api = Api()
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: [1, 3])
    monkeypatch.setattr(api.launcher, "stop", lambda game_id: {"success": game_id == 3})
    assert api.get_running_games() == [1, 3]
    assert api.stop_game(3) == {"success": True}


def test_custom_status_settings_validation_and_removal():
    api = Api()
    game_id = add_game("Backlog", "/tmp/game.exe")
    assert game_id is not None
    assert api.save_settings({"custom_play_statuses": [" Backlog "]})["success"]
    assert api.get_settings()["custom_play_statuses"] == ["Backlog"]
    update_game(game_id, {"play_status": "Backlog"})
    for invalid in (
        ["backlog", "Backlog"],
        ["playing"],
        ["Replaying"],
        ["in_progress"],
        [""],
        ["x" * 41],
        [7],
        "Backlog",
    ):
        assert (
            api.save_settings(
                {"custom_play_statuses": invalid, "proton_path": "must-not-save"}
            )["success"]
            is False
        )
        assert api.get_settings()["custom_play_statuses"] == ["Backlog"]
        assert get_setting("proton_path") != "must-not-save"
    assert api.save_settings({"custom_play_statuses": []})["success"]
    assert get_all_games()[0]["play_status"] == "Not Started"


def test_urm_install_overwrite_remove_and_errors(tmp_path):
    folder = tmp_path / "RenPy"
    (folder / "renpy").mkdir(parents=True)
    (folder / "game").mkdir()
    target = folder / "game.exe"
    target.touch()
    game_id = add_game("RenPy", str(target))
    assert game_id is not None
    api = Api()
    assert api.get_urm_status(game_id) == {
        "success": True,
        "renpy": True,
        "installed": False,
        "source_configured": False,
    }
    assert api.set_urm_installed(game_id, True)["success"] is False
    source = tmp_path / "mod.rpa"
    source.write_bytes(b"first")
    assert api.save_settings({"urm_rpa_path": str(source)})["success"]
    assert api.get_settings()["urm_rpa_path"] == str(source)
    installed = folder / "game" / "0x52_URM.rpa"
    assert api.set_urm_installed(game_id, True)["installed"]
    assert installed.read_bytes() == b"first"
    source.write_bytes(b"second")
    assert api.set_urm_installed(game_id, True)["installed"]
    assert installed.read_bytes() == b"second"
    source.unlink()
    assert api.set_urm_installed(game_id, True)["success"] is False
    assert installed.read_bytes() == b"second"
    assert api.set_urm_installed(game_id, False)["installed"] is False
    assert not installed.exists()
    assert api.set_urm_installed(game_id, False)["success"]
    other_id = add_game("Other", str(tmp_path / "game.exe"))
    assert other_id is not None
    assert api.get_urm_status(other_id)["renpy"] is False
    assert api.set_urm_installed(other_id, True)["success"] is False
    assert api.get_urm_status(999)["success"] is False
    assert api.set_urm_installed(999, True)["success"] is False


def test_urm_source_path_expands_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    folder = tmp_path / "RenPy"
    (folder / "renpy").mkdir(parents=True)
    (folder / "game").mkdir()
    target = folder / "game.exe"
    target.touch()
    game_id = add_game("RenPy", str(target))
    source = tmp_path / "mod.rpa"
    source.write_bytes(b"mod")
    update_setting("urm_rpa_path", "~/mod.rpa")
    api = Api()

    assert api.get_urm_status(game_id)["source_configured"] is True
    installed = api.set_urm_installed(game_id, True)
    assert installed["success"] is True
    assert installed["installed"] is True
    assert (folder / "game" / "0x52_URM.rpa").read_bytes() == b"mod"


def test_urm_failed_copy_preserves_existing_mod(monkeypatch, tmp_path):
    folder = tmp_path / "RenPy"
    (folder / "renpy").mkdir(parents=True)
    (folder / "game").mkdir()
    installed = folder / "game" / "0x52_URM.rpa"
    installed.write_bytes(b"old")
    source = tmp_path / "mod.rpa"
    source.touch()
    update_setting("urm_rpa_path", str(source))
    game_id = add_game("RenPy", str(folder / "game.exe"))
    monkeypatch.setattr(
        "shutil.copyfile", MagicMock(side_effect=OSError("copy failed"))
    )
    result = Api().set_urm_installed(game_id, True)
    assert result["success"] is False
    assert installed.read_bytes() == b"old"
    assert list((folder / "game").iterdir()) == [installed]


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wlib_api.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    init_db()
    # pytest removes tmp_path; deleting the file here races with background
    # threads that still hold it open, which Windows refuses.
    yield


@pytest.fixture(autouse=True)
def _linux_api_by_default(monkeypatch):
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    patch_api_name(monkeypatch, "is_windows", lambda: False)


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _redirect_cheat_engine_dir(monkeypatch, tmp_path):
    ce_dir = tmp_path / "home" / ".local" / "share" / "wLib" / "CheatEngine"
    patch_api_name(monkeypatch, "get_cheat_engine_dir", lambda: str(ce_dir))
    return ce_dir


def _redirect_extension_dir(monkeypatch, persistent_dir):
    patch_api_name(monkeypatch, "get_extension_dir", lambda: str(persistent_dir))


def _bundled_extension_version():
    manifest_path = (
        Path(__file__).resolve().parent.parent / "extension" / "manifest.json"
    )
    return json.loads(manifest_path.read_text(encoding="utf-8"))["version"]


def _write_existing_cheat_engine(ce_dir, content: bytes = b"old engine"):
    executable = ce_dir / "Lunar Engine" / "lunarengine-x86_64.exe"
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(content)
    return executable


@pytest.mark.parametrize(
    "member_name, checksum_ok",
    [
        ("GE-Proton-test/proton", True),
        ("../escaped", True),
        ("GE-Proton-test/proton", False),
    ],
)
def test_download_proton_ge_streams_and_filters_tar(
    monkeypatch, tmp_path, member_name, checksum_ok
):
    payload = b"proton executable"
    archive_buffer = io.BytesIO()
    with tarfile.open(fileobj=archive_buffer, mode="w:gz") as archive:
        member = tarfile.TarInfo(member_name)
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    class ChunkedResponse(io.BytesIO):
        length = len(archive_buffer.getvalue())

        def read(self, size=-1):
            assert size > 0, "tarball reads must be bounded"
            return super().read(min(size, 32))

    release = {
        "tag_name": "GE-Proton-test",
        "assets": [
            {
                "name": "GE-Proton-test.tar.gz",
                "browser_download_url": "https://example.com/GE-Proton-test.tar.gz",
            },
            {
                "name": "GE-Proton-test.sha512sum",
                "browser_download_url": "https://example.com/GE-Proton-test.sha512sum",
            },
        ],
    }
    digest = hashlib.sha512(
        archive_buffer.getvalue() if checksum_ok else b"other"
    ).hexdigest()
    responses = iter(
        [
            io.BytesIO(json.dumps(release).encode()),
            io.BytesIO(f"{digest}  GE-Proton-test.tar.gz".encode()),
            ChunkedResponse(archive_buffer.getvalue()),
        ]
    )
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *_args, **_kwargs: next(responses)
    )
    install_dir = tmp_path / "proton"
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(install_dir))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    api = Api()
    stages = []
    original_set_stage = api._set_proton_download_stage

    def record_stage(stage, done=0, total=0):
        stages.append((stage, done, total, api.get_proton_download_status()["running"]))
        original_set_stage(stage, done, total)

    monkeypatch.setattr(api, "_set_proton_download_stage", record_stage)

    result = api.download_proton_ge()

    size = len(archive_buffer.getvalue())
    assert ("Downloading GE-Proton-test", size, size, True) in stages
    assert api.get_proton_download_status()["running"] is False
    assert list(tmp_path.glob("wlib-proton-*")) == []

    if not checksum_ok:
        assert result["success"] is False
        assert "SHA-512" in str(result["error"])
        assert not (install_dir / member_name).exists()
        assert get_setting("proton_path") == ""
    elif member_name == "../escaped":
        assert result["success"] is False
        assert "outside" in str(result["error"])
        assert not (tmp_path / "escaped").exists()
        assert get_setting("proton_path") == ""
    else:
        executable = install_dir / member_name
        assert result == {"success": True, "path": str(executable)}
        assert executable.read_bytes() == payload
        assert get_setting("proton_path") == str(executable)


def test_download_proton_ge_does_not_follow_predictable_temp_symlink(
    monkeypatch, tmp_path
):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    predictable = tmp_path / "GE-Proton-test.tar.gz"
    predictable.symlink_to(victim)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(tmp_path / "proton"))

    release = {
        "tag_name": "GE-Proton-test",
        "assets": [
            {
                "name": "GE-Proton-test.tar.gz",
                "browser_download_url": "https://example.com/GE-Proton-test.tar.gz",
            },
            {
                "name": "GE-Proton-test.sha512sum",
                "browser_download_url": "https://example.com/GE-Proton-test.sha512sum",
            },
        ],
    }
    responses = iter(
        [
            io.BytesIO(json.dumps(release).encode()),
            io.BytesIO(b"0" * 128),
            io.BytesIO(b"tarball"),
        ]
    )
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *_args, **_kwargs: next(responses)
    )

    result = Api().download_proton_ge()

    assert result["success"] is False
    assert victim.read_text(encoding="utf-8") == "keep me"


def test_download_proton_ge_removes_partial_tarball_after_failure(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(tmp_path / "proton"))

    release = {
        "tag_name": "GE-Proton-test",
        "assets": [
            {
                "name": "GE-Proton-test.tar.gz",
                "browser_download_url": "https://example.com/GE-Proton-test.tar.gz",
            },
            {
                "name": "GE-Proton-test.sha512sum",
                "browser_download_url": "https://example.com/GE-Proton-test.sha512sum",
            },
        ],
    }

    class DroppedResponse(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise OSError("connection reset")
            return super().read(size)

    responses = iter(
        [
            io.BytesIO(json.dumps(release).encode()),
            io.BytesIO(b"0" * 128),
            DroppedResponse(b"partial tarball"),
        ]
    )
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *_args, **_kwargs: next(responses)
    )

    result = Api().download_proton_ge()

    assert result["success"] is False
    assert "connection reset" in str(result["error"])
    assert list(tmp_path.glob("wlib-proton-*")) == []


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_download_proton_ge_picks_assets_for_host_arch(monkeypatch, tmp_path, machine):
    release = {
        "tag_name": "GE-Proton11-7",
        "assets": [
            {
                "name": f"GE-Proton11-7-{arch}.{ext}",
                "browser_download_url": f"https://example.com/{arch}.{ext}",
            }
            for arch in ("aarch64", "x86_64")
            for ext in ("sha512sum", "tar.gz")
        ],
    }
    requested = []

    def fake_urlopen(req, *_args, **_kwargs):
        requested.append(req.full_url)
        if len(requested) == 1:
            return io.BytesIO(json.dumps(release).encode())
        return io.BytesIO(b"0" * 128)  # checksum; mismatch stops before extraction

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("platform.machine", lambda: machine)
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(tmp_path / "proton"))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    Api().download_proton_ge()

    assert requested[1:] == [
        f"https://example.com/{machine}.sha512sum",
        f"https://example.com/{machine}.tar.gz",
    ]


@pytest.mark.parametrize("mode", ["native", "custom"])
def test_api_add_game_persists_launch_mode(mode):
    api = Api()

    result = api.add_game(
        "Native", "/tmp/native.sh", launch_mode=mode, command_line_args="xsystem35"
    )

    assert result["id"] is not None
    games = get_all_games()
    assert games[0]["launch_mode"] == mode
    assert games[0]["command_line_args"] == "xsystem35"


def test_api_launch_game_passes_normalized_launch_mode(monkeypatch):
    api = Api()
    captured: dict[str, object] = {}

    def fake_launch(
        exe_path,
        command_line_args="",
        run_japanese_locale=False,
        run_wayland=False,
        auto_inject_ce=False,
        custom_prefix="",
        proton_version="",
        launch_mode="auto",
        on_exit_callback=None,
        game_id=None,
        sandbox_enabled=False,
        game_title="",
        block_network=False,
        gamemode=False,
        mangohud=False,
    ):
        captured["exe_path"] = exe_path
        captured["launch_mode"] = launch_mode
        captured["on_exit_callback"] = on_exit_callback
        captured["game_id"] = game_id
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", fake_launch)

    result = api.launch_game(1, "/tmp/game.exe", launch_mode="unknown")

    assert result["success"] is True
    assert captured["exe_path"] == "/tmp/game.exe"
    assert captured["launch_mode"] == "auto"
    assert captured["game_id"] == 1


def test_api_launch_game_passes_rpgmaker_linux_launch_mode(monkeypatch):
    api = Api()
    captured: dict[str, object] = {}

    def fake_launch(
        exe_path,
        command_line_args="",
        run_japanese_locale=False,
        run_wayland=False,
        auto_inject_ce=False,
        custom_prefix="",
        proton_version="",
        launch_mode="auto",
        on_exit_callback=None,
        game_id=None,
        sandbox_enabled=False,
        game_title="",
        block_network=False,
        gamemode=False,
        mangohud=False,
    ):
        captured["exe_path"] = exe_path
        captured["launch_mode"] = launch_mode
        captured["on_exit_callback"] = on_exit_callback
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", fake_launch)

    result = api.launch_game(1, "/tmp/game.exe", launch_mode="rpgmaker_linux")

    assert result["success"] is True
    assert captured["exe_path"] == "/tmp/game.exe"
    assert captured["launch_mode"] == "rpgmaker_linux"


def test_api_launch_target_crud_and_reorder():
    api = Api()
    game_id = add_game(title="Multi Part", exe_path="/tmp/main.exe")
    other_id = add_game(title="Other", exe_path="/tmp/other.exe")
    assert game_id is not None
    assert other_id is not None

    first = api.create_launch_target(game_id, "Part 1", "/tmp/part1.exe")
    second = api.create_launch_target(game_id, "Part 2", "/tmp/part2.exe")
    other = api.create_launch_target(other_id, "Other", "/tmp/other-part.exe")

    assert first["success"] is True
    assert second["success"] is True
    assert other["success"] is True

    first_target = cast(dict[str, object], first["target"])
    second_target = cast(dict[str, object], second["target"])
    other_target = cast(dict[str, object], other["target"])

    update = api.update_launch_target(
        int(str(second_target["id"])),
        {"label": "Season 2", "exe_path": "/tmp/s2.exe"},
    )
    assert update["success"] is True
    updated_target = cast(dict[str, object], update["target"])
    assert updated_target["label"] == "Season 2"
    assert updated_target["exe_path"] == "/tmp/s2.exe"

    invalid_reorder = api.reorder_launch_targets(
        game_id, [first_target["id"], other_target["id"]]
    )
    assert invalid_reorder["success"] is False
    assert invalid_reorder["error_code"] == "invalid_target_order"

    reorder = api.reorder_launch_targets(
        game_id, [second_target["id"], first_target["id"]]
    )
    assert reorder["success"] is True
    reordered_targets = cast(list[dict[str, object]], reorder["targets"])
    assert [target["label"] for target in reordered_targets] == [
        "Season 2",
        "Part 1",
    ]

    listed = api.get_launch_targets(game_id)
    assert [target["label"] for target in listed] == ["Season 2", "Part 1"]

    delete = api.delete_launch_target(int(str(first_target["id"])))
    assert delete["success"] is True
    assert [target["label"] for target in api.get_launch_targets(game_id)] == [
        "Season 2"
    ]


def test_api_launch_target_validation_errors():
    api = Api()
    game_id = add_game(title="Invalid Target", exe_path="/tmp/main.exe")
    assert game_id is not None

    blank_label = api.create_launch_target(game_id, " ", "/tmp/part.exe")
    blank_path = api.create_launch_target(game_id, "Part", " ")
    missing_parent = api.create_launch_target(9999, "Part", "/tmp/part.exe")

    assert blank_label["success"] is False
    assert blank_label["error_code"] == "invalid_target"
    assert blank_path["success"] is False
    assert blank_path["error_code"] == "invalid_target"
    assert missing_parent["success"] is False
    assert missing_parent["error_code"] == "game_not_found"

    not_found_update = api.update_launch_target(9999, {"label": "Missing"})
    not_found_delete = api.delete_launch_target(9999)
    assert not_found_update["error_code"] == "target_not_found"
    assert not_found_delete["error_code"] == "target_not_found"


def test_download_cheat_engine_preserves_existing_install_on_download_failure(
    monkeypatch, tmp_path
):
    ce_dir = _redirect_cheat_engine_dir(monkeypatch, tmp_path)
    existing_executable = _write_existing_cheat_engine(ce_dir)

    def failing_urlopen(*_args, **_kwargs):
        raise URLError("network down")

    monkeypatch.setattr("urllib.request.urlopen", failing_urlopen)

    result = Api().download_cheat_engine()

    assert result["success"] is False
    assert "network down" in str(result["error"])
    assert existing_executable.read_bytes() == b"old engine"
    assert not list(ce_dir.parent.glob("CheatEngine-download-*"))


def test_a_failed_restore_of_cheat_engine_is_translated(
    monkeypatch, tmp_path, in_language
):
    _redirect_cheat_engine_dir(monkeypatch, tmp_path)
    api = Api()
    restore = msg(
        "settings.message.failed_to_restore_previous_cheat_engine", reason="x"
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("network down")),
    )
    monkeypatch.setattr(api, "_restore_cheat_engine_backup", lambda *_a: restore)
    error = api.download_cheat_engine()["error"]
    assert error == f"network down; {restore}"
    assert in_language()(error) == f"network down; ⟦{restore}⟧"


def test_download_cheat_engine_preserves_existing_install_when_verification_fails(
    monkeypatch, tmp_path
):
    ce_dir = _redirect_cheat_engine_dir(monkeypatch, tmp_path)
    existing_executable = _write_existing_cheat_engine(ce_dir)
    archive_data = _zip_bytes({"readme.txt": b"missing executable"})
    monkeypatch.setattr(
        "core.api_mixins.runtimes.LUNAR_ENGINE_SHA256",
        hashlib.sha256(archive_data).hexdigest(),
    )

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: _FakeDownloadResponse(archive_data),
    )

    result = Api().download_cheat_engine()

    assert result["success"] is False
    assert "lunarengine-x86_64.exe" in str(result["error"])
    assert existing_executable.read_bytes() == b"old engine"
    assert not list(ce_dir.parent.glob("CheatEngine-download-*"))


def test_download_cheat_engine_rejects_archive_with_wrong_checksum(
    monkeypatch, tmp_path
):
    ce_dir = _redirect_cheat_engine_dir(monkeypatch, tmp_path)
    existing_executable = _write_existing_cheat_engine(ce_dir)
    archive_data = _zip_bytes(
        {"Lunar Engine/lunarengine-x86_64.exe": b"tampered engine"}
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: _FakeDownloadResponse(archive_data),
    )

    result = Api().download_cheat_engine()

    assert result["success"] is False
    assert "SHA-256" in str(result["error"])
    assert existing_executable.read_bytes() == b"old engine"
    assert not list(ce_dir.parent.glob("CheatEngine-download-*"))


def test_download_cheat_engine_replaces_install_after_verified_download(
    monkeypatch, tmp_path
):
    ce_dir = _redirect_cheat_engine_dir(monkeypatch, tmp_path)
    old_executable = _write_existing_cheat_engine(ce_dir)
    old_marker = ce_dir / "old-marker.txt"
    old_marker.write_text("old install", encoding="utf-8")
    archive_data = _zip_bytes({"Lunar Engine/lunarengine-x86_64.exe": b"new engine"})
    monkeypatch.setattr(
        "core.api_mixins.runtimes.LUNAR_ENGINE_SHA256",
        hashlib.sha256(archive_data).hexdigest(),
    )

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_args, **_kwargs: _FakeDownloadResponse(archive_data),
    )

    result = Api().download_cheat_engine()

    assert result["success"] is True
    installed_path = str(result["path"])
    assert Path(installed_path).name == "lunarengine-x86_64.exe"
    assert Path(installed_path).parent.name == "Lunar Engine"
    assert os.path.exists(installed_path)
    assert old_executable.read_bytes() == b"new engine"
    assert not old_marker.exists()
    assert not list(ce_dir.parent.glob("CheatEngine-download-*"))
    assert not list(ce_dir.parent.glob("CheatEngine-backup-*"))


def test_api_settings_persist_rpgmaker_linux_runner_path(tmp_path):
    runner_path = tmp_path / "rpgmaker-linux"
    runner_path.write_text("#!/bin/sh\n", encoding="utf-8")
    runner_path.chmod(0o755)

    api = Api()
    first_save = api.save_settings(
        {
            "proton_path": "/opt/proton",
            "wine_prefix_path": "/tmp/wlib-prefix",
            "enable_logging": True,
        }
    )
    assert first_save["success"] is True

    result = api.save_settings({"rpgmaker_linux_runner_path": str(runner_path)})

    assert result["success"] is True
    assert get_setting("proton_path") == "/opt/proton"
    assert get_setting("wine_prefix_path") == "/tmp/wlib-prefix"
    assert get_setting("enable_logging") == "true"
    assert get_setting(RPGMAKER_LINUX_RUNNER_SETTING) == str(runner_path)

    settings = api.get_settings()
    status = cast(dict[str, object], settings["rpgmaker_linux_runner_status"])
    assert settings["rpgmaker_linux_runner_path"] == str(runner_path)
    assert status["configured_path"] == str(runner_path)
    if status["available"]:
        assert status["path"] == str(runner_path)
    if status["available"]:
        assert status["source"] == "configured"


def test_api_launch_game_uses_selected_target_path_and_parent_playtime(monkeypatch):
    api = Api()
    game_id = add_game(title="Multi Part", exe_path="/tmp/main.exe")
    assert game_id is not None
    target = add_game_launch_target(game_id, "Part 2", "/tmp/part2.exe")
    captured: dict[str, object] = {}

    def fake_launch(
        exe_path,
        command_line_args="",
        run_japanese_locale=False,
        run_wayland=False,
        auto_inject_ce=False,
        custom_prefix="",
        proton_version="",
        launch_mode="auto",
        on_exit_callback=None,
        game_id=None,
        sandbox_enabled=False,
        game_title="",
        block_network=False,
        gamemode=False,
        mangohud=False,
    ):
        captured["exe_path"] = exe_path
        captured["command_line_args"] = command_line_args
        captured["run_japanese_locale"] = run_japanese_locale
        captured["run_wayland"] = run_wayland
        captured["auto_inject_ce"] = auto_inject_ce
        captured["custom_prefix"] = custom_prefix
        captured["proton_version"] = proton_version
        captured["launch_mode"] = launch_mode
        captured["on_exit_callback"] = on_exit_callback
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", fake_launch)

    result = api.launch_game(
        game_id,
        target["exe_path"],
        "--fullscreen",
        True,
        True,
        True,
        "/tmp/prefix",
        "/tmp/proton",
        "wine_proton",
    )

    assert result["success"] is True
    assert captured["exe_path"] == "/tmp/part2.exe"
    assert captured["command_line_args"] == "--fullscreen"
    assert captured["run_japanese_locale"] is True
    assert captured["run_wayland"] is True
    assert captured["auto_inject_ce"] is True
    assert captured["custom_prefix"] == "/tmp/prefix"
    assert captured["proton_version"] == "/tmp/proton"
    assert captured["launch_mode"] == "wine_proton"

    on_exit = captured["on_exit_callback"]
    assert callable(on_exit)
    on_exit(42, True)

    game = get_all_games()[0]
    assert game["playtime_seconds"] == 42
    assert game["last_played"]


def _check_saved_thread(api, url):
    from core import database, lewdcorner

    match = (
        database.find_game_by_lc_url(url)
        if lewdcorner.extract_thread_id(url)
        else database.find_game_by_f95_url(url)
    )
    assert match
    return api.check_game_for_updates(match["id"])


def test_check_for_updates_rejects_unknown_version(monkeypatch):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
    )

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Demo [Unknown]",
            "version": "Unknown",
        },
    )

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is False
    assert result["error_code"] == "extract_failed"


def test_check_for_updates_propagates_structured_scraper_error(monkeypatch):
    api = Api()
    add_game("Demo", "", "https://f95zone.to/threads/demo.123/")

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": False,
            "code": "blocked",
            "error": "Blocked by anti-bot challenge while loading thread",
        },
    )

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is False
    assert result["error_code"] == "blocked"
    assert "Blocked" in str(result.get("error", ""))


def test_extract_failed_check_stores_page_metadata_it_read(monkeypatch):
    """A versionless page is still a successful page read for thread metadata."""
    api = Api()
    url = "https://f95zone.to/threads/unversioned.400/"
    _ = add_game("Unversioned", "", f95_url=url)
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": False,
            "code": "extract_failed",
            "error": "Could not extract a version from thread",
            "thread_completed": True,
            "thread_main_post_checked_at": "2026-10-28T00:00:00",
            "screenshots": ["https://example.com/shot.png"],
        },
    )

    result = _check_saved_thread(api, url)

    assert result["success"] is False
    assert result["error_code"] == "extract_failed"
    game = get_all_games()[0]
    assert game["thread_completed"] == 1
    assert game["thread_main_post_checked_at"] == "2026-10-28T00:00:00"
    assert game["screenshots"] == ["https://example.com/shot.png"]


def test_bulk_extract_failed_page_keeps_completion_and_screenshots(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/unversioned.401/"
    _ = add_game("Unversioned", "", f95_url=url)
    page_result = {
        "success": False,
        "code": "extract_failed",
        "error": "Could not extract a version from thread",
        "thread_completed": True,
        "thread_main_post_checked_at": "2026-10-28T00:00:00",
        "screenshots": ["https://example.com/bulk.png"],
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates()["success"]

    game = get_all_games()[0]
    assert game["thread_completed"] == 1
    assert game["screenshots"] == ["https://example.com/bulk.png"]
    result = api.get_update_status()["results"][0]
    assert result["error_code"] == "extract_failed"
    assert result["newly_finished"] is True


def test_build_scraper_error_payload_blocked_unavailable():
    api = Api()
    result = api._build_scraper_error_payload(
        {
            "success": False,
            "code": "blocked",
            "error": "Blocked by anti-bot challenge",
            "browser_fallback": "unavailable",
        },
        "Failed to check for updates",
    )
    assert result["error_code"] == "blocked"
    assert result["browser_fallback"] == "unavailable"
    assert "keep a browser with the wlib extension open" in str(result["error"]).lower()


def test_build_scraper_error_payload_blocked_failed():
    api = Api()
    result = api._build_scraper_error_payload(
        {
            "success": False,
            "code": "blocked",
            "error": "Blocked by anti-bot challenge",
            "browser_fallback": "failed",
        },
        "Failed to check for updates",
    )
    assert result["error_code"] == "blocked"
    assert result["browser_fallback"] == "failed"
    assert "open f95zone in that browser" in str(result["error"]).lower()
    assert "complete any check" in str(result["error"]).lower()


@pytest.mark.parametrize(
    ("fallback", "hint"),
    [
        ("unavailable", "extension is not connected"),
        ("logged_out", "without an F95Zone login"),
        ("failed", "could not load it"),
        (None, "Log in to F95Zone in the browser"),
    ],
)
def test_build_scraper_error_payload_login_required(fallback, hint):
    api = Api()
    payload: dict[str, object] = {
        "success": False,
        "code": "login_required",
        "error": "Login is required",
    }
    if fallback is not None:
        payload["browser_fallback"] = fallback
    result = api._build_scraper_error_payload(payload, "Failed to check")
    assert result["error_code"] == "login_required"
    assert str(result["error"]).startswith("Login is required. ")
    assert hint in str(result["error"])
    if fallback is not None:
        assert result["browser_fallback"] == fallback
    else:
        assert "browser_fallback" not in result


def test_bulk_check_error_explains_extension_login(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/requests.61053/"
    _ = add_game("Members Only", "0.1", f95_url=url)
    page_result = {
        "success": False,
        "code": "login_required",
        "error": "Login is required to access this thread",
        "browser_fallback": "logged_out",
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates()["success"]

    result = api.get_update_status()["results"][0]
    assert result["error_code"] == "login_required"
    assert result["browser_fallback"] == "logged_out"
    assert "without an F95Zone login" in result["error"]


def test_build_scraper_error_payload_rate_limited_unchanged():
    api = Api()
    result = api._build_scraper_error_payload(
        {"success": False, "code": "rate_limited", "error": "Rate limited"},
        "Failed",
    )
    assert result["error_code"] == "rate_limited"
    assert "try again later" in str(result["error"])
    assert "browser_fallback" not in result


def test_check_for_updates_succeeds_with_actionable_version(monkeypatch):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
    )

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Demo [v1.1]",
            "version": "1.1",
        },
    )

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is True
    assert result["version"] == "1.1"
    assert result["has_update"] is True


def test_check_for_updates_stores_page_rating(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/rated.123/"
    game_id = add_game(title="Rated", exe_path="/tmp/r.exe", f95_url=url, version="1.0")
    assert game_id is not None
    page = {
        "success": True,
        "version": "1.1",
        "rating": 4.6,
        "rating_count": "120 reviews",
    }
    monkeypatch.setattr(
        api.scraper, "get_thread_version", lambda *_args, **_kwargs: dict(page)
    )

    assert _check_saved_thread(api, url)["success"] is True
    # The check queues a background resolve pass; let it end before the
    # manual rating below, or it can write the page rating back over it.
    assert api.source_resolver.wait_idle()

    game = get_all_games()[0]
    assert game["rating"] == "4.6/5 (120 reviews)"
    assert game["rating_count"] == 120
    assert str(game["rating_updated_at"]).startswith("20")

    _ = update_game(
        game_id,
        {
            "rating": "4.1/5 (30 reviews)",
            "rating_count": 30,
            "rating_updated_at": "x",
        },
    )
    page.pop("rating")
    page.pop("rating_count")
    assert _check_saved_thread(api, url)["success"] is True
    assert api.source_resolver.wait_idle()
    game = get_all_games()[0]
    assert game["rating"] == "4.1/5 (30 reviews)"
    assert game["rating_count"] == 30
    assert game["rating_updated_at"] == "x"


def test_store_f95_rating_without_count_and_out_of_range():
    api = Api()
    url = "https://f95zone.to/threads/rated.124/"
    game_id = add_game(title="Rated", exe_path="/tmp/r.exe", f95_url=url)
    assert game_id is not None

    assert api._store_f95_rating_for_url(url, {"rating": 7.0}) == {}
    assert get_all_games()[0]["rating"] == ""
    assert get_all_games()[0]["rating_count"] is None
    assert api._store_f95_rating_for_url(url, {"rating": 4.25}) == {
        game_id: {"rating": "", "rating_count": None, "rating_updated_at": ""}
    }
    assert get_all_games()[0]["rating"] == "4.2/5"
    assert get_all_games()[0]["rating_count"] is None
    # The same text and count again is not a change, but the read time still moves.
    assert api._store_f95_rating_for_url(url, {"rating": 4.2}) == {}

    # Comma-grouped count stores the integer count and returns previous count for undo.
    prev = api._store_f95_rating_for_url(
        url, {"rating": 4.5, "rating_count": "1,234 reviews"}
    )
    assert prev[game_id]["rating"] == "4.2/5"
    assert prev[game_id]["rating_count"] is None
    assert get_all_games()[0]["rating"] == "4.5/5 (1,234 reviews)"
    assert get_all_games()[0]["rating_count"] == 1234

    # Unreadable count text stores no count and omits the unreadable text.
    prev2 = api._store_f95_rating_for_url(
        url, {"rating": 4.2, "rating_count": "not a count"}
    )
    assert prev2[game_id]["rating"] == "4.5/5 (1,234 reviews)"
    assert prev2[game_id]["rating_count"] == 1234
    assert get_all_games()[0]["rating"] == "4.2/5"
    assert get_all_games()[0]["rating_count"] is None

    # Undo restores both rating text and count.
    _ = api.update_game(game_id, prev2[game_id])
    assert get_all_games()[0]["rating"] == "4.5/5 (1,234 reviews)"
    assert get_all_games()[0]["rating_count"] == 1234


def test_page_with_fewer_than_five_ratings_keeps_the_stored_rating():
    api = Api()
    url = "https://f95zone.to/threads/rated.125/"
    game_id = add_game(title="Rated", exe_path="/tmp/r.exe", f95_url=url)
    assert game_id is not None
    _ = update_game(
        game_id,
        {"rating": "5.0/5 (1 review)", "rating_count": 1, "rating_updated_at": "x"},
    )
    page = Scraper()._extract_page(
        '<html><body><article class="message-threadStarterPost"><div class="bbWrapper">'
        "</div></article>"
        '<div class="f95rv-banner "><a class="f95rv-banner-count">'
        "1 ratings &middot; a score shows from 5 ratings</a></div></body></html>"
    )

    assert api._store_f95_rating_for_url(url, page) == {}
    game = get_all_games()[0]
    assert game["rating"] == "5.0/5 (1 review)"
    assert game["rating_count"] == 1
    assert game["rating_updated_at"] == "x"


def test_bulk_page_fallback_stores_rating(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/rated.125/"
    game_id = add_game("Rated", "/tmp/r.exe", f95_url=url, version="1.0")
    assert game_id is not None
    page = {
        "success": True,
        "version": "1.0",
        "thread_completed": False,
        "thread_main_post_checked_at": "2026-11-01T00:00:00+00:00",
        "rating": 4.6,
        "rating_count": "120 reviews",
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page) and {},
    )

    _run_update_check(api, [game_id])

    assert get_all_games()[0]["rating"] == "4.6/5 (120 reviews)"


def test_check_for_updates_matches_unnormalized_url(monkeypatch):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
    )
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {"success": True, "version": "1.0"},
    )

    result = _check_saved_thread(api, "http://www.f95zone.to/threads/demo.123")

    assert result["has_update"] is False
    assert get_all_games()[0]["latest_version"] == "1.0"


def test_thread_completion_write_reports_only_new_transition():
    api = Api()
    url = "https://f95zone.to/threads/finished.124/"
    game_id = add_game("Finished", "", f95_url=url)
    assert game_id is not None

    assert api._update_thread_edit_metadata_for_url(
        url, {"thread_completed": True}
    ) == [game_id]
    assert get_all_games()[0]["thread_completed"] == 1
    assert (
        api._update_thread_edit_metadata_for_url(url, {"thread_completed": True}) == []
    )
    assert (
        api._update_thread_edit_metadata_for_url(url, {"thread_completed": False}) == []
    )
    assert get_all_games()[0]["thread_completed"] == 0
    assert api._update_thread_edit_metadata_for_url(
        url, {"thread_completed": True}
    ) == [game_id]


@pytest.mark.parametrize("off", [True, False])
def test_check_for_updates_reports_newly_finished_for_wishlist_only(monkeypatch, off):
    api = Api()
    url = "https://f95zone.to/threads/wishlist.125/"
    game_id = add_game("Wishlisted", "", f95_url=url, version="1.0")
    update_game(game_id, {"update_checks_off": off})
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "version": "1.1",
            "thread_completed": True,
        },
    )

    first = _check_saved_thread(api, url)
    second = _check_saved_thread(api, url)
    assert first["has_update"] is False
    assert first["newly_finished"] is not off
    assert second["newly_finished"] is False
    assert get_all_games()[0]["thread_completed"] == 1


def test_check_for_updates_separates_ownership_and_installation(monkeypatch):
    from core.database import get_game

    api = Api()
    owned_pathless_url = "https://f95zone.to/threads/owned-pathless.126/"
    wish_missing_url = "https://f95zone.to/threads/wish-missing.127/"
    owned_id = add_game(
        "Owned Pathless",
        "",
        f95_url=owned_pathless_url,
        version="1.0",
        ownership="owned",
    )
    wish_id = add_game(
        "Installed Wish",
        "/nonexistent-drive/missing-game.exe",
        f95_url=wish_missing_url,
        version="1.0",
        ownership="wishlist",
    )
    assert owned_id is not None and wish_id is not None
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "version": "1.1",
            "thread_completed": True,
        },
    )

    owned_result = _check_saved_thread(api, owned_pathless_url)
    assert owned_result["has_update"] is False
    assert owned_result["newly_finished"] is False

    wish_result = _check_saved_thread(api, wish_missing_url)
    assert wish_result["has_update"] is True
    assert wish_result["newly_finished"] is True

    # Launching a configured missing file reports an error without changing ownership.
    launch_result = api.launch_game(wish_id, "/nonexistent-drive/missing-game.exe")
    assert launch_result["success"] is False
    stored = get_game(wish_id)
    assert stored is not None
    assert stored["ownership"] == "wishlist"
    assert stored["exe_path"] == "/nonexistent-drive/missing-game.exe"


@pytest.mark.parametrize(
    "local_version, has_update", [("b12", True), ("Final", False), ("", True)]
)
def test_check_for_updates_non_numeric_version(monkeypatch, local_version, has_update):
    api = Api()
    url = "https://f95zone.to/threads/demo.123/"
    add_game(title="Demo", exe_path="/tmp/demo.exe", f95_url=url, version=local_version)
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "version": api.scraper._extract_version_from_title("Demo [Final] [Dev]"),
        },
    )
    result = _check_saved_thread(api, url)
    assert result["success"] is True
    assert result["version"] == "Final"
    assert result["has_update"] is has_update


def test_check_for_updates_returns_blocked_without_retry(monkeypatch):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
    )

    calls = []

    def fake_get_thread_version(
        _url,
        include_metadata=False,
    ):
        calls.append(include_metadata)
        return {
            "success": False,
            "code": "blocked",
            "error": "Blocked by anti-bot challenge while loading thread",
        }

    monkeypatch.setattr(api.scraper, "get_thread_version", fake_get_thread_version)

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is False
    assert result["error_code"] == "blocked"
    assert calls == [True]


def test_settings_ignore_legacy_browser_path():
    api = Api()
    assert api.save_settings({"playwright_browsers_path": "/legacy"})["success"] is True
    assert get_setting("playwright_browsers_path") is None
    assert "playwright_browsers_path" not in api.get_settings()


def test_check_for_updates_backfills_missing_metadata(monkeypatch):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
        tags="",
        engine="",
        cover_image="",
    )

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Demo [v1.1]",
            "version": "1.1",
            "engine": "Ren'Py",
            "tags": ["3dcg", "sandbox"],
            "cover_image": "https://img.example/cover.jpg",
        },
    )

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is True
    assert result["metadata_updated"] == 1

    game = get_all_games()[0]
    assert game["engine"] == "Ren'Py"
    assert game["tags"] == "3dcg, sandbox"
    assert game["cover_image_path"] == "https://img.example/cover.jpg"


def test_thread_metadata_replaces_stored_non_engine_prefix():
    url = "https://f95zone.to/threads/demo.123/"
    add_game(title="Demo", exe_path="/tmp/demo.exe", f95_url=url, engine="VN")

    _ = Api()._backfill_missing_metadata_for_url(url, {"engine": "Ren'Py"})

    assert get_all_games()[0]["engine"] == "Ren'Py"


def test_check_for_updates_fills_empty_f95_baseline_after_tag_edit(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/demo.123/"
    game_id = add_game("Demo", "", url, tags="Watched on F95")
    assert game_id is not None
    _ = update_game(game_id, {"f95_tags": "", "tags_user_edited": 1})
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "version": "1.1",
            "engine": "Ren'Py",
            "tags": ["3dcg", "rpg"],
        },
    )

    result = _check_saved_thread(api, url)

    assert result["success"] is True
    assert result["metadata_updated"] == 1
    game = get_all_games()[0]
    assert (game["tags"], game["f95_tags"], game["tags_user_edited"]) == (
        "3dcg, rpg, Watched on F95",
        "3dcg, rpg",
        1,
    )


def test_backfill_skips_tags_the_user_edited():
    marked = "https://f95zone.to/threads/marked.1/"
    plain = "https://f95zone.to/threads/plain.2/"
    marked_id = add_game(title="Marked", exe_path="/tmp/m.exe", f95_url=marked)
    add_game(title="Plain", exe_path="/tmp/p.exe", f95_url=plain)
    assert marked_id is not None
    _ = update_game(marked_id, {"tags_user_edited": True})

    api = Api()
    _ = api._backfill_missing_metadata_for_url(marked, {"tags": ["a", "b"]})
    _ = api._backfill_missing_metadata_for_url(plain, {"tags": ["a", "b"]})

    tags = {g["title"]: g["tags"] for g in get_all_games()}
    assert tags == {"Marked": "", "Plain": "a, b"}
    baselines = {g["title"]: g["f95_tags"] for g in get_all_games()}
    assert baselines == {"Marked": None, "Plain": "a, b"}


def test_backfill_fills_missing_developer_from_thread_title():
    url = "https://f95zone.to/threads/demo.123/"
    add_game(title="Demo", exe_path="/tmp/demo.exe", f95_url=url)
    other = "https://f95zone.to/threads/other.456/"
    add_game(title="Other", exe_path="/tmp/o.exe", f95_url=other, developer="Mine")

    title = {"title": "Demo [v0.5] [Studio Dev]"}
    assert Api()._backfill_missing_metadata_for_url(url, title) == 1
    _ = Api()._backfill_missing_metadata_for_url(
        other, {"title": "Other [v1] [Theirs]"}
    )

    developers = {g["title"]: g["developer"] for g in get_all_games()}
    assert developers == {"Demo": "Studio Dev", "Other": "Mine"}


def test_backfill_normalizes_unnormalized_url():
    url = "https://f95zone.to/threads/demo.123/"
    add_game(title="Demo", exe_path="/tmp/demo.exe", f95_url=url, engine="")

    updated = Api()._backfill_missing_metadata_for_url(
        "http://www.f95zone.to/threads/demo.123",
        {"engine": "Unity", "tags": [], "cover_image": ""},
    )

    assert updated == 1
    assert get_all_games()[0]["engine"] == "Unity"


def test_backfill_replaces_on_hold_prefix_with_normalization():
    url = "https://f95zone.to/threads/demo.123/"
    add_game(title="Demo", exe_path="/tmp/demo.exe", f95_url=url, engine="On Hold")

    updated = Api()._backfill_missing_metadata_for_url(
        url, {"engine": "Godot", "tags": [], "cover_image": ""}
    )

    assert updated == 1
    assert get_all_games()[0]["engine"] == "Godot"


def test_check_all_updates_thread_start_failure_resets_running(monkeypatch):

    api = Api()
    _ = add_game(
        title="Game",
        exe_path="/tmp/game.sh",
        f95_url="https://f95zone.to/threads/game.1/",
    )

    class _FailingThread:
        def __init__(self, *args, **kwargs):
            _ = (args, kwargs)

        def start(self):
            raise OSError("no thread")

    monkeypatch.setattr(threading, "Thread", _FailingThread)
    result = api.check_all_updates()
    assert result["success"] is False
    status = api.get_update_status()
    assert status["running"] is False
    assert status["outcome"] == "failed"


def test_check_for_updates_refreshes_thread_edit_metadata_without_overwriting_existing_fields(
    monkeypatch,
):
    api = Api()
    add_game(
        title="Demo",
        exe_path="/tmp/demo.exe",
        f95_url="https://f95zone.to/threads/demo.123/",
        version="1.0",
        tags="existing",
        engine="Unity",
        cover_image="https://img.example/existing.jpg",
    )

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Demo [v1.1]",
            "version": "1.1",
            "engine": "Ren'Py",
            "tags": ["3dcg", "sandbox"],
            "cover_image": "https://img.example/new-cover.jpg",
            "thread_main_post_last_edit_at": "2026-03-06T22:59:58+0300",
            "thread_main_post_checked_at": "2026-03-07T01:00:00",
        },
    )

    result = _check_saved_thread(api, "https://f95zone.to/threads/demo.123/")

    assert result["success"] is True

    game = get_all_games()[0]
    assert game["engine"] == "Unity"
    assert game["tags"] == "existing"
    assert game["cover_image_path"] == "https://img.example/existing.jpg"
    assert game["thread_main_post_last_edit_at"] == "2026-03-06T22:59:58+0300"
    assert game["thread_main_post_checked_at"] == "2026-03-07T01:00:00"


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):
        _ = daemon
        self._run = lambda: target(*args)

    def start(self):
        self._run()


class _DeferredThread(_InlineThread):
    def start(self):
        pass


def test_add_game_returns_before_metadata_fetch(monkeypatch):
    api = Api()
    monkeypatch.setattr("threading.Thread", _DeferredThread)

    result = api.add_game(
        title="Pending",
        exe_path="/tmp/pending.exe",
        f95_url="https://f95zone.to/threads/p.1/",
    )
    no_url = api.add_game(title="Local", exe_path="/tmp/local.exe")

    assert result["success"] is True and result["metadata_pending"] is True
    assert no_url["metadata_pending"] is False
    pending = {game["title"]: game.get("metadata_pending") for game in api.get_games()}
    assert pending == {"Pending": True, "Local": None}


def test_add_game_backfills_missing_metadata(monkeypatch):
    api = Api()
    monkeypatch.setattr("threading.Thread", _InlineThread)

    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {
            "success": True,
            "engine": "Unity",
            "tags": ["3d", "adventure"],
            "cover_image": "https://img.example/new-cover.jpg",
        },
    )

    result = api.add_game(
        title="Manual Add",
        exe_path="/tmp/manual.exe",
        f95_url="https://f95zone.to/threads/manual.321/",
        tags="",
        engine="",
        cover_image="",
    )

    assert result["id"] is not None
    assert "metadata_pending" not in api.get_games()[0]

    game = get_all_games()[0]
    assert game["engine"] == "Unity"
    assert game["tags"] == "3d, adventure"
    assert game["cover_image_path"] == "https://img.example/new-cover.jpg"


def test_add_game_updates_thread_edit_metadata_without_overwriting_existing_fields(
    monkeypatch,
):
    api = Api()
    monkeypatch.setattr("threading.Thread", _InlineThread)

    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {
            "success": True,
            "engine": "Ren'Py",
            "tags": ["sandbox"],
            "cover_image": "https://img.example/other.jpg",
            "thread_main_post_last_edit_at": "2026-03-06T22:59:58+0300",
            "thread_main_post_checked_at": "2026-03-07T01:00:00",
        },
    )

    result = api.add_game(
        title="Manual Add",
        exe_path="/tmp/manual.exe",
        f95_url="https://f95zone.to/threads/manual.321/",
        tags="existing",
        engine="Unity",
        cover_image="https://img.example/existing.jpg",
    )

    assert result["id"] is not None

    game = get_all_games()[0]
    assert game["engine"] == "Unity"
    assert game["tags"] == "existing"
    assert game["cover_image_path"] == "https://img.example/existing.jpg"
    assert game["thread_main_post_last_edit_at"] == "2026-03-06T22:59:58+0300"
    assert game["thread_main_post_checked_at"] == "2026-03-07T01:00:00"


def test_get_executable_modified_time_reports_file_timestamp(tmp_path):
    api = Api()
    executable = tmp_path / "demo.exe"
    executable.write_text("demo")

    result = api.get_executable_modified_time(str(executable))

    assert result["success"] is True
    assert isinstance(result["modified_at"], str)


def test_get_executable_modified_time_handles_missing_file(tmp_path):
    api = Api()

    result = api.get_executable_modified_time(str(tmp_path / "missing.exe"))

    assert result["success"] is False
    assert result["modified_at"] is None


def test_add_game_rejects_duplicate_f95_url(monkeypatch):
    api = Api()
    # The metadata thread must finish before teardown removes the database (Windows locks open files).
    monkeypatch.setattr("threading.Thread", _InlineThread)

    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {"success": False},
    )

    first = api.add_game(
        title="First",
        exe_path="/tmp/first.exe",
        f95_url="https://f95zone.to/threads/dupe.777/",
    )
    second = api.add_game(
        title="Second",
        exe_path="/tmp/second.exe",
        f95_url="https://f95zone.to/threads/dupe.777/",
    )

    assert first["id"] is not None
    assert second["success"] is False
    assert second["error_code"] == "duplicate_url"


def test_add_game_rejects_duplicate_thread_url_variants(monkeypatch):
    api = Api()
    # The metadata thread must finish before teardown removes the database (Windows locks open files).
    monkeypatch.setattr("threading.Thread", _InlineThread)

    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {"success": False},
    )

    first = api.add_game(
        title="First",
        exe_path="/tmp/first.exe",
        f95_url="https://f95zone.to/threads/original-slug.777/",
    )
    second = api.add_game(
        title="Second",
        exe_path="/tmp/second.exe",
        f95_url="https://f95zone.to/threads/renamed-slug.777/page-2?latest=1#post-5",
    )

    assert first["id"] is not None
    assert second["success"] is False
    assert second["error_code"] == "duplicate_url"


def test_update_game_rejects_duplicate_thread_url_variants(monkeypatch):
    api = Api()
    # The metadata threads must finish before teardown removes the database (Windows locks open files).
    monkeypatch.setattr("threading.Thread", _InlineThread)

    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {"success": False},
    )

    first = api.add_game(
        title="First",
        exe_path="/tmp/first.exe",
        f95_url="https://f95zone.to/threads/original-slug.777/",
    )
    second = api.add_game(
        title="Second",
        exe_path="/tmp/second.exe",
        f95_url="https://f95zone.to/threads/different-slug.888/",
    )

    result = api.update_game(
        cast(int, second["id"]),
        {"f95_url": "https://f95zone.to/threads/renamed-slug.777/page-3#post-42"},
    )

    assert first["id"] is not None
    assert result["success"] is False
    assert result["error_code"] == "duplicate_url"


def test_api_update_game_returns_auto_filled_finished_version():
    api = Api()
    game_id = add_game("Auto Filled", "/tmp/game.exe", version="0.5")
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing"})

    result = api.update_game(game_id, {"play_status": "Completed"})

    assert result["success"] is True
    assert result["finished_version"] == "0.5"


def test_api_update_game_response_omits_finished_version_when_not_filled():
    api = Api()
    game_id = add_game("Unrelated Edit", "/tmp/game2.exe")
    assert game_id is not None

    result = api.update_game(game_id, {"rating": "9/10"})

    assert result == {"success": True, "changed_game_ids": [game_id]}


def test_browse_file_uses_linux_fallback_order(monkeypatch, tmp_path):
    api = Api()
    selected_file = tmp_path / "game.exe"
    selected_file.write_text("demo")
    calls = []

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(
        api,
        "_build_linux_browse_backends",
        lambda *_args, **_kwargs: [
            {"name": "portal", "command": ["portal"], "env": {"GTK_USE_PORTAL": "1"}},
            {"name": "zenity", "command": ["zenity"], "env": {}},
        ],
    )

    def fake_run_picker(command, env=None):
        calls.append((tuple(command), dict(env or {})))
        if command[0] == "portal":
            return {"success": False, "cancelled": False, "error": "portal unavailable"}
        return {"success": True, "cancelled": False, "path": str(selected_file)}

    monkeypatch.setattr(api, "_run_picker_command", fake_run_picker)
    monkeypatch.setattr(api, "_browse_qt_dialog", lambda *_args, **_kwargs: "")

    result = api.browse_file()

    assert result == str(selected_file)
    assert [command[0] for command, _env in calls] == ["portal", "zenity"]


def test_browse_file_falls_back_after_portal_error_like_cancel(monkeypatch, tmp_path):
    api = Api()
    selected_file = tmp_path / "game.exe"
    selected_file.write_text("demo")
    calls = []

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(
        api,
        "_build_linux_browse_backends",
        lambda *_args, **_kwargs: [
            {
                "name": "portal",
                "command": ["portal"],
                "env": {"GTK_USE_PORTAL": "1"},
                "continue_on_cancel_error": True,
                "cancel_error_markers": ("failed to talk to portal",),
            },
            {"name": "zenity", "command": ["zenity"], "env": {}},
        ],
    )

    def fake_run_picker(command, env=None):
        calls.append((tuple(command), dict(env or {})))
        if command[0] == "portal":
            return {
                "success": False,
                "cancelled": True,
                "error": "Failed to talk to portal",
                "stderr": "Failed to talk to portal",
                "returncode": 1,
            }
        return {
            "success": True,
            "cancelled": False,
            "path": str(selected_file),
            "stderr": "",
            "returncode": 0,
        }

    monkeypatch.setattr(api, "_run_picker_command", fake_run_picker)
    monkeypatch.setattr(api, "_browse_qt_dialog", lambda *_args, **_kwargs: "")

    result = api.browse_file()

    assert result == str(selected_file)
    assert [command[0] for command, _env in calls] == ["portal", "zenity"]


@pytest.mark.parametrize("stdout", ["", "\n", "   \n"])
def test_run_picker_command_empty_stdout_is_cancel_not_crash(monkeypatch, stdout):
    import subprocess

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(["zenity"], 0, stdout, ""),
    )

    result = Api()._run_picker_command(["zenity"])

    assert result["success"] is False
    assert result["cancelled"] is True


def test_browse_file_stops_on_user_cancel_even_with_portal_stderr(monkeypatch):
    api = Api()
    calls = []

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(
        api,
        "_build_linux_browse_backends",
        lambda *_args, **_kwargs: [
            {
                "name": "portal",
                "command": ["portal"],
                "env": {"GTK_USE_PORTAL": "1"},
                "continue_on_cancel_error": True,
                "cancel_error_markers": ("failed to talk to portal",),
            },
            {"name": "zenity", "command": ["zenity"], "env": {}},
        ],
    )

    def fake_run_picker(command, env=None):
        calls.append((tuple(command), dict(env or {})))
        return {
            "success": False,
            "cancelled": True,
            "error": "Dialog cancelled",
            "stderr": "GtkDialog mapped without transient parent",
            "returncode": 1,
        }

    monkeypatch.setattr(api, "_run_picker_command", fake_run_picker)
    monkeypatch.setattr(
        api,
        "_browse_qt_dialog",
        lambda *_args, **_kwargs: "/tmp/should-not-open",
    )

    result = api.browse_file()

    assert result == ""
    assert [command[0] for command, _env in calls] == ["portal"]


def test_build_linux_browse_backends_skips_portal_when_unavailable(monkeypatch):
    api = Api()

    def fake_which(command):
        mapping = {
            "zenity": "/usr/bin/zenity",
            "kdialog": "/usr/bin/kdialog",
        }
        return mapping.get(command)

    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr(api, "_desktop_portal_available", lambda _env: False)
    monkeypatch.setattr(api, "_build_host_open_env", lambda: {})
    monkeypatch.setattr(api, "_coerce_browse_directory", lambda _path: "/home/tester")

    backends = api._build_linux_browse_backends("file", "")

    assert [backend["name"] for backend in backends] == ["zenity", "kdialog"]


def test_build_linux_browse_backends_drop_bundled_qt_paths(monkeypatch, tmp_path):
    api = Api()
    bundle = tmp_path / "_internal"
    plugins = bundle / "PyQt6" / "Qt6" / "plugins"
    plugins.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("QT_PLUGIN_PATH", str(plugins))
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("WLIB_OWNED_ENV", "QT_QPA_PLATFORM")
    monkeypatch.setattr(
        "shutil.which",
        lambda command: "/usr/bin/kdialog" if command == "kdialog" else None,
    )
    monkeypatch.setattr(api, "_coerce_browse_directory", lambda _path: "/home/tester")

    backends = api._build_linux_browse_backends("file", "")

    assert [backend["name"] for backend in backends] == ["kdialog"]
    env = backends[0]["env"]
    assert "QT_PLUGIN_PATH" not in env
    assert "QT_QPA_PLATFORM" not in env
    assert "WLIB_OWNED_ENV" not in env


def test_build_linux_browse_backends_uses_custom_file_filters(monkeypatch):
    api = Api()

    def fake_which(command):
        mapping = {
            "zenity": "/usr/bin/zenity",
            "kdialog": "/usr/bin/kdialog",
        }
        return mapping.get(command)

    monkeypatch.setattr("shutil.which", fake_which)
    monkeypatch.setattr(api, "_desktop_portal_available", lambda _env: False)
    monkeypatch.setattr(api, "_build_host_open_env", lambda: {})
    monkeypatch.setattr(api, "_coerce_browse_directory", lambda _path: "/home/tester")

    backends = api._build_linux_browse_backends(
        "file", "", file_types=("Runner Binaries (*)",)
    )

    assert backends[0]["command"][-1] == "--file-filter=Runner Binaries | *"
    assert backends[1]["command"][-1] == "Runner Binaries (*)"


def test_browse_directory_returns_empty_string_when_linux_picker_cancelled(monkeypatch):
    api = Api()
    qt_calls = []

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(
        api,
        "_build_linux_browse_backends",
        lambda *_args, **_kwargs: [
            {"name": "portal", "command": ["portal"], "env": {}}
        ],
    )
    monkeypatch.setattr(
        api,
        "_run_picker_command",
        lambda *_args, **_kwargs: {
            "success": False,
            "cancelled": True,
            "error": "Picker cancelled",
        },
    )
    monkeypatch.setattr(
        api,
        "_browse_qt_dialog",
        lambda *_args, **_kwargs: qt_calls.append(True) or "/tmp/should-not-open",
    )

    result = api.browse_directory()

    assert result == ""
    assert qt_calls == []


def test_qt_browse_filters_pass_pywebview_validation(monkeypatch):
    """pywebview parses every filter it is handed; a label or pattern it cannot
    parse raises out of the bridge instead of opening the dialog."""
    parse_file_type = pytest.importorskip("webview.util").parse_file_type
    api = Api()
    recorded: list[tuple[str, ...]] = []

    monkeypatch.setattr("sys.platform", "win32")

    def fake_browse_qt_dialog(dialog_kind, directory="", file_types=()):
        _ = (dialog_kind, directory)
        recorded.append(tuple(file_types))
        return ""

    monkeypatch.setattr(api, "_browse_qt_dialog", fake_browse_qt_dialog)

    api.browse_urm_file()
    for source in ("f95checker", "atlas", "xlibrary", "f69"):
        api.browse_external_library_file(source)
    api.browse_file()
    api.browse_runner_file()
    api.browse_backup_file()
    api.browse_archive_file()
    api.browse_archive_file("", True)

    assert recorded
    for file_types in recorded:
        for file_type in file_types:
            parse_file_type(file_type)


def test_open_dev_tools_tolerates_backends_without_toggle_inspect():
    """pywebview 6 has no Window.toggle_inspect; the bridge must not raise."""
    api = Api()

    class _WindowWithoutInspect:
        pass

    class _WindowWithInspect:
        def __init__(self) -> None:
            self.calls = 0

        def toggle_inspect(self) -> None:
            self.calls += 1

    api.window = cast(object, _WindowWithoutInspect())
    assert api.open_dev_tools() is None

    window_with_inspect = _WindowWithInspect()
    api.window = cast(object, window_with_inspect)
    assert api.open_dev_tools() is None
    assert window_with_inspect.calls == 1


def test_get_urm_status_reports_database_error(monkeypatch, tmp_path):
    import sqlite3

    api = Api()
    broken_db = tmp_path / "broken.db"
    broken_db.write_bytes(b"not a database at all")

    def broken_connection():
        return cast(object, sqlite3.connect(str(broken_db)))

    monkeypatch.setattr("core.database.get_connection", broken_connection)

    assert api.get_urm_status(1) == {
        "success": False,
        "error": "file is not a database",
    }
    assert api.set_urm_installed(1, False)["success"] is False


def test_browse_runner_file_uses_runner_filter_on_linux(monkeypatch):
    api = Api()
    recorded: dict[str, object] = {}

    monkeypatch.setattr("sys.platform", "linux")

    def fake_browse_linux_dialog(dialog_kind, directory="", file_types=()):
        recorded["dialog_kind"] = dialog_kind
        recorded["directory"] = directory
        recorded["file_types"] = file_types
        return "/tmp/proton"

    monkeypatch.setattr(api, "_browse_linux_dialog", fake_browse_linux_dialog)

    result = api.browse_runner_file("/tmp")

    assert result == "/tmp/proton"
    assert recorded == {
        "dialog_kind": "file",
        "directory": "/tmp",
        "file_types": ("Runner Binaries (*)",),
    }


def test_open_folder_uses_host_env_outside_appimage_runtime(monkeypatch, tmp_path):
    api = Api()
    target_dir = tmp_path / "folder"
    target_dir.mkdir()

    popen_mock = MagicMock()
    popen_mock.return_value.poll.return_value = 0
    monkeypatch.setenv("APPIMAGE", "/tmp/wLib.AppImage")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_wLib")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_wLib/usr/bin/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib:/lib")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, path=None: "/usr/bin/xdg-open" if cmd == "xdg-open" else None,
    )
    monkeypatch.setattr("subprocess.Popen", popen_mock)

    result = api.open_folder(str(target_dir))

    assert result["success"] is True
    popen_mock.assert_called_once()
    args, kwargs = popen_mock.call_args
    assert args[0] == ["/usr/bin/xdg-open", str(target_dir)]
    assert kwargs["env"]["LD_LIBRARY_PATH"] == "/usr/lib:/lib"
    assert kwargs["env"]["DISPLAY"] == ":0"
    assert kwargs["env"]["WAYLAND_DISPLAY"] == "wayland-0"
    assert "APPIMAGE" not in kwargs["env"]
    assert "APPDIR" not in kwargs["env"]
    assert kwargs["start_new_session"] is True


def test_open_in_browser_uses_host_env_outside_appimage_runtime(monkeypatch):
    api = Api()
    popen_mock = MagicMock()
    popen_mock.return_value.poll.return_value = 0

    monkeypatch.setenv("APPIMAGE", "/tmp/wLib.AppImage")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_wLib")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_wLib/usr/bin/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib:/lib")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, path=None: "/usr/bin/xdg-open" if cmd == "xdg-open" else None,
    )
    monkeypatch.setattr("subprocess.Popen", popen_mock)

    result = api.open_in_browser("https://example.com")

    assert result["success"] is True
    popen_mock.assert_called_once()
    args, kwargs = popen_mock.call_args
    assert args[0] == ["/usr/bin/xdg-open", "https://example.com"]
    assert kwargs["env"]["LD_LIBRARY_PATH"] == "/usr/lib:/lib"
    assert kwargs["env"]["DISPLAY"] == ":0"
    assert kwargs["env"]["WAYLAND_DISPLAY"] == "wayland-0"
    assert "APPIMAGE" not in kwargs["env"]
    assert "APPDIR" not in kwargs["env"]
    assert kwargs["start_new_session"] is True


def test_open_in_browser_returns_error_when_no_opener_found(monkeypatch):
    api = Api()

    monkeypatch.setattr("shutil.which", lambda _cmd, path=None: None)

    result = api.open_in_browser("https://example.com")

    assert result == {"success": False, "error": "No browser opener found"}


@pytest.mark.parametrize(
    "url",
    [
        r"C:\Users\Public\evil.exe",
        r"\\attacker\share\evil.exe",
        "/usr/bin/xterm",
        "file:///C:/evil.exe",
        "javascript:alert(1)",
    ],
)
def test_open_in_browser_rejects_non_web_urls(monkeypatch, url):
    api = Api()
    opener = MagicMock()
    monkeypatch.setattr(api, "_open_with_system_handler", opener)

    result = api.open_in_browser(url)

    assert result["success"] is False
    opener.assert_not_called()


def test_open_in_browser_returns_launch_error(monkeypatch):
    api = Api()

    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, path=None: "/usr/bin/xdg-open" if cmd == "xdg-open" else None,
    )

    def raise_popen(*_args, **_kwargs):
        raise OSError("launch failed")

    monkeypatch.setattr("subprocess.Popen", raise_popen)

    result = api.open_in_browser("https://example.com")

    assert result["success"] is False
    assert "launch failed" in result.get("error", "")


def test_open_in_browser_reports_opener_that_exits_with_error(monkeypatch):
    import core.host_platform as host_platform

    api = Api()
    popen_mock = MagicMock()
    popen_mock.return_value.poll.return_value = 4
    monkeypatch.setattr(host_platform, "OPENER_START_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, path=None: "/usr/bin/xdg-open" if cmd == "xdg-open" else None,
    )
    monkeypatch.setattr("subprocess.Popen", popen_mock)

    result = api.open_in_browser("https://example.com")

    assert result == {"success": False, "error": "xdg-open exited with code 4"}


def test_open_extension_folder_uses_host_env_outside_appimage_runtime(
    monkeypatch, tmp_path
):
    api = Api()
    popen_mock = MagicMock()
    popen_mock.return_value.poll.return_value = 0
    persistent_dir = tmp_path / "extension"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    monkeypatch.setenv("APPIMAGE", "/tmp/wLib.AppImage")
    monkeypatch.setenv("APPDIR", "/tmp/.mount_wLib")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_wLib/usr/bin/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib:/lib")
    monkeypatch.setattr(
        "shutil.which",
        lambda cmd, path=None: "/usr/bin/xdg-open" if cmd == "xdg-open" else None,
    )
    monkeypatch.setattr("subprocess.Popen", popen_mock)
    result = api.open_extension_folder()

    assert result["success"] is True
    chrome_manifest_path = persistent_dir / "chrome" / "manifest.json"
    firefox_xpi_path = persistent_dir / "firefox" / "wLib.xpi"

    assert chrome_manifest_path.is_file()
    assert firefox_xpi_path.is_file()

    chrome_manifest = json.loads(chrome_manifest_path.read_text())
    assert chrome_manifest["background"]["service_worker"] == "background.js"
    assert "scripts" not in chrome_manifest["background"]

    with zipfile.ZipFile(firefox_xpi_path) as firefox_xpi:
        firefox_manifest = json.loads(firefox_xpi.read("manifest.json").decode("utf-8"))

    assert firefox_manifest["background"]["service_worker"] == "background.js"
    assert firefox_manifest["background"]["scripts"] == ["background.js"]

    popen_mock.assert_called_once()
    args, kwargs = popen_mock.call_args
    assert args[0] == ["/usr/bin/xdg-open", str(persistent_dir)]
    assert kwargs["env"]["LD_LIBRARY_PATH"] == "/usr/lib:/lib"
    assert "APPIMAGE" not in kwargs["env"]
    assert "APPDIR" not in kwargs["env"]


def test_sync_extension_files_replaces_outdated_install(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    firefox_dir.mkdir(parents=True)
    (chrome_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": "1.0.1",
                "background": {
                    "service_worker": "background.js",
                },
            }
        )
    )
    (chrome_dir / "content.js").write_text("old-content")
    (firefox_dir / "wLib.xpi").write_text("outdated")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True

    chrome_manifest = json.loads((chrome_dir / "manifest.json").read_text())
    chrome_content = (chrome_dir / "content.js").read_text()

    assert chrome_manifest["version"] == _bundled_extension_version()
    assert "scripts" not in chrome_manifest["background"]
    assert "https://f95zone.to/*" in chrome_manifest["content_scripts"][0]["matches"]
    assert "checkGameInWLib" in chrome_content
    page_marks = (chrome_dir / "page-marks.js").read_text(encoding="utf-8")
    assert "resource-tile_thumb" in page_marks
    assert "wlib-library-badge" in page_marks
    assert (chrome_dir / "page-settings.js").is_file()
    assert (firefox_dir / "wLib.xpi").is_file()


def test_sync_extension_files_repairs_a_corrupt_installed_manifest(
    monkeypatch, tmp_path
):
    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    firefox_dir.mkdir(parents=True)
    # A truncated or hand-edited manifest must read as a missing version so
    # the folder is recopied instead of every later sync failing.
    (chrome_dir / "manifest.json").write_text(
        '{"manifest_version": 3, "version": "1.0.1"'
    )
    (chrome_dir / "content.js").write_text("old-content")
    (firefox_dir / "wLib.xpi").write_text("outdated")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    chrome_manifest = json.loads((chrome_dir / "manifest.json").read_text())
    assert chrome_manifest["version"] == _bundled_extension_version()
    assert "checkGameInWLib" in (chrome_dir / "content.js").read_text()
    assert (firefox_dir / "wLib.xpi").is_file()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need Linux in this test")
def test_sync_extension_files_replaces_symlinked_live_folder(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    outside = tmp_path / "linked-extension"
    outside.mkdir()
    (outside / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": "0.0.1",
                "background": {"service_worker": "background.js"},
            }
        )
    )
    (outside / "keep.txt").write_text("keep")
    persistent_dir.mkdir()
    chrome_dir = persistent_dir / "chrome"
    try:
        chrome_dir.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need privileges")
    _redirect_extension_dir(monkeypatch, persistent_dir)

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert not chrome_dir.is_symlink()
    manifest = json.loads((chrome_dir / "manifest.json").read_text())
    assert manifest["version"] == _bundled_extension_version()
    # The link target is not part of the sync and must stay untouched.
    assert (outside / "keep.txt").read_text() == "keep"
    assert json.loads((outside / "manifest.json").read_text())["version"] == "0.0.1"
    assert not (persistent_dir / "chrome.old").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need Linux in this test")
def test_sync_extension_files_removes_symlinked_staging_folder(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    outside = tmp_path / "linked-extension"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    persistent_dir.mkdir()
    staging = persistent_dir / "chrome.new"
    try:
        staging.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need privileges")
    _redirect_extension_dir(monkeypatch, persistent_dir)

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert not os.path.lexists(staging)
    assert (outside / "keep.txt").read_text() == "keep"
    assert (persistent_dir / "chrome" / "manifest.json").is_file()


def test_sync_extension_files_removes_leftover_staging_when_up_to_date(
    monkeypatch, tmp_path
):
    api = Api()
    persistent_dir = tmp_path / "extension"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    first = api.sync_extension_files()
    assert first["success"] is True

    leftover = persistent_dir / "chrome.old"
    leftover.mkdir()
    (leftover / "stale.txt").write_text("stale")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is False
    assert not leftover.exists()


def test_sync_extension_files_copies_bundled_signed_firefox_xpi(monkeypatch, tmp_path):
    api = Api()
    bundled_dir = tmp_path / "bundled-extension"
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    signed_xpi = b"signed-firefox-xpi"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    bundled_dir.mkdir()
    (bundled_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "wLib",
                "version": "2.0.0",
                "background": {
                    "service_worker": "background.js",
                    "scripts": ["background.js"],
                    "type": "module",
                },
            }
        )
    )
    (bundled_dir / "background.js").write_text("")
    (bundled_dir / "content.js").write_text("signed-bundle-content")
    (bundled_dir / "firefox").mkdir()
    (bundled_dir / "firefox" / "wLib.xpi").write_bytes(signed_xpi)

    monkeypatch.setattr(api, "_get_bundled_extension_dir", lambda: str(bundled_dir))
    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert (firefox_dir / "wLib.xpi").read_bytes() == signed_xpi
    assert not (chrome_dir / "firefox").exists()

    chrome_manifest = json.loads((chrome_dir / "manifest.json").read_text())
    assert "scripts" not in chrome_manifest["background"]


def test_sync_extension_files_replaces_changed_bundled_signed_firefox_xpi(
    monkeypatch, tmp_path
):
    api = Api()
    bundled_dir = tmp_path / "bundled-extension"
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    bundled_dir.mkdir()
    (bundled_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "wLib",
                "version": "2.0.0",
                "background": {
                    "service_worker": "background.js",
                    "scripts": ["background.js"],
                    "type": "module",
                },
            }
        )
    )
    (bundled_dir / "background.js").write_text("")
    (bundled_dir / "content.js").write_text("updated-signed-bundle-content")
    (bundled_dir / "firefox").mkdir()
    (bundled_dir / "firefox" / "wLib.xpi").write_bytes(b"new-signed-xpi")

    chrome_dir.mkdir(parents=True)
    firefox_dir.mkdir(parents=True)
    (chrome_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": "2.0.0",
                "background": {
                    "service_worker": "background.js",
                },
            }
        )
    )
    (chrome_dir / "content.js").write_text("old-content")
    (firefox_dir / "wLib.xpi").write_bytes(b"old-xpi")

    monkeypatch.setattr(api, "_get_bundled_extension_dir", lambda: str(bundled_dir))
    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert result.get("reason") == "signed-firefox-xpi-changed"
    assert (firefox_dir / "wLib.xpi").read_bytes() == b"new-signed-xpi"
    assert (chrome_dir / "content.js").read_text() == "updated-signed-bundle-content"


def test_sync_extension_files_generates_unsigned_firefox_fallback(
    monkeypatch, tmp_path
):
    api = Api()
    bundled_dir = tmp_path / "bundled-extension"
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    bundled_dir.mkdir()
    (bundled_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "name": "wLib",
                "version": "2.0.0",
                "background": {
                    "service_worker": "background.js",
                    "scripts": ["background.js"],
                    "type": "module",
                },
            }
        )
    )
    (bundled_dir / "background.js").write_text("")
    (bundled_dir / "content.js").write_text("fallback-bundle-content")
    (bundled_dir / "firefox").mkdir()
    (bundled_dir / "firefox" / "ignored.txt").write_text("not packaged")

    monkeypatch.setattr(api, "_get_bundled_extension_dir", lambda: str(bundled_dir))
    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert not (chrome_dir / "firefox").exists()

    with zipfile.ZipFile(firefox_dir / "wLib.xpi") as firefox_xpi:
        xpi_names = set(firefox_xpi.namelist())
        firefox_manifest = json.loads(firefox_xpi.read("manifest.json").decode())

    assert "manifest.json" in xpi_names
    assert "firefox/ignored.txt" not in xpi_names
    assert firefox_manifest["background"]["scripts"] == ["background.js"]


def test_sync_extension_files_skips_copy_when_versions_match(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    firefox_dir = persistent_dir / "firefox"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    firefox_dir.mkdir(parents=True)
    (chrome_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": _bundled_extension_version(),
                "background": {
                    "service_worker": "background.js",
                },
            }
        )
    )
    sentinel = "kept-existing-files"
    (chrome_dir / "content.js").write_text(sentinel)
    (firefox_dir / "wLib.xpi").write_text("existing")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is False
    assert result.get("reason") == "up-to-date"
    assert result.get("installed_version") == _bundled_extension_version()
    assert (chrome_dir / "content.js").read_text() == sentinel


def test_sync_extension_files_staged_swap_leaves_complete_chrome(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    (chrome_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": "1.0.1",
                "background": {"service_worker": "background.js"},
            }
        )
    )
    (chrome_dir / "content.js").write_text("old-content")
    (persistent_dir / "firefox").mkdir(parents=True)
    (persistent_dir / "firefox" / "wLib.xpi").write_text("outdated")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert not (persistent_dir / "chrome.new").exists()
    assert not (persistent_dir / "chrome.old").exists()
    chrome_manifest = json.loads((chrome_dir / "manifest.json").read_text())
    assert chrome_manifest["version"] == result.get("installed_version")
    assert chrome_manifest["version"] != "1.0.1"
    assert "scripts" not in chrome_manifest["background"]
    assert (chrome_dir / "content.js").is_file()
    assert (chrome_dir / "background.js").is_file()


def test_sync_extension_files_cleans_leftover_staging_folders(monkeypatch, tmp_path):
    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    (chrome_dir / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_version": 3,
                "version": "1.0.1",
                "background": {"service_worker": "background.js"},
            }
        )
    )
    (persistent_dir / "firefox").mkdir(parents=True)
    (persistent_dir / "firefox" / "wLib.xpi").write_text("outdated")
    stale_new = persistent_dir / "chrome.new"
    stale_old = persistent_dir / "chrome.old"
    stale_new.mkdir()
    (stale_new / "partial.json").write_text("interrupted copy")
    stale_old.mkdir()
    (stale_old / "previous.json").write_text("interrupted swap")

    result = api.sync_extension_files()

    assert result["success"] is True
    assert result.get("updated") is True
    assert not stale_new.exists()
    assert not stale_old.exists()
    assert json.loads((chrome_dir / "manifest.json").read_text())["version"] == (
        result.get("installed_version")
    )


def test_sync_extension_files_from_read_only_bundle(monkeypatch, tmp_path):
    import shutil
    import stat

    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    # Mimic the Nix store: every bundled file 0444, every folder 0555.
    bundled_dir = tmp_path / "bundled"
    _ = shutil.copytree(api._get_bundled_extension_dir(), bundled_dir)
    for root, _dirs, files in os.walk(bundled_dir, topdown=False):
        for name in files:
            os.utime(os.path.join(root, name), (0, 0))
            os.chmod(os.path.join(root, name), 0o444)
        os.chmod(root, 0o555)
    monkeypatch.setattr(api, "_get_bundled_extension_dir", lambda: str(bundled_dir))

    # A staging folder that an earlier read-only copy left behind.
    stale_new = persistent_dir / "chrome.new"
    stale_new.mkdir(parents=True)
    (stale_new / "manifest.json").write_text("{}")
    os.chmod(stale_new / "manifest.json", 0o444)
    os.chmod(stale_new, 0o555)

    try:
        result = api.sync_extension_files()

        assert result["success"] is True
        assert result.get("updated") is True
        assert not stale_new.exists()
        assert os.stat(chrome_dir).st_mode & stat.S_IWUSR
        assert os.stat(chrome_dir / "manifest.json").st_mode & stat.S_IWUSR
        chrome_manifest = json.loads((chrome_dir / "manifest.json").read_text())
        assert "scripts" not in chrome_manifest["background"]
        assert (persistent_dir / "firefox" / "wLib.xpi").is_file()
    finally:
        for root, _dirs, _files in os.walk(bundled_dir):
            os.chmod(root, 0o755)


def test_sync_extension_files_copy_failure_keeps_old_chrome(monkeypatch, tmp_path):
    import shutil

    api = Api()
    persistent_dir = tmp_path / "extension"
    chrome_dir = persistent_dir / "chrome"
    _redirect_extension_dir(monkeypatch, persistent_dir)

    chrome_dir.mkdir(parents=True)
    old_manifest = {
        "manifest_version": 3,
        "version": "1.0.1",
        "background": {"service_worker": "background.js"},
    }
    (chrome_dir / "manifest.json").write_text(json.dumps(old_manifest))
    (chrome_dir / "content.js").write_text("old-content")
    (persistent_dir / "firefox").mkdir(parents=True)
    (persistent_dir / "firefox" / "wLib.xpi").write_text("outdated")

    def fail_copytree(*_args, **_kwargs):
        raise OSError("copy failed")

    monkeypatch.setattr(shutil, "copytree", fail_copytree)

    result = api.sync_extension_files()

    assert result["success"] is False
    assert json.loads((chrome_dir / "manifest.json").read_text()) == old_manifest
    assert (chrome_dir / "content.js").read_text() == "old-content"


def test_startup_extension_sync_status_defaults_and_updates():
    api = Api()

    initial = api.get_startup_extension_sync_status()
    assert initial["success"] is True
    assert initial.get("updated") is False

    api.set_startup_extension_sync_status(
        {
            "success": True,
            "updated": True,
            "installed_version": "1.0.5",
            "bundled_version": "1.0.5",
            "reason": "version-changed",
        }
    )

    updated = api.get_startup_extension_sync_status()
    assert updated.get("updated") is True
    assert updated.get("installed_version") == "1.0.5"
    assert updated.get("reason") == "version-changed"


def test_get_extension_service_status_reports_reachable(monkeypatch):
    api = Api()
    captured = {}

    class FakeResponse:
        status = 200

        def read(self):
            return b'{"exists": false}'

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class FakeOpener:
        def open(self, request, timeout=0):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            captured["origin"] = request.headers.get("Origin")
            return FakeResponse()

    def fake_build_opener(*handlers):
        captured["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr("urllib.request.build_opener", fake_build_opener)

    result = api.get_extension_service_status()

    assert result["success"] is True
    assert result["reachable"] is True
    assert result.get("bridge", {}).get("connected") is False
    assert captured["url"] == "http://127.0.0.1:8183/api/check?url=__ping__"
    assert captured["timeout"] == 2
    assert captured["origin"] is None
    # A loopback probe must not use a configured HTTP proxy.
    assert len(captured["handlers"]) == 1
    assert isinstance(captured["handlers"][0], urllib.request.ProxyHandler)
    assert captured["handlers"][0].proxies == {}


def test_get_extension_service_status_reports_unreachable(monkeypatch):
    api = Api()

    class FailingOpener:
        def open(self, _request, timeout=0):
            raise URLError("connection refused")

    monkeypatch.setattr(
        "urllib.request.build_opener", lambda *_handlers: FailingOpener()
    )

    result = api.get_extension_service_status()

    assert result["success"] is True
    assert result["reachable"] is False
    assert "connection refused" in str(result.get("error", ""))


def test_resolve_runtime_install_target_prefers_proton_pfx(tmp_path):
    api = Api()
    base_prefix = tmp_path / "compat-prefix"
    pfx_path = base_prefix / "pfx"
    pfx_path.mkdir(parents=True)

    target = api._resolve_runtime_install_target(
        str(base_prefix), "/tmp/GE-Proton/proton"
    )

    assert target["base_prefix"] == str(base_prefix)
    assert target["resolved_prefix"] == str(pfx_path)
    assert target["is_proton"] is True


def test_resolve_runtime_install_target_empty_overrides_use_global_settings(tmp_path):
    api = Api()
    global_prefix = tmp_path / "global-prefix"
    (global_prefix / "drive_c").mkdir(parents=True)
    update_setting("wine_prefix_path", str(global_prefix))
    update_setting("proton_path", "/tmp/GE-Proton/proton")

    # The game modal sends "" when the game has no per-game prefix/Proton.
    target = api._resolve_runtime_install_target("", "")

    assert target["is_proton"] is True
    assert target["base_prefix"] == str(global_prefix)
    assert target["resolved_prefix"] == str(global_prefix / "proton_compat" / "pfx")


@pytest.mark.skipif(os.name == "nt", reason="sandboxed prefixes are Linux-only")
def test_prefix_tools_refuse_a_sandboxed_game(tmp_path):
    # The sandboxed game can write to its prefix, so host-side tools must not
    # run in it.
    from core.database import add_game, update_game

    api = Api()
    update_setting("wine_prefix_path", str(tmp_path / "global-prefix"))
    update_setting("proton_path", "")
    sandboxed = add_game("Boxed", "/games/boxed.exe")
    plain = add_game("Plain", "/games/plain.exe")
    assert sandboxed is not None and plain is not None
    update_game(sandboxed, {"sandbox_enabled": 1})

    with pytest.raises(ValueError, match="sandboxed"):
        api._resolve_runtime_install_target("", "", sandboxed)
    with pytest.raises(ValueError, match="sandboxed"):
        api._resolve_runtime_install_target(str(tmp_path / "custom"), "", sandboxed)
    shared = api._resolve_runtime_install_target("", "", plain)
    assert shared["base_prefix"] == str(tmp_path / "global-prefix")

    tool = api.open_wine_prefix_tool("winecfg", "", "", sandboxed)
    assert tool["success"] is False
    assert "sandboxed" in str(tool["error"])
    rtp = api.install_rpgmaker_rtp("", "", sandboxed)
    assert rtp["success"] is False
    assert "sandboxed" in str(rtp["error"])


def test_get_install_status_derives_from_requested_prefix(tmp_path, monkeypatch):
    # An empty runner means system Wine when it is installed.
    monkeypatch.setattr("core.umu.host_which", lambda name: "/usr/bin/wine")
    api = Api()
    resolved_prefix = tmp_path / "prefix"

    required_paths = [
        resolved_prefix / "drive_c" / "windows" / "Fonts" / "arial.ttf",
        resolved_prefix / "drive_c" / "windows" / "system32" / "d3dcompiler_47.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "msvcr120.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "vcruntime140.dll",
        resolved_prefix
        / "drive_c"
        / "windows"
        / "Microsoft.NET"
        / "Framework"
        / "v4.0.30319",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS301.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS202E.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS104E.dll",
        resolved_prefix
        / "drive_c"
        / "Program Files"
        / "Common Files"
        / "ASCII"
        / "RPG2003",
    ]

    for path in required_paths:
        if path.suffix:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("installed")
        else:
            path.mkdir(parents=True, exist_ok=True)

    status = api.get_install_status(str(resolved_prefix), "")

    assert status["dlls_installed"] is True
    assert status["rtps_installed"] is True


def test_get_install_status_requires_all_rtp_sentinels(tmp_path, monkeypatch):
    # An empty runner means system Wine when it is installed.
    monkeypatch.setattr("core.umu.host_which", lambda name: "/usr/bin/wine")
    api = Api()
    resolved_prefix = tmp_path / "prefix"
    partial_rtp_paths = [
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS301.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS202E.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS104E.dll",
    ]

    for path in partial_rtp_paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("installed")

    partial_status = api.get_install_status(str(resolved_prefix), "")
    assert partial_status["rtps_installed"] is False

    final_path = (
        resolved_prefix
        / "drive_c"
        / "Program Files"
        / "Common Files"
        / "ASCII"
        / "RPG2003"
    )
    final_path.mkdir(parents=True, exist_ok=True)

    full_status = api.get_install_status(str(resolved_prefix), "")
    assert full_status["rtps_installed"] is True


def test_get_install_status_detects_rpgmaker_2003_in_user_appdata(
    tmp_path, monkeypatch
):
    # An empty runner means system Wine when it is installed.
    monkeypatch.setattr("core.umu.host_which", lambda name: "/usr/bin/wine")
    api = Api()
    resolved_prefix = tmp_path / "prefix"
    required_paths = [
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS301.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS202E.dll",
        resolved_prefix / "drive_c" / "windows" / "system32" / "RGSS104E.dll",
        resolved_prefix
        / "drive_c"
        / "users"
        / "steamuser"
        / "AppData"
        / "Roaming"
        / "KADOKAWA"
        / "Common"
        / "RPG Maker 2003 RTP",
    ]

    for path in required_paths:
        if path.suffix:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("installed")
        else:
            path.mkdir(parents=True, exist_ok=True)

    status = api.get_install_status(str(resolved_prefix), "")

    assert status["rtps_installed"] is True


def test_install_rpgmaker_dependencies_fails_fast_without_winetricks(monkeypatch):
    api = Api()

    monkeypatch.setattr(
        "shutil.which",
        lambda command: None if command == "winetricks" else "/usr/bin/wine",
    )

    result = api.install_rpgmaker_dependencies("/tmp/prefix", "")

    assert result["success"] is False
    assert "Winetricks is not installed" in str(result["error"])


@pytest.mark.parametrize("installer", ["dependencies", "rtp"])
def test_prefix_installers_report_an_unpreparable_prefix(monkeypatch, installer):
    api = Api()

    monkeypatch.setattr("shutil.which", lambda command: f"/usr/bin/{command}")

    def fail(*_args, **_kwargs):
        raise OSError("read-only prefix")

    monkeypatch.setattr(api, "_build_runtime_install_env", fail)
    install = (
        api.install_rpgmaker_dependencies
        if installer == "dependencies"
        else api.install_rpgmaker_rtp
    )

    result = install("/prefix", "")

    assert result["success"] is False
    assert "read-only prefix" in str(result["error"])


def test_install_rpgmaker_dependencies_reports_background_failure(
    monkeypatch, tmp_path
):
    api = Api()
    prefix_path = tmp_path / "prefix"

    class FakeThread:
        def __init__(self, target=None, daemon=None):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(
        "shutil.which",
        lambda command: (
            "/usr/bin/winetricks" if command == "winetricks" else "/usr/bin/wine"
        ),
    )
    monkeypatch.setattr("threading.Thread", FakeThread)
    patch_api_name(monkeypatch, "run_host_job", lambda *_args, **_kwargs: 1)

    result = api.install_rpgmaker_dependencies(str(prefix_path), "")
    status = api.get_install_status(str(prefix_path), "")
    deps_status = cast(dict[str, object], status["deps"])

    assert result["success"] is True
    assert deps_status["running"] is False
    assert "corefonts" in str(deps_status["error"])
    assert status["dlls_installed"] is False


def test_get_install_status_keeps_progress_shape_on_unsupported_hosts(monkeypatch):
    """Browsers/frontends type `deps`/`rtps` as full progress payloads."""
    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: False)

    status = api.get_install_status("", "")

    assert status["success"] is False
    assert status["code"] == "unsupported_platform"
    for key in ("deps", "rtps"):
        progress = cast(dict[str, object], status[key])
        assert progress == {
            "running": False,
            "done": 0,
            "total": 0,
            "current": "",
            "error": "",
            "cancelling": False,
            "cancelled": False,
            "prefix_changed": False,
            "prefix": "",
        }
    assert status["dlls_installed"] is False
    assert status["rtps_installed"] is False


def test_installs_refuse_to_run_in_parallel(monkeypatch, tmp_path):
    api = Api()
    prefix_path = str(tmp_path / "prefix")
    thread = MagicMock()  # never starts, so the first install stays "running"
    monkeypatch.setattr("shutil.which", lambda command: f"/usr/bin/{command}")
    monkeypatch.setattr("threading.Thread", thread)

    assert api.install_rpgmaker_dependencies(prefix_path, "")["success"] is True
    for install in (api.install_rpgmaker_dependencies, api.install_rpgmaker_rtp):
        result = install(prefix_path, "")
        assert result["success"] is False
        assert "already running" in str(result["error"])
    thread.assert_called_once()


def test_open_url_with_targeted_tls_fallback_retries_komodo_with_intermediate(
    monkeypatch,
):
    api = Api()
    created_contexts: list[object] = []
    used_contexts: list[object] = []

    class FakeContext:
        def __init__(self):
            self.loaded_cadata: list[str] = []

        def load_verify_locations(self, cafile=None, capath=None, cadata=None):
            if cadata:
                self.loaded_cadata.append(str(cadata))

    def fake_create_default_context(*_args, **_kwargs):
        context = FakeContext()
        created_contexts.append(context)
        return context

    def fake_urlopen(request, context=None, timeout=0):
        used_contexts.append(context)
        if len(used_contexts) == 1:
            raise URLError(ssl.SSLCertVerificationError("certificate verify failed"))
        return {"ok": True, "request": request, "timeout": timeout}

    monkeypatch.setattr("ssl.create_default_context", fake_create_default_context)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    result = cast(
        dict[str, object],
        cast(
            object,
            api._open_url_with_targeted_tls_fallback(
                "https://dl.komodo.jp/rpgmakerweb/run-time-packages/RPGVXAce_RTP.zip",
                timeout=15,
            ),
        ),
    )

    assert result["ok"] is True
    assert len(created_contexts) == 2
    assert cast(FakeContext, created_contexts[0]).loaded_cadata == []
    assert cast(FakeContext, created_contexts[1]).loaded_cadata
    assert (
        "BEGIN CERTIFICATE" in cast(FakeContext, created_contexts[1]).loaded_cadata[0]
    )


def test_install_rpgmaker_rtp_reports_manual_guidance_when_tls_fallback_fails(
    monkeypatch, tmp_path, in_language
):
    api = Api()
    prefix_path = tmp_path / "prefix"
    rtp_dir = tmp_path / "rtp-cache"

    class FakeThread:
        def __init__(self, target=None, daemon=None):
            self._target = target
            self.daemon = daemon

        def start(self):
            if self._target is not None:
                self._target()

    monkeypatch.setattr(
        "shutil.which", lambda command: "/usr/bin/wine" if command == "wine" else None
    )
    monkeypatch.setattr("threading.Thread", FakeThread)
    monkeypatch.setattr(
        api,
        "_open_url_with_targeted_tls_fallback",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            URLError(ssl.SSLCertVerificationError("certificate verify failed"))
        ),
    )
    patch_api_name(monkeypatch, "get_rtp_dir", lambda: str(rtp_dir))

    result = api.install_rpgmaker_rtp(str(prefix_path), "")
    status = api.get_install_status(str(prefix_path), "")
    rtp_status = cast(dict[str, object], status["rtps"])
    error_text = str(rtp_status["error"])

    assert result["success"] is True
    assert "official RPG Maker file host" in error_text
    assert "https://www.rpgmakerweb.com/run-time-package" in error_text
    # The reason for each package is in the language of the page.
    translated = str(in_language()(rtp_status["error"]))
    assert translated.count(": ⟦") == error_text.count("official RPG Maker file host")


def test_install_rpgmaker_rtp_recovers_from_interrupted_download(monkeypatch, tmp_path):
    api = Api()
    rtp_dir = tmp_path / "rtp"
    rtp_dir.mkdir()
    # What an interrupted download used to leave behind, forever.
    (rtp_dir / "vxace_rtp.zip").write_bytes(b"")
    (rtp_dir / "VX_Ace").mkdir()  # half-extracted folder without the installer
    packages = api._get_rtp_packages()[:1]
    downloads: list[str] = []

    class RunInline:
        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            self._target()

    def fake_open(request, timeout=30):
        downloads.append(request.full_url)
        return io.BytesIO(_zip_bytes({"Setup.exe": b"MZ"}))

    patch_api_name(monkeypatch, "get_rtp_dir", lambda: str(rtp_dir))
    monkeypatch.setattr("threading.Thread", RunInline)
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/wine")
    patch_api_name(monkeypatch, "run_host_job", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(api, "_get_rtp_packages", lambda: packages)
    monkeypatch.setattr(api, "_open_url_with_targeted_tls_fallback", fake_open)

    _ = api.install_rpgmaker_rtp(str(tmp_path / "prefix"), "")  # drops the stale folder
    _ = api.install_rpgmaker_rtp(str(tmp_path / "prefix"), "")

    assert len(downloads) == 1
    assert zipfile.is_zipfile(rtp_dir / "vxace_rtp.zip")
    assert (rtp_dir / "VX_Ace" / "Setup.exe").is_file()
    assert not list(rtp_dir.glob("*.part"))


def test_install_rpgmaker_rtp_drops_a_failed_exe_download(monkeypatch, tmp_path):
    api = Api()
    rtp_dir = tmp_path / "rtp"
    rtp_dir.mkdir()
    # A truncated installer that a previous attempt left behind.
    (rtp_dir / "xp_rtp104e.exe").write_bytes(b"MZ")
    packages = [
        {
            "name": "XP",
            "url": "https://example.com/xp_rtp104e.exe",
            "filename": "xp_rtp104e.exe",
            "sentinels": ("drive_c/never-installed",),
        }
    ]

    class RunInline:
        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            self._target()

    patch_api_name(monkeypatch, "get_rtp_dir", lambda: str(rtp_dir))
    monkeypatch.setattr("threading.Thread", RunInline)
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/wine")
    patch_api_name(
        monkeypatch, "run_host_job", MagicMock(side_effect=RuntimeError("wine failed"))
    )
    monkeypatch.setattr(api, "_get_rtp_packages", lambda: packages)

    _ = api.install_rpgmaker_rtp(str(tmp_path / "prefix"), "")

    assert not (rtp_dir / "xp_rtp104e.exe").exists()
    status = api.get_install_status(str(tmp_path / "prefix"), "")
    assert "install failed" in str(cast(dict[str, object], status["rtps"])["error"])


def test_install_rpgmaker_rtp_clears_running_status_after_unexpected_error(
    monkeypatch, tmp_path
):
    api = Api()
    prefix_path = str(tmp_path / "prefix")

    class RunInline:
        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            try:
                self._target()
            except Exception:
                # A real background thread reports the exception, it does not
                # re-raise into install_rpgmaker_rtp's caller.
                pass

    monkeypatch.setattr("threading.Thread", RunInline)
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/wine")
    patch_api_name(
        monkeypatch,
        "get_rtp_dir",
        lambda: (_ for _ in ()).throw(OSError("read-only RTP folder")),
    )

    assert api.install_rpgmaker_rtp(prefix_path, "")["success"] is True
    status = cast(dict[str, object], api.get_install_status(prefix_path, "")["rtps"])
    assert status["running"] is False
    assert status["current"] == ""
    assert "read-only RTP folder" in str(status["error"])
    # The stuck running flag used to block every later installer until restart.
    assert api.install_rpgmaker_rtp(prefix_path, "")["success"] is True


def test_runtime_install_env_targets_proton_pfx_with_umu(tmp_path, monkeypatch):
    monkeypatch.setattr("core.umu.locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    monkeypatch.setattr("core.umu.runtime_status", lambda _: {"ready": True})
    monkeypatch.setattr("core.umu._wrapper_path", lambda: "/tmp/wrapper")
    api = Api()
    proton = tmp_path / "GE-Proton" / "proton"
    (proton.parent / "files" / "bin").mkdir(parents=True)
    (proton.parent / "files" / "bin" / "wine").write_text("")
    proton.write_text("")
    fresh = tmp_path / "fresh"
    plain_wine = tmp_path / "plain"
    (plain_wine / "drive_c").mkdir(parents=True)

    env, target = api._build_runtime_install_env(str(fresh), str(proton))
    # A fresh prefix gets Proton's layout, so the launcher later runs in the same pfx.
    assert env["WINEPREFIX"] == str(fresh)
    assert target["resolved_prefix"] == str(fresh / "pfx")
    assert env["PROTONPATH"] == str(proton.parent)
    assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env

    env, _ = api._build_runtime_install_env(str(plain_wine), str(proton))
    # Same isolation rule as the launcher for an existing plain Wine prefix.
    assert env["WINEPREFIX"] == str(plain_wine / "proton_compat")


def test_runtime_install_env_drops_bundled_library_path(tmp_path, monkeypatch):
    # A frozen build points LD_LIBRARY_PATH at its own libraries. Host programs
    # such as /usr/bin/env (umu-run's shebang) then load an old bundled
    # libsystemd and fail to start.
    bundle = str(tmp_path / "_internal")
    monkeypatch.setattr(sys, "_MEIPASS", bundle, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", os.pathsep.join([bundle, "/home/u/lib"]))
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    monkeypatch.setenv("PYTHONPATH", bundle)
    monkeypatch.setattr("core.umu.locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    monkeypatch.setattr("core.umu.runtime_status", lambda _: {"ready": True})
    monkeypatch.setattr("core.umu._wrapper_path", lambda: "/tmp/wrapper")
    api = Api()
    proton = tmp_path / "GE-Proton" / "proton"
    (proton.parent / "files" / "bin").mkdir(parents=True)
    (proton.parent / "files" / "bin" / "wine").write_text("")
    proton.write_text("")

    for runner in (str(proton), ""):
        env, _ = api._build_runtime_install_env(str(tmp_path / "prefix"), runner)
        assert env["LD_LIBRARY_PATH"] == "/home/u/lib"
        assert "PYTHONPATH" not in env


def test_check_all_updates_stays_running_until_cancelled_worker_exits(monkeypatch):
    import threading
    import time

    api = Api()
    _ = add_game(
        title="Game",
        exe_path="/tmp/game.sh",
        f95_url="https://f95zone.to/threads/game.1/",
    )
    entered = threading.Event()
    release = threading.Event()
    callback_results: list[bool] = []

    def fake_batch(urls, callback):
        entered.set()
        assert release.wait(5)
        callback_results.append(callback(urls[0], {"success": True, "version": "2.0"}))
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", fake_batch)

    assert api.check_all_updates()["success"] is True
    assert entered.wait(5)
    # Closing the app now must not count as a finished check.
    assert api.get_auto_check_setting()["last_check"] == ""
    assert api.cancel_update_check()["success"] is True

    status = api.get_update_status()
    assert status["running"] is True
    assert status["cancelling"] is True
    # The old worker is still running, so a restart must wait.
    assert api.check_all_updates()["success"] is False

    release.set()
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)

    status = api.get_update_status()
    assert status["running"] is False
    assert status["cancelling"] is False
    assert status["checked"] == 0
    assert status["total"] == 1
    assert status["outcome"] == "cancelled"
    assert status["error"] == ""
    assert callback_results == [False]
    assert api.get_auto_check_setting()["last_check"] == ""


def test_set_auto_check_frequency_validates_and_keeps_db_writable():
    api = Api()
    assert api.set_auto_check_setting("weekly")["success"] is True
    assert get_setting("auto_update_check") == "weekly"

    for bad in (None, ["weekly"], {"frequency": "weekly"}, "", "hourly"):
        result = api.set_auto_check_setting(bad)
        assert result["success"] is False

    # A bad payload must not leave a write transaction holding the database.
    assert add_game("After invalid frequency", "") is not None


@pytest.mark.parametrize(
    ("chosen", "legacy"),
    [
        ("start", "weekly"),
        ("daily", "weekly"),
        ("weekly", "weekly"),
        ("monthly", "monthly"),
        ("off", "off"),
    ],
)
def test_set_auto_check_frequency_writes_a_value_older_versions_know(chosen, legacy):
    api = Api()
    update_setting("auto_update_check", "monthly")
    assert api.set_auto_check_setting(f" {chosen.title()} ")["success"] is True
    assert get_setting("auto_update_check") == legacy
    assert api.get_auto_check_setting()["frequency"] == chosen
    # An older version turns the checks off in the same database.
    update_setting("auto_update_check", "off")
    assert api.get_auto_check_setting()["frequency"] == "off"
    # The same choice again must clear the value that lost.
    assert api.set_auto_check_setting("off")["success"] is True
    assert get_setting("auto_update_check_frequency") in (None, "off")


def test_set_auto_check_same_frequency_does_not_bump_sync():
    api = Api()
    update_setting("auto_update_check", "weekly")
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")

    assert api.set_auto_check_setting("weekly")["success"] is True

    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"


def test_bulk_check_preserves_thread_edit_metadata(monkeypatch):
    import time

    api = Api()
    url = "https://f95zone.to/threads/game.1/"
    add_game("Game", "", f95_url=url, version="1.0")
    api._update_thread_edit_metadata_for_url(
        url,
        {
            "thread_main_post_last_edit_at": "2025-01-01T00:00:00",
            "thread_main_post_checked_at": "2025-01-02T00:00:00",
        },
    )

    def batch(urls, callback):
        callback(
            urls[0],
            {
                "success": True,
                "version": "1.0",
                "thread_main_post_last_edit_at": "2026-10-09T00:00:00",
                "thread_main_post_checked_at": "2026-10-09T00:00:00",
            },
        )
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", batch)
    api.check_all_updates()
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    game = get_all_games()[0]
    assert game["latest_version"] == "1.0"
    assert game["thread_main_post_last_edit_at"] == "2025-01-01T00:00:00"
    assert game["thread_main_post_checked_at"] == "2025-01-02T00:00:00"
    assert api.get_update_status()["outcome"] == "completed"


@pytest.mark.parametrize(
    ("exe_path", "old_latest", "remote", "fetch_count"),
    [
        ("", "1.0", "1.1", 1),
        ("", "1.0", "1.0", 0),
        ("", "", "1.1", 0),
        ("/tmp/installed.sh", "1.0", "1.1", 0),
    ],
)
def test_bulk_prefix_fetch_only_for_changed_wishlist(
    monkeypatch, exe_path, old_latest, remote, fetch_count
):
    import time

    api = Api()
    url = "https://f95zone.to/threads/wishlist.126/"
    game_id = add_game("Wishlist", exe_path, f95_url=url, version="1.0")
    conn = get_connection()
    conn.execute(
        "UPDATE games SET latest_version = ? WHERE id = ?", (old_latest, game_id)
    )
    conn.commit()
    conn.close()

    fetch = MagicMock(return_value={"success": True, "thread_completed": True})
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch)

    def batch(urls, callback):
        callback(urls[0], {"success": True, "version": remote})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", batch)
    assert api.check_all_updates()["success"]
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    result = api.get_update_status()["results"][0]
    assert fetch.call_count == fetch_count
    assert result["has_update"] is (bool(exe_path) and old_latest != remote)
    assert result["newly_finished"] is bool(fetch_count)
    assert get_all_games()[0]["latest_version"] == remote


def test_bulk_page_fallback_stores_metadata_for_installed_game(monkeypatch):
    from core.database import get_game_links

    api = Api()
    url = "https://f95zone.to/threads/installed.129/"
    game_id = add_game("Installed", "/tmp/installed.sh", f95_url=url, version="1.0")
    page_result = {
        "success": True,
        "version": "1.1",
        "thread_completed": True,
        "screenshots": ["https://example.com/shot.png"],
        "thread_main_post_checked_at": "2026-10-28T00:00:00",
        "thread_main_post_last_edit_at": "2026-10-27T00:00:00",
        "store_links": [
            {
                "source": "steam",
                "id": "123",
                "url": "https://store.steampowered.com/app/123/",
            }
        ],
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates()["success"]
    game = get_all_games()[0]
    assert game["latest_version"] == "1.1"
    assert game["thread_completed"] == 1
    assert game["screenshots"] == ["https://example.com/shot.png"]
    assert game["thread_main_post_checked_at"] == "2026-10-28T00:00:00"
    assert [(link["source"], link["id"]) for link in get_game_links(game_id)] == [
        ("steam", "123")
    ]


@pytest.mark.parametrize(
    ("baseline", "catalog_tags", "fallback_tags", "read_wishlist", "expected"),
    [
        ("", "3dcg, rpg", None, False, "3dcg, rpg"),
        ("", "3dcg, rpg", ["sandbox"], False, "sandbox"),
        ("", "3dcg, rpg", [], False, ""),
        ("", "3dcg, rpg", None, True, "page tag"),
        ("", "", None, False, ""),
        ("3dcg", "3dcg, rpg", None, False, "3dcg"),
        (None, "3dcg, rpg", None, False, None),
    ],
)
def test_bulk_fills_empty_f95_tags_without_extra_page_reads(
    monkeypatch, baseline, catalog_tags, fallback_tags, read_wishlist, expected
):
    api = Api()
    url = "https://f95zone.to/threads/123/"
    list_tag = "Watched on F95"
    current = f"{baseline}, {list_tag}" if baseline else list_tag
    game_id = add_game("Wishlist", "", url, tags=current)
    assert game_id is not None
    _ = update_game(
        game_id,
        {"f95_tags": baseline, "latest_version": "1.0" if read_wishlist else ""},
    )
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries",
        lambda _ids: {"123": {"tags": catalog_tags}} if catalog_tags else {},
    )
    result: dict[str, object] = {"success": True, "version": "1.1"}
    if fallback_tags is not None:
        result.update(
            tags=fallback_tags, thread_main_post_checked_at="2026-10-28T00:00:00"
        )

    def check_versions(urls, callback):
        assert callback(urls[0], result)
        return {urls[0]: result}

    batch = MagicMock(side_effect=check_versions)
    get_page = MagicMock(return_value={"success": True, "tags": ["page tag"]})
    monkeypatch.setattr(api.scraper, "check_versions", batch)
    monkeypatch.setattr(api.scraper, "get_thread_metadata", get_page)
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates([game_id])["success"] is True
    status = api.get_update_status()
    assert status["outcome"] == "completed"
    assert "info_changed" not in status["results"][0]
    assert batch.call_count == 1
    assert batch.call_args.args[0] == [url]
    assert get_page.call_count == int(read_wishlist)
    game = get_all_games()[0]
    assert game["f95_tags"] == expected
    assert game["tags"] == (f"{expected}, {list_tag}" if expected else list_tag)


def test_bulk_page_fallback_records_completion_for_wishlist_without_version_change(
    monkeypatch,
):
    api = Api()
    url = "https://f95zone.to/threads/wishlist.130/"
    game_id = add_game("Wishlist", "", f95_url=url, version="1.0")
    assert game_id is not None
    update_game(game_id, {"latest_version": "1.1"})
    page_result = {
        "success": True,
        "version": "1.1",
        "thread_completed": True,
        "thread_main_post_checked_at": "2026-10-28T00:00:00",
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )
    fetch_metadata = MagicMock()
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch_metadata)
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates()["success"]
    fetch_metadata.assert_not_called()
    game = get_all_games()[0]
    assert game["thread_completed"] == 1
    assert api.get_update_status()["results"][0]["newly_finished"] is True


def test_bulk_prefix_check_reuses_thread_page_fallback(monkeypatch):
    import time

    api = Api()
    url = "https://f95zone.to/threads/wishlist.128/"
    game_id = add_game("Wishlist", "", f95_url=url)
    conn = get_connection()
    conn.execute("UPDATE games SET latest_version = '1.0' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    fetch = MagicMock()
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch)
    page_result = {
        "success": True,
        "version": "1.1",
        "thread_completed": True,
        "thread_main_post_checked_at": "2026-10-13T00:00:00",
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )

    assert api.check_all_updates()["success"]
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    fetch.assert_not_called()
    assert api.get_update_status()["results"][0]["newly_finished"] is True
    assert get_all_games()[0]["thread_completed"] == 1


def test_bulk_prefix_fetch_failure_preserves_version_and_completion(monkeypatch):
    import time

    api = Api()
    url = "https://f95zone.to/threads/wishlist.127/"
    game_id = add_game("Wishlist", "", f95_url=url)
    conn = get_connection()
    conn.execute("UPDATE games SET latest_version = '1.0' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_args: {"success": False}
    )
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(urls[0], {"success": True, "version": "1.1"}) or {}
        ),
    )

    assert api.check_all_updates()["success"]
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    result = api.get_update_status()["results"][0]
    assert result["error"] == ""
    assert result["newly_finished"] is False
    assert get_all_games()[0]["latest_version"] == "1.1"
    assert get_all_games()[0]["thread_completed"] == 0


def test_add_game_metadata_failure_is_not_retried(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/game.1/"
    game_id = add_game("Game", "", f95_url=url)
    get = MagicMock(
        return_value={"success": False, "code": "blocked", "error": "challenge"}
    )
    monkeypatch.setattr(api.scraper, "get_thread_metadata", get)
    api._metadata_pending.add(game_id)
    api._fetch_added_game_metadata(game_id, url, True)
    get.assert_called_once_with(url)
    assert game_id not in api._metadata_pending


def test_check_all_updates_current_label_names_game_being_checked(monkeypatch):
    import time

    api = Api()
    titles_by_url = {
        f"https://f95zone.to/threads/game-{n}.{n}/": f"Game {n}" for n in (1, 2, 3)
    }
    for url, title in titles_by_url.items():
        _ = add_game(title=title, exe_path="/tmp/game.sh", f95_url=url)
    seen: list[tuple[str, str]] = []

    def fake_batch(urls, callback):
        for url in urls:
            seen.append((titles_by_url[url], str(api.get_update_status()["current"])))
            _ = callback(url, {"success": True, "version": "2.0"})
        seen.append(("", str(api.get_update_status()["current"])))
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", fake_batch)

    assert api.check_all_updates()["success"] is True
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)

    assert len(seen) == 4
    assert all(expected == current for expected, current in seen)
    assert api.get_auto_check_setting()["last_check"]


@pytest.mark.parametrize(
    "outcome",
    [
        "batch_error",
        "failed",
        "empty",
        "partial",
        "success",
        "interrupted",
        "exception",
        "cancelled",
    ],
)
def test_update_check_timestamp_requires_full_pass_with_a_success(monkeypatch, outcome):
    import time

    api = Api()
    for number in (1, 2):
        add_game(
            f"Game {number}", "", f95_url=f"https://f95zone.to/threads/game.{number}/"
        )
    previous = "2020-01-01T00:00:00"
    update_setting("last_update_check", previous)

    def fake_batch(urls, callback):
        if outcome == "batch_error":
            return {
                "__batch_error__": {
                    "error": "Batch setup failed",
                    "code": "batch_failed",
                }
            }
        if outcome == "empty":
            return {}
        for index, url in enumerate(urls):
            if index == 1:
                if outcome == "interrupted":
                    return {}
                if outcome == "exception":
                    raise RuntimeError("Request interrupted")
                if outcome == "cancelled":
                    api.cancel_update_check()
                    return {}
            if outcome == "failed" or (outcome == "partial" and index == 1):
                callback(url, {"success": False})
            else:
                callback(url, {"success": True, "version": "2.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", fake_batch)
    assert api.check_all_updates()["success"] is True
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    status = api.get_update_status()
    assert status["running"] is False
    assert status["checked"] == (
        0
        if outcome in {"batch_error", "empty"}
        else 1
        if outcome in {"interrupted", "exception", "cancelled"}
        else 2
    )
    assert status["outcome"] == (
        "completed"
        if outcome == "success"
        else "cancelled"
        if outcome == "cancelled"
        else "failed"
    )
    assert bool(status["error"]) == (outcome not in {"success", "cancelled"})
    # A full pass with at least one good check postpones the next auto check,
    # even when another game errored (deleted thread, timeout).
    if outcome in {"success", "partial"}:
        assert get_setting("last_update_check") != previous
    else:
        assert get_setting("last_update_check") == previous


def test_check_app_updates_fetches_github_once_per_session(monkeypatch):
    api = Api()
    calls: list[str] = []

    class FakeResponse(io.BytesIO):
        status = 200

    def fake_urlopen(request, timeout=0):
        _ = timeout
        calls.append(request.full_url)
        if len(calls) == 1:
            raise URLError("offline")
        return FakeResponse(json.dumps([{"tag_name": "v9.9.9", "assets": []}]).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    assert api.check_app_updates()["success"] is False  # failures are retried
    assert api.check_app_updates()["version"] == "v9.9.9"
    assert api.check_app_updates()["version"] == "v9.9.9"
    assert len(calls) == 2


def test_version_normalization_ignores_v_prefix_case_and_whitespace():
    assert normalize_version("v0.8") == normalize_version(" 0.8 ")
    assert normalize_version("Ch. 2 Final") == normalize_version("ch.2 final")
    assert normalize_version("v0.08") != normalize_version("v0.8")
    assert normalize_version("vX") == "vx"


@pytest.mark.parametrize(
    ("current", "remote", "skipped", "expected"),
    [
        ("v0.9", "v0.10", "", True),
        ("0.10", "v0.10", "", False),
        ("b12", "Final", "", True),
        ("Final", "final", "", False),
        ("0.6", "Ch. 3", "", True),
        ("2026-10-07", "2026-10-08", "", True),
        ("0.6", "0.7", "v0.7", False),
        ("0.7", "0.8", "v0.7", True),
        ("0.6", "0.7", "0.7", False),
    ],
)
def test_has_update_version_comparison(current, remote, skipped, expected):
    assert Api()._has_update(current, remote, skipped) is expected


@pytest.mark.parametrize(
    ("installed", "latest", "expected"),
    [("1.3.0", "1.2.1", False), ("1.2.1", "1.3.0", True)],
)
def test_version_check_fields_respects_version_order(installed, latest, expected):
    game = {"version": installed, "exe_path": "/games/game.exe"}
    assert Api()._version_check_fields(game, latest)["has_update"] is expected


def _write_archive(path, files):
    with zipfile.ZipFile(str(path), "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def test_inspect_archive_checks_library_folder_for_tool(monkeypatch, tmp_path):
    archive = tmp_path / "game.7z"
    archive.touch()
    library = str(tmp_path / "library")
    update_setting("library_folder", library)
    checked_folders = []

    def detect(path, *, library_folder):
        checked_folders.append(library_folder)
        return None, "Install a host extractor."

    monkeypatch.setattr("core.archive_install.detect_archive_tool", detect)
    inspected = Api().inspect_archive(str(archive))
    assert inspected["success"] is True
    assert inspected["tool_error"] == "Install a host extractor."
    assert checked_folders == [library]


@pytest.mark.parametrize("choice", [None, "unknown", "wishlist"])
def test_api_install_archive_new_game(tmp_path, choice):
    api = Api()
    library = tmp_path / "lib"
    library.mkdir()
    update_setting("library_folder", str(library))
    archive = tmp_path / "Eternum-0.8-pc.zip"
    _write_archive(archive, {"Eternum.exe": b"new"})

    inspected = api.inspect_archive(str(archive))
    assert inspected["success"] is True
    assert inspected["title"] == "Eternum"
    assert inspected["version"] == "0.8"
    assert inspected["tool_error"] == ""

    result = api.install_archive(
        {
            "archive_path": str(archive),
            "library_folder": str(library),
            "pattern": "{title}/{version}",
            "title": "Eternum",
            "version": "0.8",
            **({"ownership": choice} if choice else {}),
        }
    )
    assert result["success"] is True
    assert os.path.isfile(str(result["exe_path"]))
    games = get_all_games()
    assert len(games) == 1 and games[0]["version"] == "0.8"
    assert games[0]["ownership"] == (choice or "owned")
    assert api.get_archive_install_status()["running"] is False


def test_api_install_archive_update_changes_exe_and_version(tmp_path):
    api = Api()
    library = tmp_path / "lib"
    update_setting("library_folder", str(library))
    old_dir = library / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None

    archive = tmp_path / "Game-2.0.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    result = api.install_archive(
        {
            "archive_path": str(archive),
            "game_id": game_id,
            "library_folder": str(library),
            "pattern": "{title}/{version}",
            "title": "Game",
            "version": "2.0",
        }
    )
    assert result["success"] is True
    game = next(g for g in get_all_games() if g["id"] == game_id)
    assert game["version"] == "2.0"
    assert str(game["exe_path"]).endswith(os.path.join("2.0", "Game.exe"))
    assert not old_dir.exists()


def test_api_install_archive_update_keeps_links_for_the_new_thread(tmp_path):
    api = Api()
    library = tmp_path / "lib"
    old_dir = library / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    update_setting("library_folder", str(library))
    old_url = "https://f95zone.to/threads/old.111/"
    new_url = "https://f95zone.to/threads/new.222/"
    game_id = add_game("Game", str(old_exe), old_url, version="1.0")
    old_link = {"url": "https://vndb.org/v123"}
    new_link = {"url": "https://vndb.org/v456"}
    replace_game_links(game_id, "f95_post", [old_link])

    archive = tmp_path / "Game-2.0.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    result = api.install_archive(
        {
            "archive_path": str(archive),
            "game_id": game_id,
            "title": "Game",
            "version": "2.0",
            "f95_url": new_url,
            "links": [new_link],
        }
    )

    assert result["success"] is True, result
    assert get_all_games()[0]["f95_url"] == new_url
    assert [link["url"] for link in get_game_links(game_id)] == [new_link["url"]]


def test_api_install_archive_update_keeps_finished_version(tmp_path):
    api = Api()
    library = tmp_path / "lib"
    update_setting("library_folder", str(library))
    old_dir = library / "Game" / "0.5"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = add_game("Game", str(old_exe), version="0.5")
    assert game_id is not None
    update_game(game_id, {"play_status": "Completed"})

    archive = tmp_path / "Game-0.7.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    result = api.install_archive(
        {
            "archive_path": str(archive),
            "game_id": game_id,
            "library_folder": str(library),
            "pattern": "{title}/{version}",
            "title": "Game",
            "version": "0.7",
        }
    )
    assert result["success"] is True
    game = next(g for g in get_all_games() if g["id"] == game_id)
    assert game["version"] == "0.7"
    assert game["finished_version"] == "0.5"


def test_api_install_archive_duplicate_url_returns_existing_game(tmp_path):
    api = Api()
    library = tmp_path / "lib"
    library.mkdir()
    existing_id = add_game(
        "Existing",
        str(library / "Existing.exe"),
        f95_url="https://f95zone.to/threads/dup.123/",
    )
    assert existing_id is not None
    archive = tmp_path / "New-1.0.zip"
    _write_archive(archive, {"New.exe": b"x"})

    result = api.install_archive(
        {
            "archive_path": str(archive),
            "library_folder": str(library),
            "title": "New",
            "version": "1.0",
            "f95_url": "https://f95zone.to/threads/dup.123/",
        }
    )
    assert result["success"] is False
    assert result["error_code"] == "duplicate_url"
    assert result["game_id"] == existing_id
    assert len(get_all_games()) == 1


def test_api_install_archive_refuses_running_game(tmp_path, monkeypatch):
    api = Api()
    library = tmp_path / "lib"
    old_dir = library / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: [game_id])

    archive = tmp_path / "Game-2.0.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    result = api.install_archive(
        {
            "archive_path": str(archive),
            "game_id": game_id,
            "library_folder": str(library),
            "title": "Game",
            "version": "2.0",
        }
    )
    assert result["success"] is False
    assert result["error_code"] == "game_running"
    assert get_all_games()[0]["version"] == "1.0"


def test_api_install_archive_refuses_concurrent_install(tmp_path):
    # A second install would delete the first one's staging folder.
    api = Api()
    api._archive_install_status["running"] = True
    library = tmp_path / "lib"
    update_setting("library_folder", str(library))
    staging = library / ".wlib-staging-busy"
    staging.mkdir(parents=True)
    archive = tmp_path / "Game-1.0.zip"
    _write_archive(archive, {"Game.exe": b"x"})

    result = api.install_archive(
        {"archive_path": str(archive), "library_folder": str(library), "title": "Game"}
    )

    assert result["success"] is False
    assert result["error_code"] == "install_running"
    assert staging.is_dir()
    assert get_all_games() == []


def test_library_downloads_settings_round_trip(tmp_path):
    api = Api()
    settings = api.get_settings()
    assert settings["library_folder_pattern"] == "{creator}/{title}/{version}"
    assert settings["download_detection_enabled"] is True

    library = tmp_path / "lib"
    library.mkdir()
    downloads = tmp_path / "dl"
    result = api.save_settings(
        {
            "library_folder": str(library),
            "library_folder_pattern": "{title}/{version}",
            "downloads_folder": str(downloads),
            "download_detection_enabled": False,
        }
    )
    assert result["success"] is True
    settings = api.get_settings()
    assert settings["library_folder"] == str(library)
    assert settings["library_folder_pattern"] == "{title}/{version}"
    assert settings["downloads_folder"] == str(downloads)
    assert settings["downloads_folder_exists"] is False
    assert settings["download_detection_enabled"] is False
    downloads.mkdir()
    assert api.get_settings()["downloads_folder_exists"] is True


def test_install_rpgmaker_dependencies_flatpak_uses_host_spawn(monkeypatch, tmp_path):
    """Simulated Flatpak winetricks run produces flatpak-spawn --host argv with WINEPREFIX."""
    import core.host_platform as host_platform

    api = Api()
    prefix_path = tmp_path / "prefix"

    real_isfile = os.path.isfile

    def _isfile(path):
        if path == host_platform.FLATPAK_INFO_PATH:
            return True
        try:
            return real_isfile(path)
        except OSError:
            return False

    monkeypatch.setattr(os.path, "isfile", _isfile)
    monkeypatch.setattr(host_platform.os.path, "isfile", _isfile)
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(
        "core.umu.host_which", lambda name: "/usr/bin/wine" if name == "wine" else None
    )
    patch_api_name(
        monkeypatch,
        "host_which",
        lambda name: (
            "/usr/bin/winetricks" if name == "winetricks" else f"/usr/bin/{name}"
        ),
    )

    captured: list[list[str]] = []

    class FakeThread:
        def __init__(self, target=None, daemon=None):
            self._target = target

        def start(self):
            if self._target is not None:
                self._target()

    class OkProcess:
        def __init__(self, cmd, **kwargs):
            captured.append(list(cmd))

        def poll(self):
            return 0

    monkeypatch.setattr("threading.Thread", FakeThread)
    monkeypatch.setattr("subprocess.Popen", OkProcess)

    result = api.install_rpgmaker_dependencies(str(prefix_path), "")
    assert result["success"] is True
    assert captured, "expected winetricks to run"
    first = captured[0]
    assert first[:6] == [
        "env",
        "-u",
        "LD_LIBRARY_PATH",
        "flatpak-spawn",
        "--host",
        "--watch-bus",
    ]
    assert "--" in first
    assert any(part.startswith("--env=WINEPREFIX=") for part in first)
    assert (
        first[-2:] == ["-q", "corefonts"]
        or first[-3:-1] == ["-q", "corefonts"]
        or "corefonts" in first
    )


def test_screenshots_refresh_on_page_reads(monkeypatch):
    import json as json_module

    api = Api()
    url = "https://f95zone.to/threads/shots.200/"
    game_id = add_game("Shots", "/tmp/shots.exe", f95_url=url, version="1.0")
    assert game_id is not None
    assert get_all_games()[0]["screenshots"] == []

    api._update_thread_edit_metadata_for_url(
        url,
        {
            "thread_main_post_checked_at": "2026-10-08T00:00:00",
            "screenshots": [
                "https://example.com/a.png",
                "https://example.com/b.png",
            ],
        },
    )
    assert get_all_games()[0]["screenshots"] == [
        "https://example.com/a.png",
        "https://example.com/b.png",
    ]

    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        lambda *_args, **_kwargs: {
            "success": True,
            "version": "1.1",
            "thread_main_post_checked_at": "2026-10-09T00:00:00",
            "screenshots": ["https://example.com/c.png"],
        },
    )
    result = _check_saved_thread(api, url)
    assert result["success"] is True
    assert get_all_games()[0]["screenshots"] == ["https://example.com/c.png"]

    api._update_thread_edit_metadata_for_url(
        url,
        {
            "thread_main_post_checked_at": "2026-10-10T00:00:00",
            "screenshots": [],
        },
    )
    assert get_all_games()[0]["screenshots"] == ["https://example.com/c.png"]

    api._update_thread_edit_metadata_for_url(url, {"version": "1.1"})
    assert get_all_games()[0]["screenshots"] == ["https://example.com/c.png"]

    conn = get_connection()
    raw = conn.execute(
        "SELECT screenshots FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert raw is not None
    assert json_module.loads(str(raw[0])) == ["https://example.com/c.png"]


def test_screenshots_only_result_passes_early_return_guard():
    api = Api()
    url = "https://f95zone.to/threads/shots-only.201/"
    game_id = add_game("Shots Only", "/tmp/only.exe", f95_url=url)
    assert game_id is not None
    api._update_thread_edit_metadata_for_url(
        url, {"screenshots": ["https://example.com/only.png"]}
    )
    assert get_all_games()[0]["screenshots"] == ["https://example.com/only.png"]


def test_add_game_fetch_stores_screenshots(monkeypatch):
    api = Api()
    monkeypatch.setattr("threading.Thread", _InlineThread)
    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {
            "success": True,
            "thread_main_post_checked_at": "2026-10-08T00:00:00",
            "screenshots": ["https://example.com/added.png"],
        },
    )
    result = api.add_game(
        title="Added Shots",
        exe_path="/tmp/added.exe",
        f95_url="https://f95zone.to/threads/added.202/",
    )
    assert result["id"] is not None
    assert get_all_games()[0]["screenshots"] == ["https://example.com/added.png"]


def test_bulk_wishlist_fallback_stores_screenshots(monkeypatch):
    import time

    api = Api()
    url = "https://f95zone.to/threads/wishlist-shots.203/"
    game_id = add_game("Wishlist Shots", "", f95_url=url)
    conn = get_connection()
    conn.execute("UPDATE games SET latest_version = '1.0' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    fetch = MagicMock()
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch)
    page_result = {
        "success": True,
        "version": "1.1",
        "thread_completed": False,
        "thread_main_post_checked_at": "2026-10-13T00:00:00",
        "screenshots": ["https://example.com/bulk.png"],
    }
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(urls[0], page_result) or {},
    )
    assert api.check_all_updates()["success"]
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    fetch.assert_not_called()
    assert get_all_games()[0]["screenshots"] == ["https://example.com/bulk.png"]


def test_screenshot_only_update_does_not_bump_sync_time():
    game_id = add_game(
        "Sync Shots", "/tmp/sync.exe", f95_url="https://f95zone.to/threads/sync.204/"
    )
    assert game_id is not None
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    Api()._update_thread_edit_metadata_for_url(
        "https://f95zone.to/threads/sync.204/",
        {
            "thread_main_post_checked_at": "2026-10-08T00:00:00",
            "screenshots": ["https://example.com/sync.png"],
        },
    )
    assert get_all_games()[0]["screenshots"] == ["https://example.com/sync.png"]
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"


def test_launch_counts_playtime_when_session_cannot_start(monkeypatch):
    api = Api()
    game_id = add_game("Journal", "/game", version="0.7")
    callback = None

    def launch(*args, on_exit_callback=None, **kwargs):
        nonlocal callback
        callback = on_exit_callback
        callback(60, False)
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    monkeypatch.setattr(
        "core.database.start_play_session",
        MagicMock(side_effect=sqlite3.OperationalError("locked")),
    )
    api.window = MagicMock()
    assert api.launch_game(game_id, "/game")["success"]
    callback(120, True)
    assert get_all_games()[0]["playtime_seconds"] == 180


def test_launch_journal_keeps_launch_version_and_buffers_early_exit(
    monkeypatch, posted_events
):
    from core.database import get_play_sessions

    api = Api()
    game_id = add_game("Journal", "/game", version="0.7")
    callback = None

    def launch(*args, on_exit_callback=None, **kwargs):
        nonlocal callback
        callback = on_exit_callback
        callback(60, False)
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    api.window = MagicMock()
    assert api.launch_game(game_id, "/game")["success"]
    update_game(game_id, {"version": "0.8"})
    callback(240, True)
    sessions = get_play_sessions(game_id)
    assert len(sessions) == 1
    assert sessions[0]["version"] == "0.7"
    assert sessions[0]["duration_seconds"] == 300
    assert sessions[0]["ended_at"]
    assert get_all_games()[0]["last_played_version"] == "0.7"
    name, event = posted_events[-1]
    assert name == "wlib-playtime-tick"
    assert isinstance(event, dict)
    assert event["lastPlayedVersion"] == "0.7"
    assert event["sessionId"] == sessions[0]["id"]
    from core.database import add_version_event, get_version_events

    add_version_event(game_id, "0.7", "installed", at="2026-01-01T10:00:00+00:00")
    events = get_version_events(game_id)
    journal_res = api.get_game_play_sessions(game_id)
    assert journal_res["sessions"] == sessions
    assert journal_res["events"] == events
    monkeypatch.setattr(
        "core.database.get_play_sessions",
        MagicMock(side_effect=ValueError("unavailable")),
    )
    assert api.get_game_play_sessions(game_id) == {
        "success": False,
        "error": "unavailable",
    }


def test_late_playtime_tick_after_shutdown_final_is_recorded(monkeypatch):
    """A periodic tick can race the shutdown flush and land after the final one."""
    from core.database import get_play_sessions

    api = Api()
    game_id = add_game("Late tick", "/game", version="1.0")
    callback = None

    def launch(*args, on_exit_callback=None, **kwargs):
        nonlocal callback
        callback = on_exit_callback
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    assert api.launch_game(game_id, "/game")["success"]
    assert callback is not None
    # Launcher.shutdown() sees the in-flight tick's already-advanced
    # last_saved_time, so its final delta is 0; the tick's own delta arrives
    # afterwards and still represents unrecorded playtime.
    callback(0, True)
    callback(60, False)
    assert get_all_games()[0]["playtime_seconds"] == 60
    sessions = get_play_sessions(game_id)
    assert sessions[0]["duration_seconds"] == 60
    assert sessions[0]["ended_at"]


@pytest.mark.parametrize("remote, expected", [("v0.8", True), ("0.9", False)])
def test_single_check_preserves_skip_and_scrapes_metadata(
    monkeypatch, remote, expected
):
    api = Api()
    game_id = add_game(
        "Skip", "/game", f95_url="https://f95zone.to/threads/123/", version="0.7"
    )
    update_game(game_id, {"skipped_version": "0.8"})
    scrape = MagicMock(
        return_value={"success": True, "version": remote, "engine": "Unity"}
    )
    monkeypatch.setattr(api.scraper, "get_thread_version", scrape)
    result = _check_saved_thread(api, "https://f95zone.to/threads/123/")
    assert result["skipped"] is expected
    assert result["has_update"] is not expected
    assert get_all_games()[0]["latest_version"] == remote
    assert get_all_games()[0]["engine"] == "Unity"
    scrape.assert_called_once()


@pytest.mark.parametrize(
    "automatic,focused,known,skipped,off,cancelled,expected",
    [
        (True, True, False, False, False, False, True),
        (False, True, False, False, False, False, False),
        (False, False, False, False, False, False, True),
        (True, True, True, False, False, False, False),
        (True, True, False, True, False, False, False),
        (True, True, False, False, True, False, False),
        (True, True, False, False, False, True, False),
    ],
)
def test_bulk_notification_rules(
    monkeypatch, automatic, focused, known, skipped, off, cancelled, expected
):
    api = Api()
    assert api._window_focused is True
    assert api.set_window_focused(focused) == {"success": True}
    game_id = add_game(
        "Alpha", "/game", f95_url="https://f95zone.to/threads/123/", version="0.7"
    )
    update_game(
        game_id,
        {
            "latest_version": "0.8" if known else "0.7",
            "skipped_version": "0.8" if skipped else "",
        },
    )
    update_setting("update_notifications", "off" if off else "on")
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)

    def check(urls, callback):
        callback(urls[0], {"success": True, "version": "0.8"})
        if cancelled:
            api.cancel_update_check()
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    assert api.check_all_updates(automatic=automatic)["success"]
    status = api.get_update_status()
    assert status["results"][0]["skipped"] is skipped
    assert get_all_games()[0]["latest_version"] == "0.8"
    if expected:
        sender.assert_called_once_with("1 game update", "Alpha")
    else:
        sender.assert_not_called()


@pytest.mark.parametrize(
    "result", [{"success": False}, {"success": True, "tracks_playtime": False}]
)
def test_untracked_or_failed_launch_has_no_session(monkeypatch, result):
    from core.database import get_play_sessions

    api = Api()
    game_id = add_game("Untracked", "/game.html", version="0.8")
    monkeypatch.setattr(api.launcher, "launch", lambda *args, **kwargs: result)
    assert api.launch_game(game_id, "/game.html") == result
    assert get_play_sessions(game_id) == []


def test_launch_game_reports_launcher_setup_exceptions(monkeypatch):
    api = Api()
    game_id = add_game("Broken launch", "/game")
    monkeypatch.setattr(
        api.launcher,
        "launch",
        MagicMock(side_effect=OSError("Read-only file system")),
    )
    result = api.launch_game(game_id, "/game")
    assert result["success"] is False
    assert "Read-only file system" in str(result["error"])


def _automatic_check(api: Api, monkeypatch) -> bool:
    """One tick of the schedule; whether it started a game update check."""
    monkeypatch.setattr("core.background_schedule.has_network", lambda: True)
    monkeypatch.setattr(api, "_start_catalog", lambda: False)
    monkeypatch.setattr(api, "_refresh_app_release", lambda: None)
    started = []
    check = api.check_all_updates

    def recorded(**options):
        started.append(options)
        return check(**options)

    with monkeypatch.context() as patch:
        patch.setattr(api, "check_all_updates", recorded)
        api.build_schedule().tick()
    assert started in ([], [{"automatic": True}])
    return bool(started)


def test_newly_completed_wishlist_notification_and_auto_check_flag(monkeypatch):
    api = Api()
    game_id = add_game("Wishlist", "", f95_url="https://f95zone.to/threads/123/")
    update_game(game_id, {"latest_version": "0.7"})
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)

    def check(urls, callback):
        callback(urls[0], {"success": True, "version": "0.8", "thread_completed": True})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    assert _automatic_check(api, monkeypatch)
    sender.assert_called_once_with("1 wishlist game completed", "Wishlist")
    sender.reset_mock()
    assert api.check_all_updates(automatic=True)["success"]
    sender.assert_not_called()


def test_notification_setting_default_and_save():
    api = Api()
    assert api.get_settings()["update_notifications"] is True
    assert api.save_settings({"update_notifications": False})["success"]
    assert get_setting("update_notifications") == "off"
    assert api.get_settings()["update_notifications"] is False
    assert api.save_settings({"update_notifications": True})["success"]
    assert get_setting("update_notifications") == "on"


def test_lookup_thread_details(monkeypatch):
    api = Api()
    lookup = MagicMock(
        return_value={
            "success": True,
            "title": "[RenPy] Eternum [v0.8] [Caribdis]",
            "version": "v0.8",
            "engine": "Ren'Py",
            "cover_image": "cover.jpg",
            "tags": ["3d"],
        }
    )
    monkeypatch.setattr(api.scraper, "get_thread_metadata", lookup)
    assert api.lookup_thread_details("https://f95zone.to/threads/eternum.123/") == {
        "success": True,
        "title": "Eternum",
        "version": "0.8",
        "creator": "Caribdis",
        "engine": "Ren'Py",
        "cover_image": "cover.jpg",
        "tags": ["3d"],
    }
    lookup.reset_mock()
    assert (
        api.lookup_thread_details("https://example.com/threads/123/")["success"]
        is False
    )
    lookup.assert_not_called()
    lookup.return_value = {"success": False, "error": "Offline"}
    assert api.lookup_thread_details("https://f95zone.to/threads/123/") == {
        "success": False,
        "error": "Offline",
    }
    lookup.side_effect = OSError("Network failure")
    assert (
        api.lookup_thread_details("https://f95zone.to/threads/123/")["success"] is False
    )


def test_lookup_thread_details_does_not_return_unknown_as_a_version(monkeypatch):
    """A versionless thread must not prefill the archive form with "Unknown".

    The archive modal merges this response over the version guessed from the
    archive file name. "Unknown" is truthy, so it replaced a good guess and the
    install stored that placeholder as the game's installed version.
    """
    api = Api()
    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Game [Dev]",
            "version": "Unknown",
            "engine": "",
            "cover_image": "",
            "tags": [],
        },
    )
    result = api.lookup_thread_details("https://f95zone.to/threads/game.123/")
    assert result["success"] is True
    assert result["version"] == ""


def test_lookup_thread_details_uses_actionable_post_version(monkeypatch):
    """The starter-post version still fills in when the title has none."""
    api = Api()
    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda *_args, **_kwargs: {
            "success": True,
            "title": "Game",
            "version": "1.2",
            "engine": "",
            "cover_image": "",
            "tags": [],
        },
    )
    result = api.lookup_thread_details("https://f95zone.to/threads/game.123/")
    assert result["success"] is True
    assert result["version"] == "1.2"


def test_archive_path_fields_expand_tilde(tmp_path, monkeypatch):
    # The archive field is typed like every other path field; PathStatus expands
    # "~", so inspect and install must resolve the same file.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    lib = tmp_path / "lib"
    update_setting("library_folder", str(lib))
    archive = home / "Game-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"new")

    api = Api()
    inspected = api.inspect_archive("~/Game-1.0.zip")
    assert inspected["success"] is True
    assert inspected["title"] == "Game"
    assert inspected["version"] == "1.0"

    installed = api.install_archive(
        {
            "archive_path": "~/Game-1.0.zip",
            "library_folder": str(lib),
            "title": "Game",
            "version": "1.0",
        }
    )
    assert installed["success"] is True
    assert Path(str(installed["exe_path"])).is_file()


def test_inspect_archive_strips_multipart_suffix(tmp_path, monkeypatch):
    # A split rar is offered through its first part; the .part1 suffix is not
    # part of the guessed title or version.
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    update_setting("library_folder", str(tmp_path / "lib"))
    archive = tmp_path / "Eternum-0.8.part1.rar"
    archive.write_bytes(b"first part")

    inspected = Api().inspect_archive(str(archive))

    assert inspected["success"] is True
    assert inspected["title"] == "Eternum"
    assert inspected["version"] == "0.8"


def test_inspect_archive_accepts_tarballs(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    update_setting("library_folder", str(tmp_path / "lib"))
    archive = tmp_path / "Eternum-0.8-linux.tar.bz2"
    archive.write_bytes(b"BZh")

    inspected = Api().inspect_archive(str(archive))

    assert inspected["success"] is True
    assert inspected["title"] == "Eternum"
    assert ".tar" not in str(inspected["version"])

    bare = tmp_path / "Eternum-0.8.bz2"
    bare.write_bytes(b"BZh")
    refused = Api().inspect_archive(str(bare))
    assert refused["success"] is False
    for suffix in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"):
        assert suffix in str(refused["error"])


def test_archive_file_dialog_lists_tar_patterns(monkeypatch):
    api = Api()
    recorded: list[tuple[str, ...]] = []
    monkeypatch.setattr("sys.platform", "win32")

    def fake_browse_qt_dialog(dialog_kind, directory="", file_types=()):
        _ = (dialog_kind, directory)
        recorded.append(tuple(file_types))
        return ""

    monkeypatch.setattr(api, "_browse_qt_dialog", fake_browse_qt_dialog)
    api.browse_archive_file()
    patterns = recorded[0][0]
    for pattern in (
        "*.tar",
        "*.tar.gz",
        "*.tgz",
        "*.tar.bz2",
        "*.tbz2",
        "*.tbz",
        "*.tar.xz",
        "*.txz",
    ):
        assert pattern in patterns.split("(")[1].rstrip(")").split(";")


def test_inspect_archive_expands_tilde_saved_paths(tmp_path, monkeypatch):
    # A game added with a typed "~/..." executable launches because the
    # launcher expands it; the update preview must resolve the same folder.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    lib = tmp_path / "lib"
    update_setting("library_folder", str(lib))
    archive = tmp_path / "Game-2.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"new")
    gid = add_game("Game", "~/games/Game/1.0/Game.exe", version="1.0")

    inspected = Api().inspect_archive(str(archive), gid)

    assert inspected["success"] is True
    assert inspected["old_folder"] == str(home / "games" / "Game" / "1.0")


def test_archive_engine_preview(tmp_path):
    lib = tmp_path / "lib"
    update_setting("library_folder", str(lib))
    update_setting("library_folder_pattern", "{engine}/{creator}/{title}/{version}")
    archive = tmp_path / "Game-2.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"new")
    gid = add_game("Game", str(lib / "RPGM/Game/1.0/Game.exe"), engine="RPGM")
    api = Api()
    inspected = api.inspect_archive(str(archive), gid)
    assert inspected["engine"] == "RPGM"
    assert inspected["engine_pending"] is False
    assert inspected["destination"] == str(lib / "RPGM/Game/2.0")
    assert api.preview_install_destination(
        {"title": "Game", "version": "2.0", "engine": "RPGM", "game_id": gid}
    ) == {
        "destination": str(lib / "RPGM/Game/2.0"),
        "engine_pending": False,
    }
    assert api.preview_install_destination({"title": "Game", "engine": ""}) == {
        "destination": str(lib / "Game"),
        "engine_pending": True,
    }
    assert api.inspect_archive(str(archive))["engine_pending"] is True
    update_setting("library_folder_pattern", "{creator}/{title}/{version}")
    assert api.preview_install_destination({"title": "Game"})["engine_pending"] is False


def test_api_install_archive_passes_seed_metadata(tmp_path):
    update_setting("library_folder", str(tmp_path / "lib"))
    archive = tmp_path / "Seeded-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"new")
    result = Api().install_archive(
        {
            "archive_path": str(archive),
            "library_folder": str(tmp_path / "lib"),
            "title": "Seeded",
            "version": "1.0",
            "engine": "RPGM",
            "cover_image": "https://img.example/cover.jpg",
            "tags": ["3d", "romance"],
            "rating": "4.5",
        }
    )
    assert result["success"] is True
    game = next(g for g in get_all_games() if g["id"] == result["game_id"])
    assert game["cover_image_path"] == "https://img.example/cover.jpg"
    assert game["tags"] == "3d, romance"
    assert game["rating"] == "4.5"


@pytest.mark.parametrize("enabled", [True, False])
def test_ryuugames_only_catalog_update_pass(monkeypatch, enabled):
    from threading import Thread
    from core.database import replace_game_links, get_game

    api = Api()
    game_id = add_game("Ryuu game", "/game", version="1.0")
    replace_game_links(game_id, "page", [{"url": "https://www.ryuugames.com/?p=42"}])
    dlsite = add_game("DLsite only", "/other", version="1.0")
    replace_game_links(
        dlsite,
        "page",
        [{"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}],
    )
    monkeypatch.setattr(api, "_catalog_enabled", lambda: enabled)
    monkeypatch.setattr(
        "core.game_lookup.resolve_page",
        lambda _: {"catalog_entry": {"version": "1.1"}, "ids": [], "matches": []},
    )
    calls = []
    monkeypatch.setattr(
        api.scraper, "check_versions", lambda urls, callback: calls.append(urls) or {}
    )
    monkeypatch.setattr(Thread, "start", lambda self: self.run())
    assert api.check_all_updates()["success"]
    assert calls == [[]]
    status = api.get_update_status()
    assert not status["running"]
    assert status["outcome"] == "completed"
    if enabled:
        assert status["results"][0]["has_update"]
        assert get_game(game_id)["latest_version"] == "1.1"
    else:
        assert status["results"] == []
    assert not get_game(dlsite)["latest_version"]


def test_api_launch_game_expands_home_path_before_target_fallback(
    monkeypatch, tmp_path
):
    home = tmp_path / "home"
    canonical = home / "Games" / "Main.sh"
    canonical.parent.mkdir(parents=True)
    canonical.write_text("#!/bin/sh\n")
    part2 = tmp_path / "Part2.sh"
    part2.write_text("#!/bin/sh\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    game_id = add_game("Tilde", "~/Games/Main.sh")
    assert game_id is not None
    _ = add_game_launch_target(game_id, "Part 2", str(part2))

    api = Api()
    launched: list[str] = []

    def fake_launch(target_path, *_args, **_kwargs):
        launched.append(target_path)
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", fake_launch)

    result = api.launch_game(game_id, "~/Games/Main.sh")

    assert result["success"]
    assert [os.path.normpath(path) for path in launched] == [str(canonical)]


def test_library_folder_settings_validate_identity_and_default(tmp_path):
    api = Api()
    folder = tmp_path / "games"
    folder.mkdir()
    link = tmp_path / "link"
    link.symlink_to(folder, target_is_directory=True)
    assert api.save_settings(
        {"library_folders": [f" {folder} ", "", str(link)], "library_folder": str(link)}
    )["success"]
    settings = api.get_settings()
    assert settings["library_folders"] == [str(folder)]
    assert settings["library_folder"] == str(folder)
    assert (
        api.save_settings(
            {"library_folders": [str(folder)], "library_folder": "/other"}
        )["success"]
        is False
    )
    assert api.get_settings()["library_folder"] == str(folder)
    assert api.save_settings({"library_folders": [], "library_folder": ""})["success"]
    assert api.get_settings()["library_folders"] == []


def test_library_folder_availability(tmp_path, monkeypatch):
    folder = tmp_path / "games"
    folder.mkdir()
    missing = tmp_path / "missing"
    update_setting("library_folder", str(folder))
    update_setting("library_folders", json.dumps([str(folder), str(missing)]))
    monkeypatch.setattr(
        "core.archive_install._writable_in_sandbox", lambda path: path == str(folder)
    )
    rows = Api().list_library_folders()
    assert rows[0]["available"] is True
    assert rows[0]["free_bytes"] > 0
    assert rows[1] == {
        "path": str(missing),
        "is_default": False,
        "available": False,
        "free_bytes": None,
    }


def test_inspect_folder_preselection_and_part_preview(tmp_path):
    api = Api()
    first = tmp_path / "first"
    nested = first / "nested"
    second = tmp_path / "second"
    ep1 = nested / "Title" / "Game.exe"
    ep2 = second / "Title" / "Game.exe"
    for exe in (ep1, ep2):
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"old")
    update_setting("library_folder", str(first))
    update_setting(
        "library_folders", json.dumps([str(first), str(nested), str(second)])
    )
    gid = add_game("Title", str(ep1))
    tid = add_game_launch_target(gid, "Ep2", str(ep2))
    archive = tmp_path / "Title-2.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    assert api.inspect_archive(str(archive), gid)["library_folder"] == str(nested)
    info = api.inspect_archive(str(archive), gid, tid["id"])
    assert info["library_folder"] == str(second)
    assert info["old_folder"] == str(ep2.parent)
    assert api.inspect_archive(str(archive), gid, -1)["success"] is False
    update_game(gid, {"exe_path": str(tmp_path / "outside" / "Game.exe")})
    assert api.inspect_archive(str(archive), gid)["library_folder"] == str(first)
    result = api.install_archive(
        {"archive_path": str(archive), "library_folder": str(tmp_path / "unlisted")}
    )
    assert result["success"] is False
    assert "listed library folder" in result["error"]
    assert api.preview_install_destination(
        {"title": "Title", "library_folder": str(second)}
    )["destination"].startswith(str(second))


@pytest.mark.parametrize("label", ["Config", "Default"])
def test_inspect_names_other_targets_even_when_label_is_default(tmp_path, label):
    old = tmp_path / "old"
    old.mkdir()
    exe = old / "Game.exe"
    exe.write_bytes(b"old")
    gid = add_game("Title", str(exe))
    add_game_launch_target(gid, label, str(old / "Config.exe"))
    archive = tmp_path / "Title-2.0.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    assert Api().inspect_archive(str(archive), gid)["own_targets_inside"] == [label]


def _run_update_check(api, *args):
    import time

    assert api.check_all_updates(*args)["success"] is True
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)


def _set_cover(game_id: int, cover: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE games SET cover_image_path = ? WHERE id = ?", (cover, game_id))
    conn.commit()
    conn.close()


@pytest.mark.parametrize(
    ("thread_metadata", "expected_cover", "changed", "previous"),
    [
        (
            {"success": True, "cover_image": "https://img/new.jpg"},
            "https://img/new.jpg",
            True,
            {"cover_image_path": "https://img/old.jpg"},
        ),
        (
            {"success": True, "cover_image": "https://img/old.jpg"},
            "https://img/old.jpg",
            False,
            {},
        ),
        ({"success": True, "cover_image": ""}, "https://img/old.jpg", False, {}),
        ({"success": False, "error": "blocked"}, "https://img/old.jpg", False, {}),
    ],
)
def test_refresh_info_replaces_only_a_different_thread_cover(
    monkeypatch, thread_metadata, expected_cover, changed, previous
):
    api = Api()
    url = "https://f95zone.to/threads/cover.7/"
    game_id = add_game("Cover", "/tmp/c.sh", f95_url=url, version="1.0")
    assert game_id is not None
    _set_cover(game_id, "https://img/old.jpg")

    fetch = MagicMock(return_value=thread_metadata)
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch)
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(urls[0], {"success": True, "version": "1.0"}) and {}
        ),
    )

    _run_update_check(api, [game_id], True)

    status = api.get_update_status()
    assert status["refresh_info"] is True
    assert fetch.call_count == 1
    assert get_all_games()[0]["cover_image_path"] == expected_cover
    entry = cast(list[dict[str, object]], status["results"])[0]
    assert entry["info_changed"] is changed
    assert entry["previous"] == previous
    assert "cover_changed" not in entry and "previous_cover" not in entry


def test_normal_update_check_never_overwrites_cover(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/cover.8/"
    game_id = add_game("Cover", "/tmp/c.sh", f95_url=url, version="1.0")
    assert game_id is not None
    _set_cover(game_id, "https://img/old.jpg")
    fetch = MagicMock(
        return_value={"success": True, "cover_image": "https://img/new.jpg"}
    )
    monkeypatch.setattr(api.scraper, "get_thread_metadata", fetch)
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(urls[0], {"success": True, "version": "1.0"}) and {}
        ),
    )

    _run_update_check(api)

    status = api.get_update_status()
    assert status["refresh_info"] is False
    assert fetch.call_count == 0
    assert get_all_games()[0]["cover_image_path"] == "https://img/old.jpg"
    entry = cast(list[dict[str, object]], status["results"])[0]
    assert "info_changed" not in entry and "previous" not in entry


@pytest.mark.parametrize("reuse_page", [False, True])
def test_refresh_info_records_previous_values_for_a_mixed_run(monkeypatch, reuse_page):
    api = Api()
    urls = {
        "all": "https://f95zone.to/threads/all.11/",
        "rating": "https://f95zone.to/threads/rating.12/",
        "none": "https://f95zone.to/threads/none.13/",
        "baseline": "https://f95zone.to/threads/baseline.14/",
    }
    ids = {
        name: add_game(name, f"/tmp/{name}.sh", f95_url=url, version="1.0")
        for name, url in urls.items()
    }
    assert all(game_id is not None for game_id in ids.values())
    all_id, rating_id, none_id, baseline_id = (int(str(ids[name])) for name in urls)
    _set_cover(all_id, "https://img/old.jpg")
    _ = update_game(
        all_id,
        {
            "tags": "3dcg, my-pick",
            "f95_tags": "3dcg",
            "rating": "4.1/5 (30 reviews)",
            "rating_count": 30,
            "rating_updated_at": "2026-01-01T00:00:00+00:00",
        },
    )
    _ = update_game(rating_id, {"tags": "rpg", "f95_tags": "rpg"})
    _ = update_game(none_id, {"tags": "vn", "f95_tags": "vn", "rating": "4.0/5"})
    # Edited tags with no baseline: only the baseline is recorded.
    _ = update_game(baseline_id, {"tags": "3dcg", "tags_user_edited": True})

    pages = {
        urls["all"]: {
            "success": True,
            "cover_image": "https://img/new.jpg",
            "tags": ["3dcg", "sandbox"],
            "rating": 4.6,
            "rating_count": "120 reviews",
        },
        urls["rating"]: {"success": True, "tags": ["rpg"], "rating": 3.2},
        urls["none"]: {"success": True, "tags": ["vn"], "rating": 4.0},
        urls["baseline"]: {"success": True, "tags": ["3dcg", "rpg"]},
    }
    monkeypatch.setattr(api.scraper, "get_thread_metadata", lambda url: pages[url])

    def batch(batch_urls, callback):
        for url in batch_urls:
            result = {"success": True, "version": "1.0"}
            if reuse_page and url == urls["all"]:
                result.update(
                    pages[url], thread_main_post_checked_at="2026-02-01T00:00:00Z"
                )
            callback(url, result)
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", batch)
    _run_update_check(api, list(ids.values()), True)

    entries = {
        int(str(entry["id"])): entry
        for entry in cast(list[dict[str, object]], api.get_update_status()["results"])
    }
    assert entries[all_id]["info_changed"] is True
    assert entries[all_id]["previous"] == {
        "cover_image_path": "https://img/old.jpg",
        "tags": "3dcg, my-pick",
        "f95_tags": "3dcg",
        # Undo also puts back the (never written) tag edit record.
        "tag_edits": "",
        "rating": "4.1/5 (30 reviews)",
        "rating_count": 30,
        "rating_updated_at": "2026-01-01T00:00:00+00:00",
    }
    assert entries[rating_id]["info_changed"] is True
    assert entries[rating_id]["previous"] == {
        "rating": "",
        "rating_count": None,
        "rating_updated_at": "",
    }
    assert entries[none_id]["info_changed"] is False
    assert entries[none_id]["previous"] == {}
    assert entries[baseline_id]["info_changed"] is False
    assert entries[baseline_id]["previous"] == {"f95_tags": None}

    games = {int(str(g["id"])): g for g in get_all_games()}
    assert games[all_id]["tags"] == "3dcg, sandbox, my-pick"
    assert games[all_id]["f95_tags"] == "3dcg, sandbox"
    assert games[all_id]["rating"] == "4.6/5 (120 reviews)"
    assert games[all_id]["rating_count"] == 120
    assert games[all_id]["cover_image_path"] == "https://img/new.jpg"
    assert games[baseline_id]["tags"] == "3dcg"
    assert games[baseline_id]["f95_tags"] == "3dcg, rpg"
    assert games[baseline_id]["tags_user_edited"] == 1

    # Undo restores every changed field, the NULL baseline and rating_count included.
    for game_id, entry in entries.items():
        _ = api.update_game(game_id, cast(dict[str, object], entry["previous"]))
    games = {int(str(g["id"])): g for g in get_all_games()}
    assert games[all_id]["tags"] == "3dcg, my-pick"
    assert games[all_id]["f95_tags"] == "3dcg"
    assert games[all_id]["rating"] == "4.1/5 (30 reviews)"
    assert games[all_id]["rating_count"] == 30
    assert games[all_id]["cover_image_path"] == "https://img/old.jpg"
    assert games[rating_id]["rating"] == ""
    assert games[rating_id]["rating_count"] is None
    assert games[baseline_id]["f95_tags"] is None


def test_cancelled_refresh_keeps_written_results(monkeypatch):
    api = Api()
    first = "https://f95zone.to/threads/first.15/"
    second = "https://f95zone.to/threads/second.16/"
    first_id = add_game("First", "/tmp/1.sh", f95_url=first, version="1.0")
    second_id = add_game("Second", "/tmp/2.sh", f95_url=second, version="1.0")
    assert first_id is not None and second_id is not None
    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda url: {"success": True, "rating": 4.5},
    )

    def batch(batch_urls, callback):
        callback(batch_urls[0], {"success": True, "version": "1.0"})
        _ = api.cancel_update_check()
        callback(batch_urls[1], {"success": True, "version": "1.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", batch)
    _run_update_check(api, [first_id, second_id], True)

    status = api.get_update_status()
    assert status["outcome"] == "cancelled"
    results = cast(list[dict[str, object]], status["results"])
    assert [entry["id"] for entry in results] == [first_id]
    assert results[0]["info_changed"] is True
    ratings = {g["id"]: g["rating"] for g in get_all_games()}
    assert ratings == {first_id: "4.5/5", second_id: ""}


def test_refresh_info_leaves_out_ryuugames_only_games(monkeypatch):
    from core.database import replace_game_links

    api = Api()
    monkeypatch.setattr(api, "_catalog_enabled", lambda: True)
    ryuu_id = add_game("Ryuu", "/tmp/r.sh", version="1.0")
    assert ryuu_id is not None
    replace_game_links(ryuu_id, "page", [{"url": "https://www.ryuugames.com/?p=42"}])
    monkeypatch.setattr(api.scraper, "check_versions", lambda urls, callback: {})

    result = api.check_all_updates([ryuu_id], True)
    assert result["success"] is True and result["total"] == 0
    _run_update_check_wait(api)
    assert api.get_update_status()["results"] == []


def test_refresh_info_queues_only_f95_games(monkeypatch):
    api = Api()
    f95_id = add_game("F95", "/tmp/a.sh", f95_url="https://f95zone.to/threads/a.9/")
    local_id = add_game("Local", "/tmp/b.sh")
    assert f95_id is not None and local_id is not None
    monkeypatch.setattr(api, "_catalog_enabled", lambda: True)
    seen: list[list[str]] = []

    def batch(urls, callback):
        seen.append(list(urls))
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", batch)
    result = api.check_all_updates([f95_id, local_id], True)
    assert result["success"] is True and result["total"] == 1
    _run_update_check_wait(api)
    assert seen == [["https://f95zone.to/threads/a.9/"]]


def _run_update_check_wait(api) -> None:
    import time

    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)


def test_api_install_archive_update_returns_launch_candidates(tmp_path):
    api = Api()
    library = tmp_path / "lib"
    update_setting("library_folder", str(library))
    old_dir = library / "Game"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None

    archive = tmp_path / "Game-2.0.zip"
    _write_archive(archive, {"PC/Game/Game.exe": b"a", "Mac/Game/Game.exe": b"b"})
    options = {
        "archive_path": str(archive),
        "game_id": game_id,
        "library_folder": str(library),
        "pattern": "{title}",
        "title": "Other",
        "version": "2.0",
    }
    result = api.install_archive(options)
    assert result["success"] is False
    assert result["error_code"] == "no_launcher_chosen"
    assert sorted(cast(list[str], result["launch_candidates"])) == [
        "Mac/Game/Game.exe",
        "PC/Game/Game.exe",
    ]
    assert old_exe.read_text() == "old"

    chosen = api.install_archive({**options, "exe_relpath": "PC/Game/Game.exe"})
    assert chosen["success"] is True
    game = next(g for g in get_all_games() if g["id"] == game_id)
    assert str(game["exe_path"]).endswith(os.path.join("PC", "Game", "Game.exe"))


def _outside_setup(tmp_path, monkeypatch, exe_rel, *, pattern="{title}", version="0.4"):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path / "data"))
    lib = tmp_path / "lib"
    lib.mkdir()
    update_setting("library_folder", str(lib))
    update_setting("library_folder_pattern", pattern)
    archive = tmp_path / "Game-2.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"new")
    exe = tmp_path / exe_rel
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("old")
    gid = add_game("Title", str(exe), version=version, developer="Dev")
    return archive, gid, lib


def test_inspect_archive_suggests_folder_by_pattern_suffix(tmp_path, monkeypatch):
    archive, gid, _lib = _outside_setup(
        tmp_path,
        monkeypatch,
        "InProgress/Dev/Title/0.4/Game.exe",
        pattern="{creator}/{title}/{version}",
    )
    info = Api().inspect_archive(str(archive), gid)
    assert info["outside_library_folders"] is True
    assert info["suggested_library_folder"] == str(tmp_path / "InProgress")


def test_inspect_archive_suggests_parent_when_pattern_differs(tmp_path, monkeypatch):
    archive, gid, _lib = _outside_setup(
        tmp_path, monkeypatch, "InProgress/Odd/Game.exe"
    )
    info = Api().inspect_archive(str(archive), gid)
    assert info["outside_library_folders"] is True
    assert info["suggested_library_folder"] == str(tmp_path / "InProgress")


def test_inspect_archive_refuses_home_suggestion(tmp_path, monkeypatch):
    archive, gid, _lib = _outside_setup(tmp_path, monkeypatch, "home/Title/Game.exe")
    info = Api().inspect_archive(str(archive), gid)
    assert info["outside_library_folders"] is True
    assert info["suggested_library_folder"] == ""


def test_inspect_archive_refuses_downloads_suggestion(tmp_path, monkeypatch):
    archive, gid, _lib = _outside_setup(
        tmp_path, monkeypatch, "home/Downloads/Title/Game.exe"
    )
    info = Api().inspect_archive(str(archive), gid)
    assert info["outside_library_folders"] is True
    assert info["suggested_library_folder"] == ""


def test_inspect_archive_game_inside_library_has_no_suggestion(tmp_path, monkeypatch):
    archive, gid, _lib = _outside_setup(tmp_path, monkeypatch, "lib/Title/Game.exe")
    info = Api().inspect_archive(str(archive), gid)
    assert info["outside_library_folders"] is False
    assert info["suggested_library_folder"] == ""


def test_urm_refuses_running_moving_or_uninstalling_game(monkeypatch, tmp_path):
    folder = tmp_path / "RenPy"
    (folder / "renpy").mkdir(parents=True)
    (folder / "game").mkdir()
    source = tmp_path / "mod.rpa"
    source.write_bytes(b"mod")
    update_setting("urm_rpa_path", str(source))
    game_id = add_game("RenPy", str(folder / "game.exe"))
    assert game_id is not None
    api = Api()
    installed = folder / "game" / "0x52_URM.rpa"

    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    result = api.set_urm_installed(game_id, True)
    assert result["success"] is False and "Close the game" in str(result["error"])
    monkeypatch.setattr(api, "get_running_games", lambda: [])
    for reason in ("This game is being moved.", "This game is being uninstalled."):
        monkeypatch.setattr(api, "_game_files_busy_reason", lambda _gid, r=reason: r)
        assert api.set_urm_installed(game_id, True) == {
            "success": False,
            "error": reason,
        }
    assert not installed.exists()
    monkeypatch.setattr(api, "_game_files_busy_reason", lambda _gid: "")
    assert api.set_urm_installed(game_id, True)["installed"] is True


def _mock_lc_checks(monkeypatch, *, feed=(), pages=None, available=True, catalog=None):
    from core import extension_bridge

    urls = []

    def fetch(url, *, site):
        assert site == "lc"
        urls.append(url)
        if "/latest-updates/api?" in url:
            body = json.dumps(
                {"status": "ok", "result": {"items": list(feed), "hasMore": False}}
            )
        else:
            assert pages is not None and url in pages
            body = pages[url]
        return extension_bridge.BridgeResponse(200, url, body)

    monkeypatch.setattr(
        extension_bridge,
        "is_available",
        lambda *, site="f95": site == "lc" and available,
    )
    monkeypatch.setattr(extension_bridge, "fetch", fetch)
    monkeypatch.setattr("core.game_lookup.lc_thread_entries", lambda ids: catalog or {})
    return urls


def _lc_test_item(thread_id, version, timestamp=1794268800, *prefixes):
    return {
        "id": thread_id,
        "node_id": 6,
        "version": version,
        "timestamp": timestamp,
        "badges": [{"name": name} for name in prefixes],
    }


def test_bulk_lc_feed_and_catalog_respect_activation(monkeypatch):
    api = Api()
    feed_game = add_game(
        "LC feed", "", lc_url="https://lewdcorner.com/threads/1/", version="0.5"
    )
    catalog_game = add_game(
        "LC catalog", "/game", lc_url="https://lewdcorner.com/threads/2/", version="0.5"
    )
    f95_url = "https://f95zone.to/threads/30/"
    off = add_game(
        "LC off",
        "/off",
        f95_url,
        lc_url="https://lewdcorner.com/threads/3/",
        lc_mode="off",
    )
    calls = _mock_lc_checks(
        monkeypatch,
        feed=[
            _lc_test_item(1, "0.6", 1794268800, "Completed"),
            _lc_test_item(3, "9.9"),
        ],
        catalog={"2": {"version": "0.5", "ts": 1794096000, "tier": "Free"}},
    )
    f95 = MagicMock(
        side_effect=lambda urls, callback: (
            callback(urls[0], {"success": True, "version": "0.6"}) and {}
        )
    )
    monkeypatch.setattr(api.scraper, "check_versions", f95)
    monkeypatch.setattr("threading.Thread", _InlineThread)

    assert api.check_all_updates()["total"] == 3
    status = api.get_update_status()
    assert (status["total"], status["checked"], status["outcome"]) == (
        3,
        3,
        "completed",
    )
    assert len(calls) == 1 and "/latest-updates/api?" in calls[0]
    assert f95.call_args.args[0] == [f95_url]
    results = {result["id"]: result for result in status["results"]}
    assert results[feed_game]["latest_site"] == "lc"
    assert results[feed_game]["latest_version"] == "0.6"
    assert results[feed_game]["newly_finished"]
    assert results[catalog_game]["latest_version"] == "0.5"
    assert results[off]["latest_site"] == "f95"
    stored = {game["id"]: game for game in get_all_games()}
    assert stored[feed_game]["thread_completed"]
    assert stored[catalog_game]["lc_latest_version"] == "0.5"
    assert stored[off]["lc_latest_version"] == ""


def test_bulk_lc_missing_extension_errors_and_automatic_postpone(monkeypatch):
    api = Api()
    fresh = add_game(
        "Free", "/game", lc_url="https://lewdcorner.com/threads/1/", version="0.5"
    )
    premium = add_game("Plus", "", lc_url="https://lewdcorner.com/threads/2/")
    atlas = add_game("Atlas", "", lc_url="https://lewdcorner.com/threads/3/")
    calls = _mock_lc_checks(
        monkeypatch,
        available=False,
        catalog={
            "1": {"version": "0.6", "ts": 1794096000, "tier": "Free"},
            # A Plus thread whose page the builder has not read for its date yet.
            "2": {"version": "", "tier": "Premium"},
            "3": {"version": "0.2", "tier": "Free", "origin": "import"},
        },
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert _automatic_check(api, monkeypatch)
    automatic = api.get_update_status()
    assert automatic["outcome"] == "completed"
    assert [result["id"] for result in automatic["results"]] == [fresh]
    assert get_setting("last_update_check")
    assert not _automatic_check(api, monkeypatch)
    assert api.check_all_updates()["success"]
    results = {result["id"]: result for result in api.get_update_status()["results"]}
    assert results[fresh]["latest_version"] == "0.6"
    for game_id in (premium, atlas):
        assert results[game_id]["error_code"] == "lc_extension_unavailable"
        assert (
            results[game_id]["error"]
            == "Connect the browser extension to check LewdCorner Plus games"
        )
        assert (
            next(game for game in get_all_games() if game["id"] == game_id)[
                "lc_latest_version"
            ]
            == ""
        )
    assert calls == []


def test_bulk_lc_plus_baseline_read_once(monkeypatch):
    api = Api()
    url = "https://lewdcorner.com/threads/900/"
    add_game("Plus", "/game", lc_url=url, version="0.4")
    calls = _mock_lc_checks(
        monkeypatch,
        pages={url: '<dl data-field="Version"><dd>0.5</dd></dl>'},
        catalog={"900": {"version": "", "tier": "Premium"}},
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    for _ in range(2):
        assert api.check_all_updates()["success"]
        assert api.get_update_status()["results"][0]["latest_version"] == "0.5"
    assert calls.count(url) == 1
    assert sum("/latest-updates/api?" in url for url in calls) == 2
    assert get_all_games()[0]["lc_latest_at"] == ""


@pytest.mark.parametrize(
    ("f95", "lc", "available", "winner", "has_update"),
    [
        ("0.5", "0.6", True, "lc", True),
        ("0.6", "0.5", True, "f95", False),
        ("0.6", "0.5", False, "f95", False),
    ],
)
def test_bulk_lc_and_f95_emit_one_winning_result(
    monkeypatch, f95, lc, available, winner, has_update
):
    api = Api()
    url = "https://f95zone.to/threads/9/"
    add_game(
        "Both sites",
        "/game",
        url,
        version=f95 if winner == "f95" else "0.5",
        lc_url="https://lewdcorner.com/threads/1/",
        lc_mode="on",
    )
    lc_time = 1794268800 if winner == "lc" else 1794096000
    _mock_lc_checks(
        monkeypatch, available=available, feed=[_lc_test_item(1, lc, lc_time)]
    )
    f95_catalog = {"9": {"version": f95, "ts": 1794182400}}
    monkeypatch.setattr("core.game_lookup.f95_thread_entries", lambda ids: f95_catalog)
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: callback(url, {"success": True, "version": f95}) and {},
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    api.set_window_focused(False)
    assert api.check_all_updates()["success"]
    (result,) = api.get_update_status()["results"]
    assert result["latest_site"] == winner
    assert result["latest_version"] == (lc if winner == "lc" else f95)
    assert result["has_update"] == has_update and not result["error"]
    assert bool(result.get("note")) is (not available)
    if has_update:
        sender.assert_called_once_with("1 game update", "Both sites")
    else:
        sender.assert_not_called()


def test_bulk_lc_completion_survives_f95_page_without_completed_prefix(monkeypatch):
    api = Api()
    f95_url = "https://f95zone.to/threads/9/"
    game_id = add_game(
        "Wishlist",
        "",
        f95_url,
        lc_url="https://lewdcorner.com/threads/1/",
        lc_mode="on",
    )
    _mock_lc_checks(
        monkeypatch, feed=[_lc_test_item(1, "1.1", 1794268800, "Completed")]
    )
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(
                f95_url, {"success": True, "version": "1.1", "thread_completed": False}
            )
            and {}
        ),
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    (result,) = api.get_update_status()["results"]
    assert result["id"] == game_id and result["newly_finished"]
    assert get_all_games()[0]["thread_completed"]


def _bulk_check(api, monkeypatch, feed, f95_url="", f95_completed=False):
    _mock_lc_checks(monkeypatch, feed=feed)
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(
                f95_url,
                {"success": True, "version": "1.1", "thread_completed": f95_completed},
            )
            and {}
        ),
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    return get_all_games()[0]


def test_both_sites_completion_clears_once_neither_site_has_the_prefix(monkeypatch):
    api = Api()
    f95_url = "https://f95zone.to/threads/9/"
    add_game(
        "Both", "", f95_url, lc_url="https://lewdcorner.com/threads/1/", lc_mode="on"
    )
    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.1", 1794268800, "Completed")], f95_url
    )
    assert (game["thread_completed"], game["lc_thread_completed"]) == (1, 1)
    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.2", 1794355200, "Ren'Py")], f95_url
    )
    assert (game["thread_completed"], game["lc_thread_completed"]) == (0, 0)


def test_both_sites_f95_completion_waits_for_an_lc_read_before_clearing(monkeypatch):
    api = Api()
    f95_url = "https://f95zone.to/threads/9/"
    add_game(
        "Both", "", f95_url, lc_url="https://lewdcorner.com/threads/1/", lc_mode="on"
    )
    assert api._update_thread_edit_metadata_for_url(f95_url, {"thread_completed": True})
    # No LC read yet: LC may still have the prefix.
    _ = api._update_thread_edit_metadata_for_url(f95_url, {"thread_completed": False})
    assert get_all_games()[0]["thread_completed"] == 1
    # The LC read without the prefix does not clear a game with an F95 thread...
    _mock_lc_checks(monkeypatch, feed=[_lc_test_item(1, "1.1", 1794268800, "Ren'Py")])
    monkeypatch.setattr(api.scraper, "check_versions", lambda urls, callback: {})
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    assert (
        get_all_games()[0]["thread_completed"],
        get_all_games()[0]["lc_thread_completed"],
    ) == (1, 0)
    # ...the next F95 read without it does.
    _ = api._update_thread_edit_metadata_for_url(f95_url, {"thread_completed": False})
    assert get_all_games()[0]["thread_completed"] == 0


def test_lc_only_completion_clears_on_a_live_read_without_the_prefix(monkeypatch):
    api = Api()
    add_game("LC only", "", lc_url="https://lewdcorner.com/threads/1/")
    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.1", 1794268800, "Completed")]
    )
    assert game["thread_completed"] == 1
    # A feed item without prefix data says nothing about completion.
    game = _bulk_check(api, monkeypatch, [_lc_test_item(1, "1.2", 1794355200)])
    assert (game["thread_completed"], game["lc_thread_completed"]) == (1, 1)
    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.3", 1794441600, "Ren'Py")]
    )
    assert (game["thread_completed"], game["lc_thread_completed"]) == (0, 0)


@pytest.mark.parametrize("has_f95", [False, True])
def test_older_lc_feed_version_does_not_clear_completion(monkeypatch, has_f95):
    api = Api()
    f95_url = "https://f95zone.to/threads/9/" if has_f95 else ""
    add_game(
        "Game", "", f95_url, lc_url="https://lewdcorner.com/threads/1/", lc_mode="on"
    )
    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.2", 1794355200, "Completed")], f95_url
    )
    assert game["thread_completed"] == 1

    game = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.1", 1794268800, "Ren'Py")], f95_url
    )
    assert game["lc_latest_version"] == "1.2"
    assert game["thread_completed"] == 1
    assert game["lc_thread_completed"] == 1


def test_changing_the_lc_thread_forgets_its_completion(monkeypatch):
    api = Api()
    game_id = add_game("LC only", "", lc_url="https://lewdcorner.com/threads/1/")
    _ = _bulk_check(
        api, monkeypatch, [_lc_test_item(1, "1.1", 1794268800, "Completed")]
    )
    assert update_game(game_id, {"lc_url": "https://lewdcorner.com/threads/2/"})
    assert get_all_games()[0]["lc_thread_completed"] is None


@pytest.mark.parametrize("has_f95", [False, True])
def test_single_check_uses_lc_thread_page_from_either_url(monkeypatch, has_f95):
    api = Api()
    lc_url = "https://lewdcorner.com/threads/1/"
    f95_url = "https://f95zone.to/threads/9/" if has_f95 else ""
    add_game("Game", "", f95_url, lc_url=lc_url, lc_mode="on", version="0.5")
    calls = _mock_lc_checks(
        monkeypatch,
        pages={
            lc_url: """
        <h1 class="p-title-value"><span class="label">Completed</span>Game</h1>
        <dl data-field="version"><dd>0.6</dd></dl>
    """
        },
        catalog={"1": {"version": "0.6", "ts": 1794268800, "tier": "Free"}},
    )
    f95 = MagicMock(
        return_value={"success": True, "version": "0.5", "thread_completed": False}
    )
    monkeypatch.setattr(api.scraper, "get_thread_version", f95)
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries",
        lambda ids: {"9": {"version": "0.5", "ts": 1794096000}},
    )
    result = _check_saved_thread(
        api, f95_url or "https://lewdcorner.com/threads/game.1/"
    )
    assert result["success"], result
    assert (result["version"], result["latest_site"], result["newly_finished"]) == (
        "0.6",
        "lc",
        True,
    )
    assert get_all_games()[0]["thread_completed"]
    assert calls == [lc_url]
    if has_f95:
        f95.assert_called_once_with(f95_url, include_metadata=True)
        assert _check_saved_thread(api, lc_url)["latest_site"] == "lc"
    else:
        f95.assert_not_called()


@pytest.mark.parametrize(
    ("entry", "usable"),
    [
        ({"version": "0.6", "tier": "Free"}, True),
        ({"version": "0.6", "tier": "Premium"}, True),
        ({"version": "", "tier": "Premium"}, False),
        ({"version": "0.6", "tier": "Premium", "origin": "import"}, False),
    ],
    ids=["free", "premium", "premium-without-version", "imported-premium"],
)
def test_single_lc_without_extension_uses_a_usable_catalog_entry(
    monkeypatch, entry, usable
):
    api = Api()
    url = "https://lewdcorner.com/threads/1/"
    add_game("Game", "/game", lc_url=url, version="0.5")
    calls = _mock_lc_checks(monkeypatch, available=False, catalog={"1": entry})
    result = _check_saved_thread(api, url)
    if usable:
        assert (
            result["success"] and result["has_update"] and result["latest_site"] == "lc"
        )
    else:
        assert (
            not result["success"] and result["error_code"] == "lc_extension_unavailable"
        )
        assert (
            result["error"]
            == "Connect the browser extension to check LewdCorner Plus games"
        )
    assert calls == []


def test_single_lc_page_login_error_falls_back_to_free_catalog(monkeypatch):
    api = Api()
    url = "https://lewdcorner.com/threads/1/"
    add_game("Game", "/game", lc_url=url, version="0.5")
    calls = _mock_lc_checks(
        monkeypatch,
        pages={url: '<html data-template="login"></html>'},
        catalog={"1": {"version": "0.6", "ts": 1794268800, "tier": "Free"}},
    )
    result = _check_saved_thread(api, url)
    assert result["success"] and result["version"] == "0.6" and result["has_update"], (
        result
    )
    assert "Sign in to LewdCorner" in str(result["note"])
    assert calls == [url]
    assert get_all_games()[0]["lc_latest_version"] == "0.6"


# 13 October 2026 at 00:00 UTC, the day-only date of a Plus listing.
OCT_13 = 1791849600


def test_bulk_plus_game_without_extension_uses_the_catalog_version(monkeypatch):
    api = Api()
    game_id = add_game(
        "Acmesia",
        "/game",
        lc_url="https://lewdcorner.com/threads/24724/",
        version="1.10",
    )
    calls = _mock_lc_checks(
        monkeypatch,
        available=False,
        catalog={
            "24724": {"version": "1.20", "ts": OCT_13, "tier": "Premium"},
        },
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    (result,) = api.get_update_status()["results"]
    assert result["id"] == game_id
    assert (result["latest_version"], result["latest_site"]) == ("1.20", "lc")
    assert result["has_update"] and not result["error"]
    assert calls == []


def test_bulk_plus_feed_item_wins_over_the_catalog_version(monkeypatch):
    api = Api()
    add_game(
        "Acmesia",
        "/game",
        lc_url="https://lewdcorner.com/threads/24724/",
        version="1.20",
    )
    item = {
        **_lc_test_item(24724, "1.21", OCT_13 + 86400),
        "node_id": 119,
        "is_premium": True,
    }
    _mock_lc_checks(
        monkeypatch,
        feed=[item],
        catalog={
            "24724": {"version": "1.20", "ts": OCT_13, "tier": "Premium"},
        },
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    (result,) = api.get_update_status()["results"]
    assert result["latest_version"] == "1.21" and result["has_update"]


def test_same_day_f95_version_beats_a_day_only_plus_catalog_date(monkeypatch):
    api = Api()
    url = "https://f95zone.to/threads/9/"
    add_game(
        "Both sites",
        "/game",
        url,
        version="0.6",
        lc_url="https://lewdcorner.com/threads/24724/",
        lc_mode="on",
    )
    _mock_lc_checks(
        monkeypatch,
        available=False,
        catalog={
            "24724": {"version": "0.6", "ts": OCT_13, "tier": "Premium"},
        },
    )
    # F95 posted 0.7 on the same day at 14:00 UTC.
    f95_catalog = {"9": {"version": "0.7", "ts": OCT_13 + 14 * 3600}}
    monkeypatch.setattr("core.game_lookup.f95_thread_entries", lambda ids: f95_catalog)
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            callback(url, {"success": True, "version": "0.7"}) and {}
        ),
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert api.check_all_updates()["success"]
    (result,) = api.get_update_status()["results"]
    assert (result["latest_site"], result["latest_version"]) == ("f95", "0.7")
    assert result["has_update"]


def test_automatic_lc_only_plus_without_extension_still_postpones(monkeypatch):
    api = Api()
    add_game("Plus game", "", lc_url="https://lewdcorner.com/threads/5/")
    fetches = _mock_lc_checks(
        monkeypatch, available=False, catalog={"5": {"tier": "Premium"}}
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    assert _automatic_check(api, monkeypatch)
    status = api.get_update_status()
    assert (status["checked"], status["outcome"], status["results"]) == (
        1,
        "completed",
        [],
    )
    assert get_setting("last_update_check")
    assert not _automatic_check(api, monkeypatch)
    assert fetches == []


def test_import_check_includes_active_lc_only_games():
    api = Api()
    f95 = add_game("F95", "", "https://f95zone.to/threads/1/")
    lc_only = add_game("LC", "", lc_url="https://lewdcorner.com/threads/2/")
    lc_off = add_game(
        "LC off", "", lc_url="https://lewdcorner.com/threads/3/", lc_mode="off"
    )
    local = add_game("Local", "/local.sh")
    assert api._game_ids_with_version_source([f95, lc_only, lc_off, local]) == [
        f95,
        lc_only,
    ]


def _archived_library(off):
    active = add_game(
        "Active", "/a", f95_url="https://f95zone.to/threads/1/", version="0.7"
    )
    archived = add_game(
        "Archived", "/b", f95_url="https://f95zone.to/threads/2/", version="0.7"
    )
    update_game(
        archived, {"update_checks_off": True} if off else {"play_status": "Archived"}
    )
    return active, archived


@pytest.mark.parametrize(
    "call",
    [
        lambda api, ids: api.check_all_updates(),
        lambda api, ids: api.check_all_updates(automatic=True),
        lambda api, ids: api.check_all_updates(ids, skip_muted=True),
    ],
    ids=["check-all", "automatic", "sync"],
)
@pytest.mark.parametrize("off", [False, True])
def test_library_wide_checks_leave_out_archived_games(monkeypatch, call, off):
    api = Api()
    active, archived = _archived_library(off)
    monkeypatch.setattr("threading.Thread", _InlineThread)
    checked: list[str] = []

    def check(urls, callback):
        checked.extend(urls)
        for url in urls:
            callback(url, {"success": True, "version": "0.8"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    result = call(api, [active, archived])
    assert result["success"] and result["total"] == 1
    assert checked == ["https://f95zone.to/threads/1/"]
    assert [entry["id"] for entry in api.get_update_status()["results"]] == [active]


@pytest.mark.parametrize("off", [False, True])
def test_check_for_chosen_games_includes_archived_and_hides_its_update(
    monkeypatch, off
):
    api = Api()
    active, archived = _archived_library(off)
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)
    api.set_window_focused(False)

    def check(urls, callback):
        for url in urls:
            callback(url, {"success": True, "version": "0.8"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    result = api.check_all_updates([active, archived])
    assert result["success"] and result["total"] == 2
    by_id = {entry["id"]: entry for entry in api.get_update_status()["results"]}
    assert by_id[archived]["latest_version"] == "0.8"
    assert by_id[archived]["has_update"] is False
    assert by_id[archived]["archived"] is not off
    assert by_id[archived]["checks_off"] is off
    assert api.get_games_by_ids([archived])["games"][0]["latest_version"] == "0.8"
    assert by_id[active]["has_update"] is True
    assert by_id[active]["archived"] is False
    # Only the active game counts as a new update.
    sender.assert_called_once_with("1 game update", "Active")


@pytest.mark.parametrize("off", [False, True])
def test_single_check_of_archived_game_reports_no_update(monkeypatch, off):
    api = Api()
    _, archived = _archived_library(off)
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        MagicMock(return_value={"success": True, "version": "0.7.1"}),
    )
    result = _check_saved_thread(api, "https://f95zone.to/threads/2/")
    assert result["version"] == "0.7.1"
    assert result["has_update"] is False
    assert result["archived"] is not off
    assert result["checks_off"] is off
    assert result["changed_game_ids"] == [archived]
    full = {game["id"]: game for game in api.get_games()}
    assert full[archived]["update_checks_off"] is off
    assert api.get_games_by_ids([archived])["games"] == [full[archived]]
    assert (
        next(g for g in get_all_games() if g["id"] == archived)["latest_version"]
        == "0.7.1"
    )


def _bulk_page_result(monkeypatch, api, result):
    monkeypatch.setattr("threading.Thread", _InlineThread)

    def check(urls, callback):
        for url in urls:
            callback(url, {"success": True, "version": "0.8", **result})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)


@pytest.mark.parametrize(
    ("stored", "play_status", "read", "expected_state", "newly"),
    [
        ((0, 0), "Playing", (False, True), (0, 1), True),
        ((None, None), "Playing", (False, True), (0, 1), False),
        ((0, 1), "Playing", (False, True), (0, 1), False),
        ((0, 1), "Playing", (False, False), (0, 0), False),
        ((0, 0), "Archived", (False, True), (0, 1), False),
        ((0, 0), "Playing", (True, False), (1, 0), False),
    ],
    ids=["newly", "from-unknown", "stays", "revived", "archived", "on-hold"],
)
def test_bulk_page_read_stores_thread_states(
    monkeypatch, stored, play_status, read, expected_state, newly
):
    api = Api()
    game_id = add_game(
        "Thread", "/g", f95_url="https://f95zone.to/threads/40/", version="0.7"
    )
    update_game(
        game_id,
        {
            "thread_onhold": stored[0],
            "thread_abandoned": stored[1],
            "play_status": play_status,
        },
    )
    _bulk_page_result(
        monkeypatch,
        api,
        {
            "thread_completed": False,
            "thread_onhold": read[0],
            "thread_abandoned": read[1],
        },
    )
    assert api.check_all_updates([game_id])["success"]
    result = api.get_update_status()["results"][0]
    assert result["newly_abandoned"] is newly
    game = get_all_games()[0]
    assert (game["thread_onhold"], game["thread_abandoned"]) == expected_state


def test_version_only_check_keeps_thread_states(monkeypatch):
    api = Api()
    game_id = add_game(
        "Thread", "/g", f95_url="https://f95zone.to/threads/41/", version="0.7"
    )
    update_game(game_id, {"thread_onhold": 1, "thread_abandoned": 0})
    _bulk_page_result(monkeypatch, api, {})
    assert api.check_all_updates()["success"]
    game = get_all_games()[0]
    assert game["latest_version"] == "0.8"
    assert (game["thread_onhold"], game["thread_abandoned"]) == (1, 0)
    assert api.get_update_status()["results"][0]["newly_abandoned"] is False


def test_bulk_check_uses_f95_catalog_states(monkeypatch):
    api = Api()
    game_id = add_game(
        "Catalog", "/g", f95_url="https://f95zone.to/threads/42/", version="0.7"
    )
    update_game(game_id, {"thread_onhold": 0, "thread_abandoned": 0})
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries",
        lambda ids: {"42": {"thread_onhold": False, "thread_abandoned": True}},
    )
    _bulk_page_result(monkeypatch, api, {})
    assert api.check_all_updates()["success"]
    assert api.get_update_status()["results"][0]["newly_abandoned"] is True
    assert get_all_games()[0]["thread_abandoned"] == 1


def test_older_catalog_states_do_not_undo_a_page_read(monkeypatch):
    api = Api()
    game_id = add_game(
        "Stale", "/g", f95_url="https://f95zone.to/threads/44/", version="0.7"
    )
    # A page read found the Abandoned prefix after the catalog last read the thread.
    update_game(
        game_id,
        {
            "thread_onhold": 0,
            "thread_abandoned": 1,
            "thread_states_at": "2026-11-19T10:00:00Z",
        },
    )
    entry = {
        "thread_onhold": False,
        "thread_abandoned": False,
        "thread_states_seen_at": "2026-11-18T05:16:36Z",
    }
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries", lambda ids: {"44": entry}
    )
    _bulk_page_result(monkeypatch, api, {})
    assert api.check_all_updates()["success"]
    assert get_all_games()[0]["thread_abandoned"] == 1
    assert api.get_update_status()["results"][0]["newly_abandoned"] is False

    # Once the builder reads the thread again, its state applies.
    entry["thread_states_seen_at"] = "2026-11-20T05:00:00Z"
    assert api.check_all_updates()["success"]
    game = get_all_games()[0]
    assert game["thread_abandoned"] == 0
    assert game["thread_states_at"] == "2026-11-20T05:00:00Z"


@pytest.mark.parametrize("off", [False, True])
def test_single_check_reports_newly_abandoned(monkeypatch, off):
    api = Api()
    game_id = add_game(
        "Single", "/g", f95_url="https://f95zone.to/threads/43/", version="0.7"
    )
    update_game(game_id, {"thread_onhold": 0, "thread_abandoned": 0})
    monkeypatch.setattr(
        api.scraper,
        "get_thread_version",
        MagicMock(
            return_value={
                "success": True,
                "version": "0.8",
                "thread_completed": False,
                "thread_onhold": False,
                "thread_abandoned": True,
            }
        ),
    )
    update_game(game_id, {"update_checks_off": off})
    # A stale catalog entry never overwrites the page read.
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries",
        lambda ids: {"43": {"thread_onhold": False, "thread_abandoned": False}},
    )
    result = _check_saved_thread(api, "https://f95zone.to/threads/43/")
    assert result["newly_abandoned"] is not off
    assert not result["newly_finished"]
    assert get_all_games()[0]["thread_abandoned"] == 1


@pytest.mark.parametrize("off", [False, True])
def test_lc_feed_records_states_for_lc_only_games(monkeypatch, off):
    update_setting("lc_enabled", "true")
    api = Api()
    lc_only = add_game(
        "LC only", "/g", lc_url="https://lewdcorner.com/threads/5583/", version="0.5"
    )
    on_hold = add_game(
        "LC hold", "/g", lc_url="https://lewdcorner.com/threads/5584/", version="0.5"
    )
    no_prefixes = add_game(
        "LC none", "/g", lc_url="https://lewdcorner.com/threads/5585/", version="0.5"
    )
    for game_id in (lc_only, on_hold, no_prefixes):
        update_game(game_id, {"thread_onhold": 0, "thread_abandoned": 0})
    _mock_lc_checks(
        monkeypatch,
        feed=[
            _lc_test_item(5583, "0.6", 1794268800, "Abandoned"),
            _lc_test_item(5584, "0.6", 1794268800, "On Hold"),
            _lc_test_item(5585, "0.6"),
        ],
    )
    monkeypatch.setattr("threading.Thread", _InlineThread)
    update_game(lc_only, {"update_checks_off": off})
    assert api.check_all_updates([lc_only, on_hold, no_prefixes])["success"]
    results = {r["id"]: r for r in api.get_update_status()["results"]}
    stored = {
        g["id"]: (g["thread_onhold"], g["thread_abandoned"]) for g in get_all_games()
    }
    assert results[lc_only]["newly_abandoned"] is not off
    assert not results[lc_only]["newly_finished"]
    assert stored[lc_only] == (0, 1)
    assert results[on_hold]["newly_abandoned"] is False
    assert stored[on_hold] == (1, 0)
    assert stored[no_prefixes] == (0, 0)


def test_f95_decides_for_games_on_both_sites(monkeypatch):
    update_setting("lc_enabled", "true")
    api = Api()
    game_id = add_game(
        "Both",
        "/g",
        "https://f95zone.to/threads/44/",
        lc_url="https://lewdcorner.com/threads/5590/",
        version="0.5",
    )
    update_game(game_id, {"thread_onhold": 0, "thread_abandoned": 0})
    _mock_lc_checks(
        monkeypatch, feed=[_lc_test_item(5590, "0.6", 1794268800, "Abandoned")]
    )
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries",
        lambda ids: {"44": {"thread_onhold": False, "thread_abandoned": False}},
    )
    _bulk_page_result(monkeypatch, api, {})
    assert api.check_all_updates()["success"]
    result = api.get_update_status()["results"][0]
    assert result["newly_abandoned"] is False
    assert get_all_games()[0]["thread_abandoned"] == 0

    # Without F95 prefix data the LC read never undoes stored states...
    monkeypatch.setattr("core.game_lookup.f95_thread_entries", lambda ids: {})
    assert api.check_all_updates()["success"]
    assert api.get_update_status()["results"][0]["newly_abandoned"] is False
    assert get_all_games()[0]["thread_abandoned"] == 0

    # ...it only fills unknown ones, which never alerts.
    update_game(game_id, {"thread_onhold": None, "thread_abandoned": None})
    assert api.check_all_updates()["success"]
    assert api.get_update_status()["results"][0]["newly_abandoned"] is False
    assert get_all_games()[0]["thread_abandoned"] == 1


def test_bulk_notification_counts_newly_abandoned_game(monkeypatch):
    api = Api()
    game_id = add_game(
        "Echo", "/g", f95_url="https://f95zone.to/threads/45/", version="0.8"
    )
    update_game(
        game_id, {"latest_version": "0.8", "thread_onhold": 0, "thread_abandoned": 0}
    )
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    _bulk_page_result(
        monkeypatch,
        api,
        {"thread_completed": False, "thread_onhold": False, "thread_abandoned": True},
    )
    assert api.check_all_updates(automatic=True)["success"]
    sender.assert_called_once_with("1 game abandoned", "Echo")


def test_lc_page_states_never_decide_for_a_game_with_an_f95_thread(monkeypatch):
    update_setting("lc_enabled", "true")
    api = Api()
    # add_game starts a metadata fetch thread; it would outlive the test and
    # contact the real F95 site.
    monkeypatch.setattr(
        api, "_fetch_added_game_metadata", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr("core.game_lookup.f95_for_lc", lambda _lc_id: None)
    f95_entry = {
        "thread_onhold": False,
        "thread_abandoned": True,
        "thread_states_seen_at": "2025-11-18T05:00:00Z",
    }
    monkeypatch.setattr(
        "core.game_lookup.f95_thread_entries", lambda ids: {"61": dict(f95_entry)}
    )
    monkeypatch.setattr(
        "core.game_lookup.lc_thread_entries",
        lambda ids: {i: {"title": "LC"} for i in ids},
    )

    def stored(game_id):
        game = next(game for game in get_all_games() if game["id"] == game_id)
        return game["thread_onhold"], game["thread_abandoned"], game["thread_states_at"]

    # LC page states on a game with an F95 thread: F95's catalog entry decides.
    both = api.add_game(
        "Both",
        "",
        "https://f95zone.to/threads/61/",
        lc_url="https://lewdcorner.com/threads/71/",
        thread_onhold=False,
        thread_abandoned=False,
    )
    assert stored(both["id"]) == (0, 1, "2025-11-18T05:00:00Z")
    # LC page states on an LC-only game are a read made now.
    lc_only = api.add_game(
        "LC only",
        "",
        lc_url="https://lewdcorner.com/threads/72/",
        thread_onhold=True,
        thread_abandoned=False,
    )
    onhold, abandoned, read_at = stored(lc_only["id"])
    assert (onhold, abandoned) == (1, 0) and read_at > "2026-01-01"
    # Catalog states the caller passes keep the catalog's time.
    catalog = api.add_game(
        "Catalog",
        "",
        lc_url="https://lewdcorner.com/threads/73/",
        thread_onhold=False,
        thread_abandoned=True,
        thread_states_seen_at="2025-10-01T00:00:00Z",
    )
    assert stored(catalog["id"]) == (0, 1, "2025-10-01T00:00:00Z")


def test_single_game_check_accepts_ryuugames_and_rejects_games_without_a_version_source(
    monkeypatch,
):
    from core import database, game_lookup

    api = Api()
    ryuu = add_game("Ryuu", "/ryuu")
    dlsite = add_game("DLsite", "/dlsite")
    database.replace_game_links(
        ryuu,
        "user",
        [{"source": "ryuugames", "id": "42", "url": "https://www.ryuugames.com/?p=42"}],
    )
    database.replace_game_links(
        dlsite,
        "user",
        [
            {
                "source": "dlsite",
                "id": "RJ01",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html",
            }
        ],
    )
    read = MagicMock(return_value={"catalog_entry": {"version": "2.0"}})
    monkeypatch.setattr(game_lookup, "resolve_page", read)
    assert api.check_game_for_updates(999999)["error_code"] == "game_not_found"
    assert api.check_game_for_updates(dlsite)["error_code"] == "no_version_source"
    steam = add_game("Steam", "/steam")
    database.replace_game_links(
        steam,
        "user",
        [
            {
                "source": "steam",
                "id": "339800",
                "url": "https://store.steampowered.com/app/339800/",
            }
        ],
    )
    # Steam gives values only, never a version or a status.
    assert api.check_game_for_updates(steam)["error_code"] == "no_version_source"
    # Catalog off: the post is read live (design D6).
    from core import ryuugames

    offline = ryuugames.urlopen

    def live(request, timeout: float = 0):  # noqa: ANN001
        import io
        from email.message import Message

        answer = io.BytesIO(
            b'[{"id": 42, "title": {"rendered": "Ryuu (V3.0)"}, "modified_gmt": ""}]'
        )
        answer.headers = Message()  # type: ignore[attr-defined]
        answer.headers["Content-Type"] = "application/json"  # type: ignore[attr-defined]
        return answer

    monkeypatch.setattr(ryuugames, "urlopen", live)
    update_setting("catalog_enabled", "0")
    live_result = api.check_game_for_updates(ryuu)
    assert (live_result["version"], live_result["latest_site"]) == ("V3.0", "ryuugames")
    read.assert_not_called()
    # Catalog on and Ryuugames unreachable: the catalog version is used.
    monkeypatch.setattr(ryuugames, "urlopen", offline)
    update_setting("catalog_enabled", "1")
    result = api.check_game_for_updates(ryuu)
    assert result["success"] and result["has_update"]
    assert (result["version"], result["latest_site"]) == ("2.0", "ryuugames")
    read.assert_called_once_with("https://www.ryuugames.com/?p=42")


def test_single_check_of_a_vndb_only_game_reads_vndb(monkeypatch):
    from core import database, vndb

    asked: list[list[str]] = []

    def read_vns(ids, *, cancelled=None):  # noqa: ANN001
        _ = cancelled
        asked.append(list(ids))
        return vndb.VnReads(
            found={vid: vndb.parse_vn({"id": vid, "title": "Novel"}) for vid in ids}
        )

    monkeypatch.setattr(vndb, "read_vns", read_vns)
    api = Api()
    game_id = add_game("VN", "/vn")
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}],
    )
    result = api.check_game_for_updates(game_id)
    assert result["success"] is True and result["no_version"] is True
    assert result["note"] == "Checked VNDB; no version to compare."
    assert asked == [["v17"]]
    # A second single check reads again, whatever the 20-hour rule says.
    _ = api.check_game_for_updates(game_id)
    assert asked == [["v17"], ["v17"]]

    monkeypatch.setattr(
        vndb, "read_vns", lambda ids, cancelled=None: vndb.VnReads(failed=set(ids))
    )
    failed = api.check_game_for_updates(game_id)
    assert failed["success"] is False
    assert failed["error_code"] == "vndb_unreachable"


def test_a_bulk_check_with_a_vndb_only_game_completes(monkeypatch):
    """Live-values checkers add no result rows, so a game only they select
    must not count in the total (else the check never runs through)."""
    import time

    from core import database, vndb

    asked: list[list[str]] = []

    def read_vns(ids, *, cancelled=None):  # noqa: ANN001
        _ = cancelled
        asked.append(list(ids))
        return vndb.VnReads(
            found={vid: vndb.parse_vn({"id": vid, "title": "Novel"}) for vid in ids}
        )

    monkeypatch.setattr(vndb, "read_vns", read_vns)
    api = Api()
    game_id = add_game("VN", "/vn")
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}],
    )
    assert api.check_all_updates()["success"] is True
    deadline = time.monotonic() + 10
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    status = api.get_update_status()
    assert asked == [["v17"]]
    assert (status["total"], status["checked"]) == (0, 0)
    assert (status["outcome"], status["error"]) == ("completed", "")
    assert status["results"] == []


def test_source_health_bulk_cancel_single_and_skipped(monkeypatch, posted_events):
    import time

    from core import database, ryuugames, source_choices, vndb
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")

    api = Api()
    api.window = object()  # type: ignore[assignment]
    vn_id = add_game("VN Only", "")
    assert vn_id is not None
    database.replace_game_links(
        vn_id,
        "user",
        [{"source": "vndb", "id": "v21", "url": "https://vndb.org/v21"}],
    )
    ryuu_id = add_game("Ryuu Only", "")
    assert ryuu_id is not None
    database.replace_game_links(
        ryuu_id,
        "user",
        [{"source": "ryuugames", "id": "21", "url": "https://www.ryuugames.com/?p=21"}],
    )

    # 1. Local only skips all providers and records no failure.
    database.update_setting("local_only", "true")
    source_choices.forget_policy()
    res_local = api.check_all_updates(automatic=True)
    assert res_local["success"] is False
    assert database.get_source_health() == []
    database.update_setting("local_only", "false")
    source_choices.forget_policy()

    # 2. Turned-off VNDB records no VNDB failure.
    database.update_setting("sources_off", '["vndb"]')
    source_choices.forget_policy()
    monkeypatch.setattr(
        ryuugames,
        "post_versions",
        lambda ids: ryuugames.PostVersions(
            found={pid: ryuugames.PostVersion("V1.0", "") for pid in ids}
        ),
    )
    assert api.check_all_updates()["success"] is True
    deadline = time.monotonic() + 10
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert all(row["site"] != "vndb" for row in database.get_source_health())
    database.update_setting("sources_off", "[]")
    source_choices.forget_policy()

    # 3. Bulk check records VNDB 429, exposes source_failures, posts wlib-source-health with pending=True.
    posted_events.clear()
    monkeypatch.setattr(
        vndb,
        "read_vns",
        lambda ids, cancelled=None: vndb.VnReads(
            failed=set(ids),
            rate_limited=True,
            http_status=429,
            error_code="rate_limited",
        ),
    )
    assert api.check_all_updates()["success"] is True
    deadline = time.monotonic() + 10
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    status = api.get_update_status()
    assert any(
        item["site"] == "vndb" and item["state"] == "cooldown"
        for item in status["source_failures"]
    )
    health_events = [
        detail for name, detail in posted_events if name == "wlib-source-health"
    ]
    assert health_events and health_events[-1] == {"pending": True}

    # mark_source_health_seen clears pending and posts pending=False.
    posted_events.clear()
    seen_res = api.mark_source_health_seen()
    assert seen_res["success"] is True
    assert api.get_source_health()["pending"] is False
    assert ("wlib-source-health", {"pending": False}) in posted_events

    # 4. Single-game check records failure without setting pending and returns site + error_code.
    database.update_setting("catalog_enabled", "0")
    monkeypatch.setattr(
        ryuugames,
        "post_versions",
        lambda ids: ryuugames.PostVersions(
            failed=set(ids), error_code="ryuugames_unreachable"
        ),
    )
    single_ryuu = api.check_game_for_updates(ryuu_id)
    assert single_ryuu["success"] is False
    assert single_ryuu["site"] == "ryuugames"
    assert single_ryuu["error_code"] == "ryuugames_unreachable"
    assert api.get_source_health()["pending"] is False

    single_vn = api.check_game_for_updates(vn_id)
    assert single_vn["success"] is False
    assert single_vn["site"] == "vndb"
    assert single_vn["error_code"] == "rate_limited"
    assert api.get_source_health()["pending"] is False

    # 5. Cancelled bulk check still writes outcomes seen before cancel.
    f95_id = add_game("F95 Cancel", "")
    assert f95_id is not None
    database.update_game(f95_id, {"f95_url": "https://f95zone.to/threads/888/"})

    def cancel_during_f95(urls, callback=None):  # noqa: ANN001
        if callback and urls:
            callback(
                urls[0],
                {
                    "success": False,
                    "code": "server_error",
                    "http_status": 503,
                    "error": "HTTP 503",
                },
            )
        api.cancel_update_check()
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", cancel_during_f95)
    assert api.check_all_updates(game_ids=[f95_id])["success"] is True
    deadline = time.monotonic() + 10
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    by_site = {
        (row["site"], row["operation"]): row for row in api.get_source_health()["rows"]
    }
    assert by_site[("f95", "versions")]["state"] == "server_error"
    assert by_site[("f95", "versions")]["pending"] is True


def test_api_version_install_uses_preview_and_requires_name(tmp_path):
    from core.database import list_game_launch_targets

    api = Api()
    library = tmp_path / "lib"
    update_setting("library_folder", str(library))
    update_setting("library_folder_pattern", "{engine}/{title}/{version}")
    old = library / "Game"
    old.mkdir(parents=True)
    exe = old / "Game.exe"
    exe.write_text("old")
    game_id = add_game("Game", str(exe), engine="Unity", version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_archive(archive, {"Game.exe": b"new"})
    options = {
        "archive_path": str(archive),
        "game_id": game_id,
        "title": "Game",
        "engine": "",
        "version": "",
        "mode": "version",
        "version_name": "  ",
    }
    assert not api.install_archive(options)["success"]
    assert not list_game_launch_targets(game_id)
    options["version_name"] = "Japanese"
    preview = api.preview_install_destination(options)
    assert preview["destination"] == str(library / "Game (Japanese)")
    assert not preview["engine_pending"]
    options["expected_destination"] = str(preview["destination"])
    taken = library / "Game (Japanese)"
    taken.mkdir()
    assert not api.install_archive(options)["success"]
    assert not list_game_launch_targets(game_id)
    assert taken.is_dir()
    taken.rmdir()
    result = api.install_archive(options)
    assert result["success"], result
    assert result["destination"] == preview["destination"]
    assert list_game_launch_targets(game_id)[0]["version"] == ""
    assert exe.read_text() == "old"


# Pickers that take several files (choose_game_screenshots)


def _picker_backends(monkeypatch, api, **tools):
    monkeypatch.setattr("shutil.which", tools.get)
    monkeypatch.setattr(api, "_desktop_portal_available", lambda _env: True)
    monkeypatch.setattr(api, "_build_host_open_env", lambda: {})
    monkeypatch.setattr(api, "_coerce_browse_directory", lambda _path: "/home/tester")


def test_linux_pickers_for_several_files(monkeypatch):
    api = Api()
    _picker_backends(monkeypatch, api, zenity="/bin/zenity", kdialog="/bin/kdialog")
    types = ("Images (*.png;*.jpg)",)
    several = api._build_linux_browse_backends("file", "", types, multiple=True)
    assert [item["name"] for item in several] == ["portal", "zenity", "kdialog"]
    for item in several[:2]:
        assert "--multiple" in item["command"]
        assert "--separator=\n" in item["command"]
        assert item["command"][-1] == "--file-filter=Images | *.png *.jpg"
    assert several[2]["command"] == [
        "/bin/kdialog",
        "--multiple",
        "--separate-output",
        "--getopenfilename",
        "/home/tester",
        "Images (*.png *.jpg)",
    ]
    for item in api._build_linux_browse_backends("file", "", types):
        assert not any("multiple" in part for part in item["command"])


@pytest.mark.parametrize("tool", ["zenity", "kdialog"])
def test_several_picked_files_keep_their_names_and_order(monkeypatch, tool):
    import subprocess

    api = Api()
    _picker_backends(monkeypatch, api, **{tool: "/bin/" + tool})
    names = ["/p/b shot.png", "/p/a|b.png", "/p/line\u2028mark.png"]
    answers = [(0, "\n".join(names) + "\n"), (0, names[0] + "\n"), (1, "")]

    def run(command, **_kwargs):
        code, stdout = answers.pop(0)
        return subprocess.CompletedProcess(command, code, stdout, "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(
        api, "_browse_qt_dialog", lambda *_a, **_k: pytest.fail("not after an answer")
    )
    absolute = [os.path.abspath(name) for name in names]
    assert api._browse_linux_dialog("file", multiple=True) == absolute
    assert api._browse_linux_dialog("file", multiple=True) == absolute[:1]
    assert api._browse_linux_dialog("file", multiple=True) == []


def test_several_files_use_the_next_picker_after_a_failed_one(monkeypatch):
    import subprocess

    api = Api()
    _picker_backends(monkeypatch, api, zenity="/bin/zenity", kdialog="/bin/kdialog")
    used = []

    def run(command, **_kwargs):
        used.append(command[0])
        failed = command[0] == "/bin/zenity"
        return subprocess.CompletedProcess(
            command, 5 if failed else 0, "" if failed else "/p/a.png\n/p/b.png\n", ""
        )

    monkeypatch.setattr(subprocess, "run", run)
    picked = api._browse_linux_dialog("file", multiple=True)
    assert picked == [os.path.abspath("/p/a.png"), os.path.abspath("/p/b.png")]
    assert used == ["/bin/zenity", "/bin/zenity", "/bin/kdialog"]
    # Without any picker program the Qt dialog answers.
    _picker_backends(monkeypatch, api)
    monkeypatch.setattr(api, "_browse_qt_dialog", lambda *_a, **k: ["/q.png"] * 2)
    assert api._browse_linux_dialog("file", multiple=True) == ["/q.png"] * 2


def test_the_qt_picker_takes_several_files_only_when_asked(monkeypatch):
    api = Api()
    asked = []

    class Window:
        answer = ("/p/a.png", "/p/b|c.png")

        def create_file_dialog(self, _kind, **options):
            asked.append(options["allow_multiple"])
            return self.answer

    api.window = Window()
    several = [os.path.abspath(path) for path in Window.answer]
    assert api._browse_qt_dialog("file", multiple=True) == several
    assert api._browse_qt_dialog("file", file_types=("All files (*.*)",)) == several[0]
    assert asked == [True, False]
    Window.answer = None
    assert api._browse_qt_dialog("file", multiple=True) == []
    assert api._browse_qt_dialog("file") == ""


def test_pywebview_takes_the_file_types_of_every_picker(monkeypatch):
    """pywebview raises for a pattern such as "*.wlib-recipe.json", and on
    Windows that picker never opens."""
    parse_file_type = pytest.importorskip("webview.util").parse_file_type
    api = Api()
    opened: list[str] = []

    class Window:
        def create_file_dialog(self, _kind, **options):
            for entry in options.get("file_types", ()):
                parse_file_type(entry)
            opened.append(name)

    api.window = Window()
    monkeypatch.setattr("sys.platform", "win32")
    pickers = [name for name in dir(Api) if name.startswith("browse_")]
    assert "browse_recipe_file" in pickers
    for name in pickers:
        arguments = ("gamelist",) if name == "browse_external_library_file" else ()
        getattr(api, name)(*arguments)
    assert opened == pickers


def test_a_picker_label_keeps_its_marks_except_in_the_qt_dialog(monkeypatch):
    """pywebview refuses "Game-List", a picker of Linux shows it."""
    parse_file_type = pytest.importorskip("webview.util").parse_file_type
    api = Api()
    qt: list[str] = []
    linux: list[str] = []

    class Window:
        def create_file_dialog(self, _kind, **options):
            qt.extend(options["file_types"])

    api.window = Window()
    monkeypatch.setattr("sys.platform", "win32")
    assert api.browse_external_library_file("gamelist") == ""
    assert qt == ["Game List Games (*.fic)", "All files (*.*)"]
    for entry in qt:
        parse_file_type(entry)

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr(
        api,
        "_browse_linux_dialog",
        lambda _kind, **options: linux.extend(options["file_types"]) or "",
    )
    api.browse_external_library_file("gamelist")
    assert linux == ["Game-List Games (*.fic)", "All files (*.*)"]


def test_a_custom_status_cannot_have_the_name_of_another_one(in_language):
    api = Api()
    assert api.save_settings({"custom_play_statuses": ["Oynanıyor"]})["success"]
    shown = in_language("tr", {"common.play_status.playing": "Oynanıyor"})

    # One that is stored already stays, also when other statuses change.
    saved = api.save_settings({"custom_play_statuses": ["Oynanıyor", "Later"]})
    assert saved["success"], saved
    assert api.save_settings({"custom_play_statuses": ["Later"]})["success"]
    # Compared as Settings does it: without case and accents, dotted or not.
    for name in ("OYNANIYOR", "oynaniyor", "Playing", "playing"):
        refused = api.save_settings({"custom_play_statuses": ["Later", name]})
        assert refused["success"] is False, name
        assert shown(refused)["error"]
    assert api.get_settings()["custom_play_statuses"] == ["Later"]
