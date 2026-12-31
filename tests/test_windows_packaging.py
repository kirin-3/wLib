# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
WINDOWS_PACKAGING = REPOSITORY_ROOT / "packaging" / "windows"


def test_windows_resource_and_build_inputs_exist():
    required = (
        REPOSITORY_ROOT / "uv.lock",
        WINDOWS_PACKAGING / "wlib.spec",
        WINDOWS_PACKAGING / "wLib.wxs",
        WINDOWS_PACKAGING / "wlib.ico",
        REPOSITORY_ROOT / "scripts" / "build-windows.ps1",
    )

    assert all(path.is_file() for path in required)
    assert (WINDOWS_PACKAGING / "wlib.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_the_icon_files_belong_together():
    """scripts/make_icons.py makes them all; the tray one goes into both builds."""
    small = (REPOSITORY_ROOT / "packaging" / "icon-small.svg").read_bytes()
    assert (REPOSITORY_ROOT / "extension" / "icon.svg").read_bytes() == small
    header = (WINDOWS_PACKAGING / "wlib.ico").read_bytes()
    count = int.from_bytes(header[4:6], "little")
    sizes = [header[6 + 16 * index] or 256 for index in range(count)]
    assert sizes == [16, 20, 24, 32, 40, 48, 64, 128, 256]
    for build in (
        WINDOWS_PACKAGING / "wlib.spec",
        REPOSITORY_ROOT / "scripts" / "build.sh",
        REPOSITORY_ROOT / "nix" / "package.nix",
    ):
        assert "wlib-tray.png" in build.read_text(encoding="utf-8"), build
        assert "locales" in build.read_text(encoding="utf-8"), build


def test_pyinstaller_spec_contains_required_windows_payload():
    spec = (WINDOWS_PACKAGING / "wlib.spec").read_text(encoding="utf-8")

    for required_text in (
        'name="wLib"',
        "console=False",
        '"ui/dist"',
        '"extension"',
        'collect_data_files("certifi")',
        '"PyQt6.QtWebEngineWidgets"',
        '"gi"',
        '"PySide6"',
    ):
        assert required_text in spec
    assert "playwright" not in spec.lower()


def test_msi_metadata_is_per_user_x64_and_data_safe():
    wxs = (WINDOWS_PACKAGING / "wLib.wxs").read_text(encoding="utf-8")
    build_script = (REPOSITORY_ROOT / "scripts" / "build-windows.ps1").read_text(
        encoding="utf-8"
    )

    assert 'Scope="perUser"' in wxs
    assert 'Id="PerUserProgramFilesFolder"' in wxs
    assert 'UpgradeCode="ECB1D2B7-1B92-470A-BF78-6E18825C99B8"' in wxs
    assert "INSTALLDESKTOPSHORTCUT = 1" in wxs
    assert 'Property="INSTALLDESKTOPSHORTCUT" CheckBoxValue="1"' in wxs
    assert '<Property Id="INSTALLDESKTOPSHORTCUT" Secure="yes" />' in wxs
    assert 'Value="LaunchWLib"' in wxs
    # An uninstall takes the login entry back, an upgrade keeps it.
    assert "wLib.exe&quot; --remove-login-entry" in wxs
    assert "REMOVE=&quot;ALL&quot; AND NOT UPGRADINGPRODUCTCODE" in wxs
    assert "LOCALAPPDATA\\wLib" not in wxs
    assert "-ext WixToolset.UI.wixext" in build_script
    assert "-arch x64" in build_script
    assert "windows-x64-portable.zip" in build_script
    assert "windows-x64.msi" in build_script
    assert "SHA256SUMS.txt" in build_script
    assert "Compress-ArchiveWithRetry" in build_script
    # Without the pipe the build goes on before the smoke test has a result.
    assert "& $Executable --smoke-test | Out-Host" in build_script


def test_windows_build_rejects_four_part_msi_versions():
    build_script = (REPOSITORY_ROOT / "scripts" / "build-windows.ps1").read_text(
        encoding="utf-8"
    )

    assert "Version must contain exactly three numeric parts" in build_script
    assert "(?:\\.[0-9]+)?$" not in build_script


@pytest.mark.skipif(
    not (REPOSITORY_ROOT / "ui" / "dist" / "index.html").is_file(),
    reason="smoke mode requires the built UI (cd ui && npm run build)",
)
def test_source_smoke_mode_uses_isolated_data_directory(tmp_path):
    smoke_data = tmp_path / "data"
    env = os.environ.copy()
    env["WLIB_DATA_DIR"] = str(smoke_data)
    process = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "main.py"), "--smoke-test"],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert process.returncode == 0, process.stderr
    payload = json.loads(process.stdout.strip().splitlines()[-1])
    assert payload["success"] is True
    assert payload["data_dir"] == str(smoke_data)
    assert (smoke_data / "wlib.db").is_file()


def test_smoke_mode_without_data_override_uses_a_temporary_directory(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    local_app_data = tmp_path / "local-app-data"
    local_app_data.mkdir()
    env = os.environ.copy()
    for name in ("WLIB_DATA_DIR", "XDG_DATA_HOME"):
        env.pop(name, None)
    env["HOME"] = str(home)
    env["USERPROFILE"] = str(home)
    env["LOCALAPPDATA"] = str(local_app_data)

    process = subprocess.run(
        [sys.executable, str(REPOSITORY_ROOT / "main.py"), "--smoke-test"],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    output = process.stdout + process.stderr
    payloads = [
        json.loads(line) for line in output.splitlines() if line.strip().startswith("{")
    ]
    assert payloads
    payload = payloads[-1]
    data_dir = Path(str(payload["data_dir"]))

    assert data_dir != home / ".local" / "share" / "wLib"
    assert data_dir != local_app_data / "wLib"
    assert not (home / ".local" / "share" / "wLib").exists()
    assert not (local_app_data / "wLib").exists()


def test_msi_asks_a_new_user_for_the_data_folder_and_only_leaves_a_wish():
    import xml.etree.ElementTree as ElementTree

    from core.data_folder_start import MSI_KEY, MSI_VALUE

    name = "{http://wixtoolset.org/schemas/v4/wxs}"
    root = ElementTree.parse(WINDOWS_PACKAGING / "wLib.wxs").getroot()

    def one(tag: str, **attributes: str):
        found = [
            item
            for item in root.iter(name + tag)
            if all(item.get(key) == value for key, value in attributes.items())
        ]
        assert len(found) == 1, (tag, attributes, len(found))
        return found[0]

    # A public property, and a folder without files that the setup never touches.
    assert one("Property", Id="WLIBDATAFOLDER").get("Secure") == "yes"
    folder = one("Directory", Id="WLIBDATAFOLDER")
    assert folder.get("Name") == "wLib" and len(folder) == 0
    assert folder in one("StandardDirectory", Id="LocalAppDataFolder")
    for tag in ("Component", "Files", "ComponentGroup", "RemoveFolder", "CreateFolder"):
        for item in root.iter(name + tag):
            assert item.get("Directory") != "WLIBDATAFOLDER"

    # wLib reads this value; it is the only trace of the page.
    value = one("RegistryValue", Name=MSI_VALUE)
    assert (value.get("Root"), value.get("Key")) == ("HKCU", MSI_KEY)
    assert value.get("Value") == "[WLIBDATAFOLDER]"
    one("ComponentRef", Id="WLibRequestedDataFolder")

    # A library or a chosen folder skips the page, both ways.
    found = {search.get("Name") for search in root.iter(name + "FileSearch")}
    assert found == {"wlib.db", "data-location.json"}
    steps = [
        (item.get("Dialog"), item.get("Control"), item.get("Value"), condition)
        for item in root.iter(name + "Publish")
        if (condition := item.get("Condition") or "") and item.get("Dialog")
    ]
    known = "WLIBLIBRARYFOUND OR WLIBCHOICEFOUND"
    assert ("WLibShortcutDlg", "Next", "VerifyReadyDlg", known) in steps
    assert ("WLibShortcutDlg", "Next", "WLibDataDlg", f"NOT ({known})") in steps
    # Browse writes to the property, and OK of the stock dialog does something.
    events = [
        (item.get("Dialog"), item.get("Control"), item.get("Event"), item.get("Value"))
        for item in root.iter(name + "Publish")
    ]
    assert ("WLibDataDlg", "Browse", "SpawnDialog", "BrowseDlg") in events
    assert ("BrowseDlg", "OK", "SetTargetPath", "[_BrowseProperty]") in events
    assert ("BrowseDlg", "OK", "EndDialog", "Return") in events
    # A UNC path stays on the page with a message.
    unc = 'WLIBDATAFOLDER << "\\\\"'
    leaving = {step[2]: step[3] for step in steps if step[0] == "WLibDataDlg"}
    assert leaving == {
        "WLibNetworkFolderDlg": unc,
        "WLIBDATAFOLDER": f"NOT ({unc})",
        "VerifyReadyDlg": f"NOT ({unc})",
    }


def test_msi_lifecycle_test_covers_the_data_folder():
    script = (REPOSITORY_ROOT / "scripts" / "test-windows-msi.ps1").read_text(
        encoding="utf-8"
    )
    assert "WLIBDATAFOLDER=" in script and "RequestedDataFolder" in script
    for step in ("Repair", "Major upgrade", "Start after the upgrade", "Uninstall"):
        assert f'Assert-DataKept "{step}"' in script
