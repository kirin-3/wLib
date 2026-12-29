# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure logic of the in-app wLib update (core/app_update.py)."""

import hashlib
import os
import stat
import subprocess
import sys
import threading
import time

import pytest

from core import app_update as au

TAG = "v1.2.0"
GH = f"https://github.com/kirin-3/wLib/releases/download/{TAG}/"


def make_exe(folder, marker: str | None = None) -> str:
    os.makedirs(folder, exist_ok=True)
    exe = os.path.join(str(folder), "wLib.exe")
    with open(exe, "wb"):
        pass
    if marker is not None:
        with open(os.path.join(str(folder), "install-kind"), "w") as f:
            f.write(marker + "\n")
    return exe


# ── 2.1 install kind ────────────────────────────────────────────────────────


def kind(exe, *, platform="linux", env=None, frozen=True, flatpak=False, reg=None):
    return au.detect_install_kind(
        environ=env or {},
        frozen=frozen,
        executable=exe,
        platform=platform,
        flatpak=flatpak,
        read_registry=lambda: reg,
    )


def test_kind_appimage(tmp_path):
    exe = make_exe(tmp_path / "mnt")
    assert kind(exe, env={"APPIMAGE": "/home/u/wLib.AppImage"}) == "appimage"


def test_kind_deb_and_rpm_markers(tmp_path):
    assert kind(make_exe(tmp_path / "a", "deb")) == "deb"
    assert kind(make_exe(tmp_path / "b", "rpm")) == "rpm"


def test_kind_aur_like_opt_without_marker_is_other(tmp_path):
    # The AUR package and the tar.gz live in /opt/wlib too, with no marker.
    assert kind(make_exe(tmp_path / "opt" / "wlib")) == "other"


def test_kind_unknown_marker_is_other(tmp_path):
    assert kind(make_exe(tmp_path / "x", "snap")) == "other"


def test_kind_flatpak_and_source_are_other(tmp_path):
    exe = make_exe(tmp_path / "app", "deb")
    assert kind(exe, flatpak=True) == "other"
    assert kind(exe, frozen=False) == "other"
    assert kind(exe, env={"APPIMAGE": "x"}, flatpak=True) == "other"


def test_kind_windows_msi_and_portable_side_by_side(tmp_path):
    msi_dir = tmp_path / "Programs" / "wLib"
    portable_dir = tmp_path / "Games" / "wLib"
    msi_exe = make_exe(msi_dir)
    portable_exe = make_exe(portable_dir, "portable")
    registry = str(msi_dir) + os.sep  # The MSI writes [INSTALLFOLDER] with a slash.
    assert kind(msi_exe, platform="win32", reg=registry) == "windows-msi"
    assert kind(portable_exe, platform="win32", reg=registry) == "windows-portable"


def test_kind_windows_without_marker_or_registry_is_other(tmp_path):
    assert kind(make_exe(tmp_path / "w"), platform="win32") == "other"


def test_kind_windows_ignores_appimage_env(tmp_path):
    exe = make_exe(tmp_path / "w", "portable")
    assert kind(exe, platform="win32", env={"APPIMAGE": "x"}) == "windows-portable"


def test_update_method_for_other_is_release_page():
    assert au.update_method_for("other") == "release-page"
    assert au.update_method_for("deb") == "deb"


def hint(**kwargs) -> str:
    args: dict[str, object] = {
        "frozen": True,
        "executable": os.path.join(os.sep, "home", "u", "wLib", "wlib"),
        "platform": "linux",
        "flatpak": False,
        "source_file": os.path.join(os.sep, "home", "u", "wLib", "core", "x.py"),
        "pacman_db": os.path.join(os.sep, "missing-pacman-db"),
    }
    args.update(kwargs)
    return au.other_install_hint(**args)  # pyright: ignore[reportArgumentType]


def test_hint_flatpak_and_source():
    assert ".flatpak" in hint(flatpak=True)
    assert "git pull" in hint(frozen=False)


def test_hint_generic_tar_gz_and_windows():
    assert hint() == "Download the new version from the release page."
    assert hint(platform="win32") == "Download the new version from the release page."


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX install paths")
def test_hint_nix():
    assert hint(frozen=False, source_file="/nix/store/abc-wlib/core/x.py") == (
        "Update it with Nix."
    )
    assert hint(executable="/nix/store/abc-wlib/bin/wlib") == "Update it with Nix."


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX install paths")
def test_hint_aur_only_with_pacman_package(tmp_path):
    db = tmp_path / "local"
    db.mkdir()
    exe = "/opt/wlib/wlib"
    assert "release page" in hint(executable=exe, pacman_db=str(db))
    (db / "wlib-bin-1.2.0-1").mkdir()
    assert "AUR helper" in hint(executable=exe, pacman_db=str(db))
    # A pacman wLib package does not matter for a copy outside /opt/wlib.
    assert "release page" in hint(pacman_db=str(db))


# ── 2.2 asset choice and URL check ─────────────────────────────────────────


def asset(name, url=None, size=10):
    return au.ReleaseAsset(name, url if url is not None else GH + name, size)


SUMS = asset("SHA256SUMS.txt")
RELEASE = [
    asset("wLib-v1.2.0-x86_64.AppImage"),
    asset("wLib-v1.2.0-x86_64.flatpak"),
    asset("wLib-v1.2.0-linux-x86_64.tar.gz"),
    asset("wLib-v1.2.0-linux-x86_64.deb"),
    asset("wLib-v1.2.0-linux-x86_64.rpm"),
    asset("wLib-1.2.0-windows-x64-portable.zip"),
    asset("wLib-1.2.0-windows-x64.msi"),
    asset("wLib-1.2.0-windows-x64-SHA256SUMS.txt"),
    SUMS,
]


@pytest.mark.parametrize(
    "install_kind,expected",
    [
        ("appimage", "wLib-v1.2.0-x86_64.AppImage"),
        ("deb", "wLib-v1.2.0-linux-x86_64.deb"),
        ("rpm", "wLib-v1.2.0-linux-x86_64.rpm"),
        ("windows-portable", "wLib-1.2.0-windows-x64-portable.zip"),
        ("windows-msi", "wLib-1.2.0-windows-x64.msi"),
    ],
)
def test_plan_one_match(install_kind, expected):
    plan = au.plan_update(install_kind, TAG, RELEASE, {})
    assert isinstance(plan, au.UpdatePlan)
    assert plan.asset.name == expected
    assert plan.sums == SUMS
    assert plan.version == "1.2.0"


def test_plan_no_match():
    assets = [a for a in RELEASE if not a.name.endswith(".msi")]
    assert isinstance(au.plan_update("windows-msi", TAG, assets, {}), str)


def test_plan_two_matches():
    assets = [*RELEASE, asset("wLib-v1.2.0-extra-x86_64.AppImage")]
    assert "more than one" in str(au.plan_update("appimage", TAG, assets, {}))


def test_plan_without_sums_file():
    assets = [a for a in RELEASE if a.name != "SHA256SUMS.txt"]
    assert "checksum" in str(au.plan_update("appimage", TAG, assets, {}))


def test_plan_other_kind():
    assert isinstance(au.plan_update("other", TAG, RELEASE, {}), str)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/kirin-3/wLib/releases/download/v1.2.0/wLib-v1.2.0-x86_64.AppImage",
        "https://github.com/someone/wLib/releases/download/v1.2.0/wLib-v1.2.0-x86_64.AppImage",
        "http://github.com/kirin-3/wLib/releases/download/v1.2.0/wLib-v1.2.0-x86_64.AppImage",
        "https://github.com/kirin-3/wLib/releases/download/v9.9.9/wLib-v1.2.0-x86_64.AppImage",
        "https://github.com/kirin-3/wLib/releases/download/v1.2.0/other.AppImage",
    ],
)
def test_plan_rejects_wrong_url(url):
    assets = [asset("wLib-v1.2.0-x86_64.AppImage", url), SUMS]
    assert "release page" in str(au.plan_update("appimage", TAG, assets, {}))


def test_plan_rejects_wrong_sums_url():
    bad_sums = asset("SHA256SUMS.txt", "https://evil.example/SHA256SUMS.txt")
    assets = [asset("wLib-v1.2.0-x86_64.AppImage"), bad_sums]
    assert isinstance(au.plan_update("appimage", TAG, assets, {}), str)


def test_test_server_override_local_only():
    env = {au.TEST_SERVER_ENV: "http://127.0.0.1:8765"}
    assert au.releases_api_url(env).startswith(
        "http://127.0.0.1:8765/repos/kirin-3/wLib/"
    )
    local = "http://127.0.0.1:8765/kirin-3/wLib/releases/download/v1.2.0/"
    assets = [
        asset("wLib-v1.2.0-x86_64.AppImage", local + "wLib-v1.2.0-x86_64.AppImage"),
        asset("SHA256SUMS.txt", local + "SHA256SUMS.txt"),
    ]
    assert isinstance(au.plan_update("appimage", TAG, assets, env), au.UpdatePlan)
    # The GitHub URL is not accepted while the test server is on.
    assert isinstance(au.plan_update("appimage", TAG, RELEASE, env), str)


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com:8765",
        "http://localhost:8765",
        "https://127.0.0.1:8765",
        "http://127.0.0.1",
        "http://127.0.0.1:8765/path",
        "http://10.0.0.1:8765",
    ],
)
def test_test_server_override_non_local_ignored(value):
    env = {au.TEST_SERVER_ENV: value}
    assert au.update_test_server(env) is None
    assert au.releases_api_url(env).startswith("https://api.github.com/")
    assert isinstance(au.plan_update("appimage", TAG, RELEASE, env), au.UpdatePlan)


def test_parse_release_assets():
    parsed = au.parse_release_assets(
        [{"name": "a", "browser_download_url": "u", "size": 5}, "junk", {"name": "b"}]
    )
    assert parsed == [au.ReleaseAsset("a", "u", 5), au.ReleaseAsset("b", "", 0)]


# ── 2.3 checksums ───────────────────────────────────────────────────────────

H1 = "a" * 64
H2 = "B" * 64


def test_sums_valid_and_binary_mode():
    text = f"{H1}  wLib.AppImage\n{H2} *wLib.msi\r\n\nnot a line\n"
    assert au.expected_sha256(text, "wLib.AppImage") == H1
    assert au.expected_sha256(text, "wLib.msi") == H2.lower()


def test_sums_missing_line():
    with pytest.raises(au.AppUpdateError) as info:
        _ = au.expected_sha256(f"{H1}  other\n", "wLib.AppImage")
    assert info.value.code == "checksum_missing"


def test_sums_duplicate_lines():
    with pytest.raises(au.AppUpdateError):
        _ = au.expected_sha256(f"{H1}  x\n{H2}  x\n", "x")


def test_verify_hash_match_and_mismatch(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"hello")
    good = hashlib.sha256(b"hello").hexdigest()
    au.verify_sha256(str(path), good.upper())
    assert path.exists()
    with pytest.raises(au.AppUpdateError) as info:
        au.verify_sha256(str(path), H1)
    assert info.value.code == "checksum_mismatch"
    assert not path.exists()


# ── 2.4 os-release family and manual command ───────────────────────────────


@pytest.mark.parametrize(
    "text,family",
    [
        ("ID=ubuntu\nID_LIKE=debian\n", "debian"),
        ('ID=linuxmint\nID_LIKE="ubuntu debian"\n', "debian"),
        ("ID=debian\n", "debian"),
        ("ID=fedora\n", "fedora"),
        ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "suse"),
        ('ID="opensuse-leap"\nID_LIKE="suse opensuse"\n', "suse"),
        ("ID=arch\n", "unknown"),
        ("", "unknown"),
    ],
)
def test_os_family(text, family):
    assert au.os_family(au.parse_os_release(text)) == family


def test_manual_command_quotes_path():
    path = "/home/u/My Downloads/wLib 'new'.deb"
    command = au.manual_install_command("debian", path)
    assert command.startswith("sudo apt install ")
    import shlex

    assert shlex.split(command)[-1] == path
    assert au.manual_install_command("fedora", "/a.rpm") == "sudo dnf install /a.rpm"
    assert (
        au.manual_install_command("suse", "/a b.rpm")
        == "sudo zypper install --allow-unsigned-rpm '/a b.rpm'"
    )
    assert au.manual_install_command("unknown", "/a.rpm") == ""


# ── 2.5 gio mime, allowlist, desktop files and Downloads ───────────────────

GIO_FILE_ROLLER_DEFAULT = (
    "Default application for “application/x-rpm”: org.gnome.FileRoller.desktop\n"
    "Registered applications:\n"
    "\torg.gnome.FileRoller.desktop\n"
    "\tgnome-software-local-file-packagekit.desktop\n"
    "Recommended applications:\n"
    "\torg.gnome.FileRoller.desktop\n"
    "\tgnome-software-local-file-packagekit.desktop\n"
)
GIO_UBUNTU = (
    "Default application for “application/vnd.debian.binary-package”: "
    "snap-store_snap-store.desktop\n"
    "Registered applications:\n"
    "\tsnap-store_snap-store.desktop\n"
    "\tgnome-software-local-file-packagekit.desktop\n"
    "\torg.gnome.FileRoller.desktop\n"
    "Recommended applications:\n"
    "\tsnap-store_snap-store.desktop\n"
)
GIO_ARCHIVES_ONLY = (
    "No default applications for “application/x-rpm”\n"
    "Registered applications:\n"
    "\torg.kde.ark.desktop\n"
    "\torg.gnome.FileRoller.desktop\n"
    "Recommended applications:\n"
    "\torg.kde.ark.desktop\n"
)


def test_gio_file_roller_default_picks_gnome_software():
    apps = au.parse_gio_mime(GIO_FILE_ROLLER_DEFAULT)
    assert apps == [
        "org.gnome.FileRoller.desktop",
        "gnome-software-local-file-packagekit.desktop",
    ]
    assert au.pick_installer(apps) == "gnome-software-local-file-packagekit.desktop"


def test_gio_ubuntu_app_center_first():
    apps = au.parse_gio_mime(GIO_UBUNTU)
    assert apps[0] == "snap-store_snap-store.desktop"
    assert au.pick_installer(apps) == "gnome-software-local-file-packagekit.desktop"


def test_gio_no_allowlisted_app():
    apps = au.parse_gio_mime(GIO_ARCHIVES_ONLY)
    assert apps == ["org.kde.ark.desktop", "org.gnome.FileRoller.desktop"]
    assert au.pick_installer(apps) is None
    assert au.pick_installer(au.parse_gio_mime("")) is None


# Captured with LC_ALL=C in an ubuntu:26.04 container with gnome-software,
# file-roller and plasma-discover installed.
GIO_UBUNTU_CAPTURED = (
    "Default application for \u201capplication/vnd.debian.binary-package\u201d: "
    "gnome-software-local-file-packagekit.desktop\nRegistered applications:\n"
    "\tgnome-software-local-file-packagekit.desktop\n\torg.gnome.FileRoller.desktop\n"
    "\torg.kde.discover.desktop\nRecommended applications:\n"
    "\tgnome-software-local-file-packagekit.desktop\n\torg.gnome.FileRoller.desktop\n"
    "\torg.kde.discover.desktop\n"
)
# Captured in fedora:45 and opensuse/tumbleweed containers.
GIO_FEDORA_CAPTURED = "No default applications for \u201capplication/x-rpm\u201d\n"


def test_gio_captured_outputs():
    apps = au.parse_gio_mime(GIO_UBUNTU_CAPTURED)
    assert apps == [
        "gnome-software-local-file-packagekit.desktop",
        "org.gnome.FileRoller.desktop",
        "org.kde.discover.desktop",
    ]
    assert au.pick_installer(apps) == "gnome-software-local-file-packagekit.desktop"
    assert au.parse_gio_mime(GIO_FEDORA_CAPTURED) == []


@pytest.mark.skipif(sys.platform == "win32", reason="deb/rpm updates are Linux-only")
def test_find_desktop_file_order(tmp_path):
    home_apps = tmp_path / "home" / "applications"
    sys_apps = tmp_path / "sys" / "applications"
    home_apps.mkdir(parents=True)
    sys_apps.mkdir(parents=True)
    (sys_apps / "gdebi.desktop").write_text("[Desktop Entry]\n")
    env = {
        "XDG_DATA_HOME": str(tmp_path / "home"),
        "XDG_DATA_DIRS": str(tmp_path / "sys"),
    }
    assert au.find_desktop_file("gdebi.desktop", env) == str(sys_apps / "gdebi.desktop")
    (home_apps / "gdebi.desktop").write_text("[Desktop Entry]\n")
    assert au.find_desktop_file("gdebi.desktop", env) == str(
        home_apps / "gdebi.desktop"
    )
    assert au.find_desktop_file("missing.desktop", env) is None
    assert au.find_desktop_file("../x.desktop", env) is None


def test_downloads_dir(tmp_path):
    home = tmp_path / "home"
    config = home / ".config"
    config.mkdir(parents=True)
    env = {"XDG_CONFIG_HOME": str(config)}
    assert au.downloads_dir(env, str(home)) == os.path.join(str(home), "Downloads")
    (config / "user-dirs.dirs").write_text(
        '# comment\nXDG_DOWNLOAD_DIR="$HOME/Téléchargements"\n', encoding="utf-8"
    )
    assert au.downloads_dir(env, str(home)) == os.path.join(
        str(home), "Téléchargements"
    )
    (config / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/"\n')
    assert au.downloads_dir(env, str(home)) == os.path.join(str(home), "Downloads")


# ── 2.6 AppImage replace ────────────────────────────────────────────────────


@pytest.mark.skipif(sys.platform == "win32", reason="AppImage is Linux only")
def test_appimage_replace_keeps_path(tmp_path):
    target = tmp_path / "wLib-v1.0.0-x86_64.AppImage"
    target.write_bytes(b"old")
    os.chmod(target, 0o700)
    part = au.appimage_part_path(str(target), "1.2.0")
    assert os.path.dirname(part) == str(tmp_path)
    assert os.path.basename(part).startswith(".wlib-update-")
    with open(part, "wb") as f:
        f.write(b"new")
    os.chmod(part, 0o600)
    au.install_appimage(part, str(target))
    assert target.read_bytes() == b"new"
    assert not os.path.exists(part)
    assert stat.S_IMODE(os.stat(target).st_mode) & 0o755 == 0o755


@pytest.mark.skipif(sys.platform == "win32", reason="AppImage is Linux only")
def test_appimage_replace_failure_leaves_old_file(tmp_path):
    target = tmp_path / "wLib.AppImage"
    target.write_bytes(b"old")
    with pytest.raises(OSError):
        au.install_appimage(str(tmp_path / "missing.part"), str(target))
    assert target.read_bytes() == b"old"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_writable_folder_problem(tmp_path):
    assert au.writable_folder_problem(str(tmp_path)) is None
    assert "free space" in str(au.writable_folder_problem(str(tmp_path), 1 << 62))
    locked = tmp_path / "ro"
    locked.mkdir()
    os.chmod(locked, 0o500)
    try:
        if os.access(str(locked), os.W_OK):
            pytest.skip("running as root")
        assert "cannot write" in str(au.writable_folder_problem(str(locked)))
    finally:
        os.chmod(locked, 0o700)
    assert "does not exist" in str(au.writable_folder_problem(str(tmp_path / "none")))


# ── 2.7 portable swap ───────────────────────────────────────────────────────


def make_install(tmp_path):
    install = os.path.join(str(tmp_path), "wLib")
    staging = install + ".update"
    os.makedirs(os.path.join(install, "_internal"))
    os.makedirs(os.path.join(staging, "_internal"))
    with open(os.path.join(install, "wLib.exe"), "w") as f:
        f.write("old")
    with open(os.path.join(staging, "wLib.exe"), "w") as f:
        f.write("new")
    with open(os.path.join(staging, "VERSION"), "w") as f:
        f.write("1.2.0\n")
    # "Extract here" in a games folder: the user's files are beside wLib.exe.
    touch(os.path.join(install, "My Game", "game.exe"))
    touch(os.path.join(install, "notes.txt"))
    return install, staging


def backups(install):
    return [n for n in os.listdir(install) if n.startswith(au.PORTABLE_OLD_PREFIX)]


def assert_untouched(install):
    assert read(os.path.join(install, "wLib.exe")) == "old"
    assert sorted(os.listdir(install)) == [
        "My Game",
        "_internal",
        "notes.txt",
        "wLib.exe",
    ]
    assert os.path.isfile(os.path.join(install, "My Game", "game.exe"))


def read(path):
    with open(path) as f:
        return f.read()


def test_swap_success(tmp_path):
    install, staging = make_install(tmp_path)
    result = au.apply_portable_swap(install, staging, wait_for_exit=lambda: True)
    assert result.success, result.error
    assert read(os.path.join(install, "wLib.exe")) == "new"
    (old,) = backups(install)
    # Only wLib's own files go to the folder that the next start deletes.
    assert sorted(os.listdir(os.path.join(install, old))) == ["_internal", "wLib.exe"]
    assert read(os.path.join(install, old, "wLib.exe")) == "old"
    assert os.path.isfile(os.path.join(install, "My Game", "game.exe"))
    assert os.path.isfile(os.path.join(install, "notes.txt"))
    assert os.path.isdir(staging)  # The helper runs from it; the next start removes it.


def test_swap_never_renames_the_install_folder(tmp_path):
    """Windows refuses that while the folder is a process's working directory."""
    install, staging = make_install(tmp_path)
    renamed = []

    def rename(src, dst):
        renamed.append(src)
        os.rename(src, dst)

    result = au.apply_portable_swap(
        install, staging, wait_for_exit=lambda: True, rename=rename
    )
    assert result.success, result.error
    assert renamed == [
        os.path.join(install, "_internal"),
        os.path.join(install, "wLib.exe"),
    ]


def test_swap_from_staging_inside_the_install_folder(tmp_path):
    install, legacy = make_install(tmp_path)
    staging = au.portable_staging_path(install)
    os.rename(legacy, staging)
    result = au.apply_portable_swap(install, staging, wait_for_exit=lambda: True)
    assert result.success, result.error
    assert read(os.path.join(install, "wLib.exe")) == "new"
    removed = au.cleanup_stale_update_files(
        staging_dir=os.path.join(str(tmp_path), "none"), portable_install=install
    )
    assert len(removed) == 2
    assert sorted(os.listdir(install)) == [
        "My Game",
        "VERSION",
        "_internal",
        "notes.txt",
        "wLib.exe",
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locks the folder")
def test_swap_while_the_install_folder_is_a_working_directory(tmp_path):
    install, staging = make_install(tmp_path)
    holder = subprocess.Popen(
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, cwd=install
    )
    try:
        result = au.apply_portable_swap(
            install, staging, wait_for_exit=lambda: True, attempts=2, delay=0.1
        )
    finally:
        holder.communicate(b"\n")
    assert result.success, result.error


def test_swap_without_a_new_exe_changes_nothing(tmp_path):
    install, staging = make_install(tmp_path)
    os.remove(os.path.join(staging, "wLib.exe"))
    result = au.apply_portable_swap(install, staging, wait_for_exit=lambda: True)
    assert not result.success
    assert_untouched(install)


def test_swap_puts_back_what_it_moved_when_the_exe_is_locked(tmp_path):
    install, staging = make_install(tmp_path)

    def rename(src, dst):
        if src == os.path.join(install, "wLib.exe"):
            raise PermissionError(13, "in use")
        os.rename(src, dst)

    result = au.apply_portable_swap(
        install,
        staging,
        wait_for_exit=lambda: True,
        rename=rename,
        sleep=lambda _: None,
    )
    assert not result.success
    assert_untouched(install)


def test_swap_copy_failure_rolls_back(tmp_path):
    install, staging = make_install(tmp_path)

    def broken_copy(src, dst):
        touch(os.path.join(dst, "partial") if os.path.isdir(src) else dst)
        raise OSError("disk error")

    result = au.apply_portable_swap(
        install, staging, wait_for_exit=lambda: True, copy_item=broken_copy
    )
    assert not result.success
    assert "copy" in result.error
    assert_untouched(install)
    assert os.listdir(os.path.join(install, "_internal")) == []


def test_swap_rename_retries_then_succeeds(tmp_path):
    install, staging = make_install(tmp_path)
    calls = []
    sleeps = []

    def flaky_rename(src, dst):
        calls.append((src, dst))
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        os.rename(src, dst)

    result = au.apply_portable_swap(
        install,
        staging,
        wait_for_exit=lambda: True,
        rename=flaky_rename,
        sleep=sleeps.append,
    )
    assert result.success
    assert len(calls) == 4 and len(sleeps) == 2


def test_swap_rename_failure_changes_nothing(tmp_path):
    install, staging = make_install(tmp_path)

    def locked(src, dst):
        raise PermissionError(13, "in use")

    result = au.apply_portable_swap(
        install,
        staging,
        wait_for_exit=lambda: True,
        rename=locked,
        sleep=lambda _: None,
    )
    assert not result.success
    assert "in use" in result.error
    assert_untouched(install)


def test_swap_waits_for_old_process(tmp_path):
    install, staging = make_install(tmp_path)
    result = au.apply_portable_swap(install, staging, wait_for_exit=lambda: False)
    assert not result.success
    assert read(os.path.join(install, "wLib.exe")) == "old"


def test_helper_writes_result_and_relaunches(tmp_path):
    install, staging = make_install(tmp_path)
    result_path = os.path.join(str(tmp_path), "data", au.RESULT_FILE_NAME)
    spawned = []
    args = au.parse_apply_update_args(
        ["wLib.exe", "--apply-update", install, "--wait-pid", "4242", "--relaunch"]
    )
    assert args == au.ApplyUpdateArgs(install, 4242, True)
    code = au.run_apply_update_helper(
        args,
        staging=staging,
        result_path=result_path,
        spawn=lambda cmd: spawned.append(cmd) or 1,
        own_pid=77,
        wait_for_exit=lambda: True,
    )
    assert code == 0
    assert au.read_result(result_path) == {
        "success": True,
        "error": "",
        "version": "1.2.0",
        "kind": "windows-portable",
    }
    assert spawned == [[os.path.join(install, "wLib.exe"), "--after-update", "77"]]


def test_helper_relaunches_old_version_after_failure(tmp_path):
    install, staging = make_install(tmp_path)
    result_path = os.path.join(str(tmp_path), au.RESULT_FILE_NAME)
    spawned = []
    args = au.ApplyUpdateArgs(install, 4242, relaunch=False)
    code = au.run_apply_update_helper(
        args,
        staging=staging,
        result_path=result_path,
        spawn=lambda cmd: spawned.append(cmd) or 1,
        own_pid=77,
        wait_for_exit=lambda: False,
    )
    assert code == 1
    assert au.read_result(result_path)["success"] is False
    assert spawned and spawned[0][0] == os.path.join(install, "wLib.exe")


@pytest.mark.parametrize(
    "argv",
    [
        ["wLib.exe", "--apply-update"],
        ["wLib.exe", "--apply-update", "C:\\x", "--wait-pid", "abc"],
        ["wLib.exe", "--apply-update", "--wait-pid", "5"],
    ],
)
def test_apply_update_args_invalid(argv):
    assert au.parse_apply_update_args(argv) is None


def test_finish_commands():
    portable = au.PendingUpdate(
        kind="windows-portable",
        version="1.2.0",
        from_version="1.0.0",
        path="C:\\Games\\wLib.update",
        install="C:\\Games\\wLib",
        relaunch=True,
    )
    assert au.finish_command(portable, 9) == [
        os.path.join("C:\\Games\\wLib.update", "wLib.exe"),
        "--apply-update",
        "C:\\Games\\wLib",
        "--wait-pid",
        "9",
        "--relaunch",
    ]
    msi = au.PendingUpdate(
        kind="windows-msi",
        version="1.2.0",
        from_version="1.0.0",
        path="C:\\c\\wLib-1.2.0.msi",
        log_path="C:\\c\\msi.log",
    )
    assert au.finish_command(msi, 9) == [
        "msiexec",
        "/i",
        "C:\\c\\wLib-1.2.0.msi",
        "/passive",
        "/norestart",
        "WLIB_RELAUNCH=0",
        "/l*v",
        "C:\\c\\msi.log",
    ]


# ── 2.8 startup cleanup and 3.4 startup outcome ────────────────────────────


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("x")


def test_cleanup_keeps_pending_files(tmp_path):
    staging = os.path.join(str(tmp_path), "cache", "app-update")
    pending_msi = os.path.join(staging, "wLib-1.2.0.msi")
    touch(pending_msi)
    touch(os.path.join(staging, "wLib-1.1.0.msi"))
    touch(os.path.join(staging, "old.zip.part"))
    appimage_dir = os.path.join(str(tmp_path), "apps")
    appimage = os.path.join(appimage_dir, "wLib.AppImage")
    touch(appimage)
    touch(os.path.join(appimage_dir, ".wlib-update-1.2.0.part"))
    touch(os.path.join(appimage_dir, "other.part"))
    install = os.path.join(str(tmp_path), "portable", "wLib")
    touch(os.path.join(install, "wLib.exe"))
    touch(os.path.join(install, au.PORTABLE_OLD_PREFIX + "12", "wLib.exe"))
    touch(os.path.join(install + ".update", "wLib.exe"))

    removed = au.cleanup_stale_update_files(
        staging_dir=staging,
        keep=[pending_msi],
        appimage=appimage,
        portable_install=install,
    )
    assert os.path.exists(pending_msi)
    assert not os.path.exists(os.path.join(staging, "wLib-1.1.0.msi"))
    assert not os.path.exists(os.path.join(staging, "old.zip.part"))
    assert not os.path.exists(os.path.join(appimage_dir, ".wlib-update-1.2.0.part"))
    assert os.path.exists(os.path.join(appimage_dir, "other.part"))
    assert os.path.exists(appimage)
    assert not os.path.exists(install + ".update")
    assert os.listdir(install) == ["wLib.exe"]
    assert len(removed) == 5


def test_cleanup_keeps_the_users_folders_beside_the_install(tmp_path):
    """wLib.exe in `Games`: `Games.old` and `Games.update` can be the user's."""
    install = os.path.join(str(tmp_path), "Games")
    touch(os.path.join(install, "wLib.exe"))
    kept = [
        os.path.join(install + ".old", "wLib.exe"),
        os.path.join(install + ".old", "My Game", "game.exe"),
        os.path.join(install + ".update", "wLib.exe"),
        os.path.join(install + ".update", "My Game", "game.exe"),
        os.path.join(install, "My Game", "game.exe"),
    ]
    for path in kept:
        touch(path)
    removed = au.cleanup_stale_update_files(
        staging_dir=os.path.join(str(tmp_path), "none"), portable_install=install
    )
    assert removed == []
    assert all(os.path.exists(path) for path in kept)


def test_cleanup_keeps_staged_portable_folder(tmp_path):
    install = os.path.join(str(tmp_path), "wLib")
    touch(os.path.join(install + ".update", "wLib.exe"))
    _ = au.cleanup_stale_update_files(
        staging_dir=os.path.join(str(tmp_path), "none"),
        keep=[install + ".update"],
        portable_install=install,
    )
    assert os.path.exists(os.path.join(install + ".update", "wLib.exe"))


def test_pending_round_trip(tmp_path):
    path = os.path.join(str(tmp_path), au.PENDING_FILE_NAME)
    pending = au.PendingUpdate(
        "windows-msi", "1.2.0", "1.0.0", "C:\\m.msi", log_path="l"
    )
    au.write_pending(path, pending)
    assert au.read_pending(path) == pending
    with open(path, "w") as f:
        f.write('{"kind": "appimage"}')
    assert au.read_pending(path) is None


def test_outcome_msi_failed(tmp_path):
    pending = au.PendingUpdate(
        "windows-msi", "1.2.0", "1.0.0", "m.msi", log_path="C:\\log.txt", launched=True
    )
    outcome = au.resolve_startup_outcome(pending, None, "1.0.0")
    assert outcome.failure is not None
    assert outcome.failure["log_path"] == "C:\\log.txt"
    assert outcome.pending is None
    assert outcome.keep_paths == ["C:\\log.txt"]


def test_outcome_msi_success():
    pending = au.PendingUpdate("windows-msi", "1.2.0", "1.0.0", "m.msi", launched=True)
    outcome = au.resolve_startup_outcome(pending, None, "1.2.0")
    assert outcome.failure is None and outcome.pending is None


def test_outcome_portable_failure_from_result():
    result = {"success": False, "error": "A file is in use", "version": "1.2.0"}
    outcome = au.resolve_startup_outcome(None, result, "1.0.0")
    assert outcome.failure == {
        "error": "A file is in use",
        "log_path": "",
        "version": "1.2.0",
    }


def test_a_failed_update_is_told_in_the_language_of_the_new_start(
    tmp_path, in_language
):
    install, staging = make_install(tmp_path)
    result_path = os.path.join(str(tmp_path), au.RESULT_FILE_NAME)
    _ = au.run_apply_update_helper(
        au.ApplyUpdateArgs(install, 4242, relaunch=False),
        staging=staging,
        result_path=result_path,
        spawn=lambda _cmd: 1,
        own_pid=77,
        wait_for_exit=lambda: False,
    )
    result = au.read_result(result_path)
    english = "The old wLib did not close in time."
    assert result["error"] == english
    shown = in_language()

    def failure(data):
        return shown(au.resolve_startup_outcome(None, data, "1.0.0").failure)["error"]

    assert failure(result) == f"⟦{english}⟧"
    # The helper of an older wLib writes no record.
    del result["error_message"]
    assert failure(result) == english


def test_outcome_not_launched_keeps_staging(tmp_path):
    msi = os.path.join(str(tmp_path), "wLib-1.2.0.msi")
    touch(msi)
    pending = au.PendingUpdate("windows-msi", "1.2.0", "1.0.0", msi)
    outcome = au.resolve_startup_outcome(pending, None, "1.0.0")
    assert outcome.pending == pending
    assert outcome.keep_paths == [msi]
    assert outcome.failure is None


# ── 3.1 waiting for the old process ────────────────────────────────────────


def test_wait_for_pid_exit_real_process():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.6)"])
    started = time.monotonic()
    threading.Thread(target=proc.wait, daemon=True).start()  # Reap it on Linux.
    assert au.wait_for_pid_exit(proc.pid, timeout=20)
    assert time.monotonic() - started >= 0.3
    assert not au.pid_alive(proc.pid)


def test_wait_for_pid_exit_time_limit():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        started = time.monotonic()
        assert not au.wait_for_pid_exit(proc.pid, timeout=0.5)
        assert 0.4 <= time.monotonic() - started < 10
        assert au.pid_alive(proc.pid)
    finally:
        proc.kill()
        _ = proc.wait()


def test_after_update_arg():
    assert au.parse_after_update_pid(["wlib", "--after-update", "123"]) == 123
    assert au.parse_after_update_pid(["wlib", "--after-update"]) is None
    assert au.parse_after_update_pid(["wlib", "--after-update", "x"]) is None
    assert au.parse_after_update_pid(["wlib"]) is None


def test_versions():
    assert au.is_newer_version("1.2.0", "1.0.9")
    assert not au.is_newer_version("1.0.0", "1.0.0")
    assert not au.is_newer_version("", "1.0.0")


def test_read_installed_version(tmp_path):
    assert au.read_installed_version(str(tmp_path)) == ""
    (tmp_path / "VERSION").write_text("v1.2.0\n")
    assert au.read_installed_version(str(tmp_path)) == "1.2.0"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows inherits the environment")
def test_spawn_detached_passes_on_only_the_users_ca_bundle(monkeypatch):
    seen = {}

    class FakeProcess:
        pid = 7

    def fake_popen(_command, **kwargs):
        seen.update(kwargs["env"])
        return FakeProcess()

    monkeypatch.setattr(au.subprocess, "Popen", fake_popen)
    packaged = "/tmp/.mount_wLib-vOLD/usr/bin/_internal/certifi/cacert.pem"
    monkeypatch.setenv("SSL_CERT_FILE", packaged)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", packaged)
    monkeypatch.setenv("CURL_CA_BUNDLE", "/etc/corporate-ca.pem")

    assert au.spawn_detached(["wLib.AppImage"]) == 7

    assert "SSL_CERT_FILE" not in seen
    assert "REQUESTS_CA_BUNDLE" not in seen
    assert seen["CURL_CA_BUNDLE"] == "/etc/corporate-ca.pem"
