# SPDX-License-Identifier: GPL-3.0-or-later
"""EasyRPG Player status and the pinned install (library-features task 5.1)."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import sys
import tarfile
import threading
import zipfile
from pathlib import Path

import pytest

from core import easyrpg
from core.easyrpg import (
    EASYRPG_VERSION,
    EasyRpgError,
    EasyRpgInstaller,
    PinnedDownload,
    easyrpg_status,
    install_easyrpg,
    own_player_path,
)
from core.host_platform import get_easyrpg_dir

PLAYER_BYTES = b"\x7fELF fake player"


def _tar(path: Path, members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            bundle.addfile(info, io.BytesIO(data))
    _ = path.write_bytes(buffer.getvalue())
    return buffer.getvalue()


def _zip(path: Path, members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)
    _ = path.write_bytes(buffer.getvalue())
    return buffer.getvalue()


def _pinned(
    path: Path, data: bytes, member: str, kind: str, *, sha: str | None = None
) -> dict[str, PinnedDownload]:
    host = "windows" if kind == "zip" else "linux"
    return {
        host: PinnedDownload(
            url=path.as_uri(),
            sha256=sha or hashlib.sha256(data).hexdigest(),
            member=member,
            kind="zip" if kind == "zip" else "tar",
        )
    }


def _leftovers() -> list[str]:
    base = get_easyrpg_dir()
    return sorted(os.listdir(base)) if os.path.isdir(base) else []


@pytest.mark.skipif(sys.platform == "win32", reason="execute bit is POSIX only")
def test_good_linux_download_installs_the_player(tmp_path):
    archive = tmp_path / "player.tar.gz"
    data = _tar(archive, {"easyrpg-player": PLAYER_BYTES})
    stages: list[str] = []

    path = install_easyrpg(
        lambda stage, _done, _total: stages.append(stage),
        platform="linux",
        machine="x86_64",
        downloads=_pinned(archive, data, "easyrpg-player", "tar"),
    )

    assert path == os.path.join(get_easyrpg_dir(), EASYRPG_VERSION, "easyrpg-player")
    assert Path(path).read_bytes() == PLAYER_BYTES
    assert os.stat(path).st_mode & stat.S_IXUSR
    assert _leftovers() == [EASYRPG_VERSION]
    assert "Checking the download…" in stages
    status = easyrpg_status(
        platform="linux", machine="x86_64", which=lambda _name: None
    )
    assert status["available"] and status["source"] == "own"
    assert status["version"] == EASYRPG_VERSION
    assert status["installed"] and not status["can_install"]


def test_wrong_hash_installs_nothing(tmp_path):
    archive = tmp_path / "player.tar.gz"
    data = _tar(archive, {"easyrpg-player": PLAYER_BYTES})
    with pytest.raises(EasyRpgError, match="SHA-256"):
        install_easyrpg(
            platform="linux",
            machine="x86_64",
            downloads=_pinned(archive, data, "easyrpg-player", "tar", sha="0" * 64),
        )
    assert _leftovers() == []


@pytest.mark.parametrize(
    "members",
    [
        {"easyrpg-player": PLAYER_BYTES, "extra.sh": b"echo hi"},
        {"other-name": PLAYER_BYTES},
        {"../easyrpg-player": PLAYER_BYTES},
    ],
)
def test_an_unexpected_archive_installs_nothing(tmp_path, members):
    archive = tmp_path / "player.tar.gz"
    data = _tar(archive, members)
    with pytest.raises(EasyRpgError, match="other files"):
        install_easyrpg(
            platform="linux",
            machine="x86_64",
            downloads=_pinned(archive, data, "easyrpg-player", "tar"),
        )
    assert _leftovers() == []


def test_a_broken_archive_installs_nothing(tmp_path):
    archive = tmp_path / "player.tar.gz"
    data = b"not an archive"
    _ = archive.write_bytes(data)
    with pytest.raises(EasyRpgError, match="not a valid archive"):
        install_easyrpg(
            platform="linux",
            machine="x86_64",
            downloads=_pinned(archive, data, "easyrpg-player", "tar"),
        )
    assert _leftovers() == []


def test_windows_layout(tmp_path):
    archive = tmp_path / "player.zip"
    data = _zip(archive, {"Player.exe": b"MZ fake"})
    path = install_easyrpg(
        platform="windows",
        machine="AMD64",
        downloads=_pinned(archive, data, "Player.exe", "zip"),
    )
    assert path.endswith(os.path.join(EASYRPG_VERSION, "Player.exe"))
    assert Path(path).read_bytes() == b"MZ fake"
    assert own_player_path(platform="windows") == path
    status = easyrpg_status(platform="windows", machine="AMD64")
    assert status["available"] and status["source"] == "own"

    extra = tmp_path / "extra.zip"
    extra_data = _zip(extra, {"Player.exe": b"MZ", "readme.txt": b"x"})
    with pytest.raises(EasyRpgError):
        install_easyrpg(
            platform="windows",
            machine="AMD64",
            downloads=_pinned(extra, extra_data, "Player.exe", "zip"),
        )
    # The first install stays; the failed one left nothing.
    assert _leftovers() == [EASYRPG_VERSION]


@pytest.mark.skipif(sys.platform == "win32", reason="execute bit is POSIX only")
def test_status_order_settings_then_host_then_own(tmp_path):
    configured = tmp_path / "my-player"
    _ = configured.write_bytes(b"x")
    configured.chmod(0o755)
    host_player = "/usr/bin/easyrpg-player"

    status = easyrpg_status(
        str(configured),
        platform="linux",
        machine="x86_64",
        which=lambda _n: host_player,
    )
    assert (status["source"], status["path"]) == ("settings", str(configured))

    status = easyrpg_status(
        "", platform="linux", machine="x86_64", which=lambda _n: host_player
    )
    assert (status["source"], status["path"]) == ("host", host_player)

    status = easyrpg_status(
        "", platform="linux", machine="x86_64", which=lambda _n: None
    )
    assert not status["available"]
    assert status["can_install"]
    assert status["reason"] == "EasyRPG Player is not installed."

    status = easyrpg_status(
        str(tmp_path / "missing"), platform="linux", which=lambda _n: host_player
    )
    assert not status["available"]
    assert "path in Settings" in status["reason"]

    status = easyrpg_status(
        "", platform="linux", machine="aarch64", which=lambda _n: None
    )
    assert not status["can_install"]
    assert "x86-64" in status["reason"]


def test_windows_status_never_uses_a_host_command():
    status = easyrpg_status(
        "", platform="windows", machine="AMD64", which=lambda _n: "C:/x"
    )
    assert status["source"] == ""
    assert status["can_install"]


def test_installer_runs_one_job_at_a_time():
    release = threading.Event()
    started = threading.Event()

    def run(progress):
        progress("Downloading EasyRPG Player…", 5, 10)
        started.set()
        assert release.wait(5)
        return "/x/easyrpg-player"

    installer = EasyRpgInstaller(run)
    assert installer.start()
    assert started.wait(5)
    assert not installer.start()
    status = installer.status()
    assert (status["state"], status["done"], status["total"]) == ("running", 5, 10)
    release.set()
    for _ in range(100):
        if installer.status()["state"] != "running":
            break
        threading.Event().wait(0.02)
    assert installer.status()["state"] == "done"
    assert installer.status()["path"] == "/x/easyrpg-player"

    def fail(_progress):
        raise EasyRpgError("The download does not match")

    failing = EasyRpgInstaller(fail)
    assert failing.start()
    for _ in range(100):
        if failing.status()["state"] != "running":
            break
        threading.Event().wait(0.02)
    assert failing.status() == {
        "state": "error",
        "stage": "",
        "done": 0,
        "total": 0,
        "error": "The download does not match",
        "path": "",
    }


def test_pinned_constants_match_the_design():
    assert (
        easyrpg.DOWNLOADS["linux"].sha256
        == "f6dcd61b83c18b8836daac11e68b3c4b0e02d7d7b7e16d276037a93b913f4881"
    )
    assert (
        easyrpg.DOWNLOADS["windows"].sha256
        == "ce38bacb365a576b6109da922c3e4754abcb72d397a765304d28f24edb0959ec"
    )
    assert all(
        d.url.startswith("https://easyrpg.org/downloads/player/0.8.1.1/")
        for d in easyrpg.DOWNLOADS.values()
    )


def test_bridge_status_install_and_settings(monkeypatch, tmp_path):
    from core.api import Api
    from core.database import get_setting
    from core.library_backup import NON_PATH_SETTINGS_KEYS, PATH_SETTINGS_KEYS

    for key in ("easyrpg_player_path", "easyrpg_rtp_2000", "easyrpg_rtp_2003"):
        assert key in PATH_SETTINGS_KEYS and key not in NON_PATH_SETTINGS_KEYS

    api = Api()
    monkeypatch.setattr(easyrpg, "host_which", lambda _name: None)
    status = api.get_easyrpg_status()
    assert status["success"] and status["pinned_version"] == EASYRPG_VERSION
    assert {"available", "source", "can_install", "flatpak", "rtp_2003_default"} <= set(
        status
    )

    player = tmp_path / "Player.exe"
    _ = player.write_bytes(b"x")
    player.chmod(0o755)
    result = api.save_settings(
        {
            "easyrpg_player_path": f"  {player}  ",
            "easyrpg_rtp_2003": str(tmp_path),
        }
    )
    assert result["success"], result
    assert get_setting("easyrpg_player_path") == str(player)
    settings = api.get_settings()
    assert settings["easyrpg_player_path"] == str(player)
    assert settings["easyrpg_rtp_2000"] == ""
    assert settings["easyrpg_rtp_2003"] == str(tmp_path)
    assert api.get_easyrpg_status()["source"] == "settings"
    assert api.save_settings({"easyrpg_rtp_2000": 5})["success"] is False

    calls: list[str] = []
    release = threading.Event()

    def fake_install(progress):
        calls.append("run")
        assert release.wait(5)
        return "/x"

    monkeypatch.setattr(easyrpg, "install_support", lambda **_kw: (True, ""))
    api._easyrpg_install_job = EasyRpgInstaller(fake_install)  # pyright: ignore[reportPrivateUsage]
    assert api.install_easyrpg() == {"success": True}
    assert api.install_easyrpg()["error_code"] == "busy"
    assert api.get_easyrpg_install_status()["state"] == "running"
    release.set()
    for _ in range(100):
        if api.get_easyrpg_install_status()["state"] != "running":
            break
        threading.Event().wait(0.02)
    assert api.get_easyrpg_install_status()["state"] == "done"
    assert calls == ["run"]

    monkeypatch.setattr(easyrpg, "install_support", lambda **_kw: (False, "Not here"))
    assert api.install_easyrpg() == {
        "success": False,
        "error": "Not here",
        "error_code": "unsupported",
    }


def test_default_rtp_2003_finds_the_prefix_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(easyrpg, "get_host_name", lambda _platform=None: "linux")
    prefix = tmp_path / "pfx"
    assert easyrpg.default_rtp_2003(str(prefix)) == ""
    folder = (
        prefix / "drive_c/users/me/AppData/Roaming/KADOKAWA/Common/RPG Maker 2003 RTP"
    )
    folder.mkdir(parents=True)
    assert os.path.normpath(easyrpg.default_rtp_2003(str(prefix))) == str(folder)
    first = prefix / "drive_c/Program Files/Common Files/Enterbrain/RTP/2003"
    first.mkdir(parents=True)
    assert os.path.normpath(easyrpg.default_rtp_2003(str(prefix))) == str(first)
    monkeypatch.setattr(easyrpg, "get_host_name", lambda _platform=None: "windows")
    assert easyrpg.default_rtp_2003(str(prefix)) == ""
