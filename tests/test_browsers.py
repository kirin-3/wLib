# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from core import browsers


@pytest.fixture(autouse=True)
def _reset_browser_cache():
    browsers.clear_cache()
    yield
    browsers.clear_cache()


# ---------------------------------------------------------------------------
# 1.1 Exec parser and browser_argv
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exec_line", "expected"),
    [
        # Real Firefox
        (
            "/usr/lib/firefox/firefox %u",
            ["/usr/lib/firefox/firefox", "https://example.com/thread/1"],
        ),
        # Real Chrome
        (
            "/usr/bin/google-chrome-stable %U",
            ["/usr/bin/google-chrome-stable", "https://example.com/thread/1"],
        ),
        # Real Vivaldi private action (no %u)
        (
            "/usr/bin/vivaldi-stable --incognito",
            ["/usr/bin/vivaldi-stable", "--incognito", "https://example.com/thread/1"],
        ),
        # Real LibreWolf
        (
            "/usr/lib/librewolf/librewolf %u",
            ["/usr/lib/librewolf/librewolf", "https://example.com/thread/1"],
        ),
        # Real Zen
        (
            "/opt/zen-browser-bin/zen-bin %u",
            ["/opt/zen-browser-bin/zen-bin", "https://example.com/thread/1"],
        ),
        # Real Flatpak Firefox with @@u %u @@
        (
            "/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=firefox "
            "--file-forwarding org.mozilla.firefox @@u %u @@",
            [
                "/usr/bin/flatpak",
                "run",
                "--branch=stable",
                "--arch=x86_64",
                "--command=firefox",
                "--file-forwarding",
                "org.mozilla.firefox",
                "https://example.com/thread/1",
            ],
        ),
        # Real Snap Firefox with env prefix
        (
            "env BAMF_DESKTOP_FILE_HINT=/var/lib/snapd/desktop/applications/"
            "firefox_firefox.desktop /snap/bin/firefox %u",
            [
                "env",
                "BAMF_DESKTOP_FILE_HINT=/var/lib/snapd/desktop/applications/"
                "firefox_firefox.desktop",
                "/snap/bin/firefox",
                "https://example.com/thread/1",
            ],
        ),
    ],
)
def test_browser_argv_real_exec_lines(exec_line: str, expected: list[str]):
    info = browsers.BrowserInfo(
        id="test.desktop",
        name="Test",
        command=browsers.parse_desktop_exec(exec_line),
    )
    assert browsers.browser_argv(info, "https://example.com/thread/1") == expected


def test_desktop_exec_quoting_and_field_codes():
    exec_line = (
        r'"/opt/My Browser/bin/web \"app\"" --title=%c --icon %i --loc %k '
        r"--pct=100%% --file %f"
    )
    info = browsers.BrowserInfo(
        id="custom.desktop",
        name="Custom",
        command=browsers.parse_desktop_exec(exec_line),
    )
    argv = browsers.browser_argv(info, "https://example.com/a")
    assert argv == [
        '/opt/My Browser/bin/web "app"',
        "--title=",
        "--icon",
        "--loc",
        "--pct=100%",
        "--file",
        "https://example.com/a",
    ]


def test_desktop_exec_handles_uppercase_f_and_escaped_space():
    exec_line = r"/opt/My\sBrowser/browser %F"
    info = browsers.BrowserInfo(
        id="spaced.desktop",
        name="Spaced",
        command=browsers.parse_desktop_exec(exec_line),
    )
    assert browsers.browser_argv(info, "https://example.com/p") == [
        "/opt/My Browser/browser",
        "https://example.com/p",
    ]


def test_browser_argv_keeps_url_as_single_argv_item():
    info = browsers.BrowserInfo(
        id="firefox.desktop",
        name="Firefox",
        command=browsers.parse_desktop_exec("/usr/bin/firefox %u"),
        private_command=browsers.parse_desktop_exec(
            "/usr/bin/firefox --private-window"
        ),
    )
    tricky_url = 'https://example.com/path with "quotes" --extra-flag'
    argv = browsers.browser_argv(info, tricky_url, private=False)
    assert argv == ["/usr/bin/firefox", tricky_url]
    assert len(argv) == 2

    private_argv = browsers.browser_argv(info, tricky_url, private=True)
    assert private_argv == ["/usr/bin/firefox", "--private-window", tricky_url]
    assert len(private_argv) == 3


def test_browser_argv_private_raises_when_unsupported():
    info = browsers.BrowserInfo(
        id="unknown.desktop",
        name="Plain Browser",
        command=("/usr/bin/plain-browser", "%u"),
        private_command=None,
    )
    assert info.supports_private is False
    with pytest.raises(ValueError, match="no private window"):
        browsers.browser_argv(info, "https://example.com", private=True)


# ---------------------------------------------------------------------------
# 1.2 Linux discovery
# ---------------------------------------------------------------------------


def _write_desktop(folder: Path, filename: str, content: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(content, encoding="utf-8")
    return path


def test_linux_discovery_filters_non_browsers_and_handles_overrides(tmp_path: Path):
    user_dir = tmp_path / "user" / "applications"
    sys_dir = tmp_path / "sys" / "applications"
    flatpak_dir = tmp_path / "flatpak" / "applications"

    # Chat app claims https, but has no WebBrowser category -> excluded
    _write_desktop(
        sys_dir,
        "chatgpt.desktop",
        """[Desktop Entry]
Type=Application
Name=ChatGPT
Exec=/usr/bin/chatgpt %u
Categories=Network;Chat;
MimeType=x-scheme-handler/https;x-scheme-handler/http;
""",
    )

    # Browser in system folder
    _write_desktop(
        sys_dir,
        "librewolf.desktop",
        """[Desktop Entry]
Type=Application
Name=LibreWolf
Exec=/usr/lib/librewolf/librewolf %u
Categories=Network;WebBrowser;
MimeType=text/html;x-scheme-handler/https;
""",
    )

    # Hidden browser in user folder hides the system entry with the same desktop id
    _write_desktop(
        sys_dir,
        "hidden-browser.desktop",
        """[Desktop Entry]
Type=Application
Name=Old Browser
Exec=/usr/bin/old-browser %u
Categories=WebBrowser;
MimeType=x-scheme-handler/https;
""",
    )
    _write_desktop(
        user_dir,
        "hidden-browser.desktop",
        """[Desktop Entry]
Type=Application
Name=Old Browser
Exec=/usr/bin/old-browser %u
Categories=WebBrowser;
MimeType=x-scheme-handler/https;
Hidden=true
""",
    )

    # User override replaces system entry for same id
    _write_desktop(
        sys_dir,
        "vivaldi-stable.desktop",
        """[Desktop Entry]
Type=Application
Name=Vivaldi System
Exec=/usr/bin/vivaldi-stable %U
Categories=Network;WebBrowser;
MimeType=x-scheme-handler/https;
""",
    )
    _write_desktop(
        user_dir,
        "vivaldi-stable.desktop",
        """[Desktop Entry]
Type=Application
Name=Vivaldi User
Exec=/opt/vivaldi/vivaldi %U
Categories=Network;WebBrowser;
MimeType=x-scheme-handler/https;
""",
    )

    # Flatpak export browser
    _write_desktop(
        flatpak_dir,
        "org.mozilla.firefox.desktop",
        """[Desktop Entry]
Type=Application
Name=Firefox
Exec=/usr/bin/flatpak run --branch=stable --arch=x86_64 --command=firefox --file-forwarding org.mozilla.firefox @@u %u @@
Categories=Network;WebBrowser;
MimeType=x-scheme-handler/http;x-scheme-handler/https;
""",
    )

    # WebBrowser without http/https scheme -> excluded
    _write_desktop(
        sys_dir,
        "offline-viewer.desktop",
        """[Desktop Entry]
Type=Application
Name=Offline Viewer
Exec=/usr/bin/offline-viewer %f
Categories=WebBrowser;
MimeType=text/html;
""",
    )

    found = browsers._discover_linux_browsers(
        [str(user_dir), str(sys_dir), str(flatpak_dir)]
    )
    ids = [b.id for b in found]
    assert ids == [
        "org.mozilla.firefox.desktop",
        "librewolf.desktop",
        "vivaldi-stable.desktop",
    ]
    by_id = {b.id: b for b in found}
    assert by_id["vivaldi-stable.desktop"].name == "Vivaldi User"
    assert by_id["vivaldi-stable.desktop"].command == ("/opt/vivaldi/vivaldi", "%U")
    assert by_id["org.mozilla.firefox.desktop"].supports_private is True
    assert browsers.browser_argv(
        by_id["org.mozilla.firefox.desktop"], "https://example.com", private=True
    ) == [
        "/usr/bin/flatpak",
        "run",
        "--branch=stable",
        "--arch=x86_64",
        "--command=firefox",
        "--file-forwarding",
        "org.mozilla.firefox",
        "--private-window",
        "https://example.com",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux XDG application dirs")
def test_linux_application_dirs_order_native(tmp_path: Path):
    home = str(tmp_path / "home")
    data_home = str(tmp_path / "xdg-data")
    env = {
        "XDG_DATA_HOME": data_home,
        "XDG_DATA_DIRS": "/custom/share:/usr/local/share:/usr/share",
    }
    dirs = browsers._linux_application_dirs(environ=env, home=home, flatpak=False)
    assert dirs == [
        os.path.normpath(os.path.join(data_home, "applications")),
        "/custom/share/applications",
        "/usr/local/share/applications",
        "/usr/share/applications",
        os.path.normpath(
            os.path.join(home, ".local/share/flatpak/exports/share/applications")
        ),
        "/var/lib/flatpak/exports/share/applications",
        "/var/lib/snapd/desktop/applications",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux Flatpak application dirs")
def test_linux_application_dirs_flatpak_uses_run_host_and_host_xdg(tmp_path: Path):
    home = str(tmp_path / "home")
    env = {"HOST_XDG_DATA_HOME": str(tmp_path / "host-data")}
    dirs = browsers._linux_application_dirs(
        environ=env,
        home=home,
        flatpak=True,
        host_xdg_data_dirs_reader=lambda: (
            "/run/current-system/sw/share:/usr/local/share:/usr/share"
        ),
    )
    assert dirs[0] == os.path.normpath(
        os.path.join(tmp_path / "host-data", "applications")
    )
    assert "/run/current-system/sw/share/applications" in dirs
    assert "/run/host/usr/local/share/applications" in dirs
    assert "/run/host/usr/share/applications" in dirs
    assert "/var/lib/flatpak/exports/share/applications" in dirs
    assert "/var/lib/snapd/desktop/applications" in dirs
    # Must never expose the sandbox's own /usr/share/applications
    assert "/usr/share/applications" not in dirs


def test_linux_default_browser_uses_xdg_settings_then_xdg_mime(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "xdg-settings":
            return subprocess.CompletedProcess(
                cmd, 0, stdout="librewolf.desktop\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(browsers, "host_command", lambda c: list(c))
    monkeypatch.setattr(browsers, "host_open_env", lambda: {})
    monkeypatch.setattr(browsers.subprocess, "run", fake_run)

    assert browsers._linux_default_browser_id() == "librewolf.desktop"
    assert calls == [["xdg-settings", "get", "default-web-browser"]]


def test_linux_default_browser_falls_back_to_xdg_mime_and_none(monkeypatch):
    calls: list[list[str]] = []

    def fake_run_fallback(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "xdg-settings":
            raise FileNotFoundError("xdg-settings")
        return subprocess.CompletedProcess(cmd, 0, stdout="zen.desktop\n", stderr="")

    monkeypatch.setattr(browsers, "host_command", lambda c: list(c))
    monkeypatch.setattr(browsers, "host_open_env", lambda: {})
    monkeypatch.setattr(browsers.subprocess, "run", fake_run_fallback)

    assert browsers._linux_default_browser_id() == "zen.desktop"
    assert calls == [
        ["xdg-settings", "get", "default-web-browser"],
        ["xdg-mime", "query", "default", "x-scheme-handler/https"],
    ]

    # When both tools are missing, returns None
    def fake_run_missing(cmd, **kwargs):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(browsers.subprocess, "run", fake_run_missing)
    assert browsers._linux_default_browser_id() is None


# ---------------------------------------------------------------------------
# 1.3 Private-window command (desktop actions + flag table)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action_name", "action_exec", "expected_argv"),
    [
        (
            "new-private-window",
            "/usr/bin/vivaldi-stable --incognito",
            ["/usr/bin/vivaldi-stable", "--incognito", "https://example.com"],
        ),
        (
            "new-incognito-window",
            "/usr/bin/custom-chromium --incognito %U",
            ["/usr/bin/custom-chromium", "--incognito", "https://example.com"],
        ),
        (
            "private-window",
            "/usr/bin/mybrowser --my-private-flag %u",
            ["/usr/bin/mybrowser", "--my-private-flag", "https://example.com"],
        ),
    ],
)
def test_private_command_prefers_desktop_action(
    tmp_path: Path, action_name: str, action_exec: str, expected_argv: list[str]
):
    app_dir = tmp_path / "applications"
    _write_desktop(
        app_dir,
        "browser.desktop",
        f"""[Desktop Entry]
Type=Application
Name=My Browser
Exec=/usr/bin/firefox %u
Categories=WebBrowser;
MimeType=x-scheme-handler/https;
[Desktop Action {action_name}]
Name=Private
Exec={action_exec}
""",
    )
    found = browsers._discover_linux_browsers([str(app_dir)])
    assert len(found) == 1
    assert (
        browsers.browser_argv(found[0], "https://example.com", private=True)
        == expected_argv
    )


@pytest.mark.parametrize(
    ("executable", "expected_flag"),
    [
        ("/usr/bin/firefox", "--private-window"),
        ("/usr/lib/librewolf/librewolf", "--private-window"),
        ("/opt/zen/zen", "--private-window"),
        ("/opt/zen-browser-bin/zen-bin", "--private-window"),
        ("/usr/bin/waterfox", "--private-window"),
        ("/usr/bin/floorp", "--private-window"),
        (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "--incognito"),
        ("/usr/bin/google-chrome-stable", "--incognito"),
        ("/usr/bin/chromium-browser", "--incognito"),
        ("/usr/bin/brave-browser", "--incognito"),
        ("/usr/bin/vivaldi-stable", "--incognito"),
        (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "--inprivate",
        ),
        ("/usr/bin/microsoft-edge-stable", "--inprivate"),
        ("/usr/bin/opera-developer", "--private"),
    ],
)
def test_private_flag_table_rows(executable: str, expected_flag: str):
    assert browsers.private_flag_for_executable(executable) == expected_flag


def test_unknown_browser_without_action_has_no_private_command(tmp_path: Path):
    app_dir = tmp_path / "applications"
    _write_desktop(
        app_dir,
        "mystery.desktop",
        """[Desktop Entry]
Type=Application
Name=Mystery Browser
Exec=/usr/bin/mystery-browser %u
Categories=WebBrowser;
MimeType=x-scheme-handler/https;
""",
    )
    found = browsers._discover_linux_browsers([str(app_dir)])
    assert len(found) == 1
    assert found[0].private_command is None
    assert found[0].supports_private is False


# ---------------------------------------------------------------------------
# 1.4 Windows discovery with a fake registry reader
# ---------------------------------------------------------------------------


class _FakeRegistry:
    def __init__(
        self,
        subkeys: dict[tuple[str, str], list[str]],
        values: dict[tuple[str, str, str], str],
    ) -> None:
        self._subkeys = subkeys
        self._values = values

    def enum_subkeys(self, hive: str, subkey: str) -> Sequence[str]:
        return self._subkeys.get((hive, subkey), ())

    def get_value(self, hive: str, subkey: str, name: str = "") -> str | None:
        return self._values.get((hive, subkey, name))


def test_windows_discovery_leaves_out_internet_explorer():
    base = r"SOFTWARE\Clients\StartMenuInternet"
    reader = _FakeRegistry(
        subkeys={("HKLM", base): ["IEXPLORE.EXE", "LibreWolf"]},
        values={
            ("HKLM", f"{base}\\IEXPLORE.EXE", ""): "Internet Explorer",
            (
                "HKLM",
                f"{base}\\IEXPLORE.EXE\\shell\\open\\command",
                "",
            ): r"C:\Program Files\Internet Explorer\iexplore.exe",
            ("HKLM", f"{base}\\LibreWolf", ""): "LibreWolf",
            (
                "HKLM",
                f"{base}\\LibreWolf\\shell\\open\\command",
                "",
            ): r"C:\Program Files\LibreWolf\librewolf.exe",
        },
    )
    found = browsers._discover_windows_browsers(reader)
    assert [item.name for item in found] == ["LibreWolf"]


def test_windows_discovery_hkcu_wins_and_resolves_default():
    base = r"SOFTWARE\Clients\StartMenuInternet"
    user_choice = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
    reader = _FakeRegistry(
        subkeys={
            ("HKCU", base): ["Google Chrome", "MysteryBrowser"],
            ("HKLM", base): [
                "Google Chrome",
                "Microsoft Edge",
                "Firefox-308046B0AF4A39CB",
            ],
        },
        values={
            # HKCU Chrome overrides HKLM Chrome
            ("HKCU", f"{base}\\Google Chrome", ""): "Google Chrome (User)",
            (
                "HKCU",
                f"{base}\\Google Chrome\\shell\\open\\command",
                "",
            ): r'"C:\Users\kirin\AppData\Local\Google\Chrome\Application\chrome.exe"',
            (
                "HKCU",
                f"{base}\\Google Chrome\\Capabilities\\URLAssociations",
                "https",
            ): "ChromeHTML.User",
            # HKLM Chrome (should be shadowed by HKCU)
            ("HKLM", f"{base}\\Google Chrome", ""): "Google Chrome",
            (
                "HKLM",
                f"{base}\\Google Chrome\\shell\\open\\command",
                "",
            ): r'"C:\Program Files\Google\Chrome\Application\chrome.exe"',
            # HKCU browser with unknown executable (no private mode)
            ("HKCU", f"{base}\\MysteryBrowser", ""): "Mystery",
            (
                "HKCU",
                f"{base}\\MysteryBrowser\\shell\\open\\command",
                "",
            ): r"C:\Program Files\Mystery\mystery.exe --url %1",
            # HKLM Edge
            ("HKLM", f"{base}\\Microsoft Edge", ""): "Microsoft Edge",
            (
                "HKLM",
                f"{base}\\Microsoft Edge\\shell\\open\\command",
                "",
            ): r'"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"',
            (
                "HKLM",
                f"{base}\\Microsoft Edge\\Capabilities\\URLAssociations",
                "https",
            ): "MSEdgeHTM",
            # HKLM Firefox
            ("HKLM", f"{base}\\Firefox-308046B0AF4A39CB", ""): "Mozilla Firefox",
            (
                "HKLM",
                f"{base}\\Firefox-308046B0AF4A39CB\\shell\\open\\command",
                "",
            ): r'"C:\Program Files\Mozilla Firefox\firefox.exe" -osint -url "%1"',
            (
                "HKLM",
                f"{base}\\Firefox-308046B0AF4A39CB\\Capabilities\\URLAssociations",
                "https",
            ): "FirefoxURL-308046B0AF4A39CB",
            # Default ProgId points to Edge
            ("HKCU", user_choice, "ProgId"): "MSEdgeHTM",
        },
    )

    found = browsers._discover_windows_browsers(reader)
    by_id = {b.id: b for b in found}
    assert set(by_id) == {
        "Google Chrome",
        "MysteryBrowser",
        "Microsoft Edge",
        "Firefox-308046B0AF4A39CB",
    }
    assert by_id["Google Chrome"].name == "Google Chrome (User)"
    assert by_id["Google Chrome"].command == (
        r"C:\Users\kirin\AppData\Local\Google\Chrome\Application\chrome.exe",
    )
    assert browsers.browser_argv(
        by_id["Google Chrome"], "https://example.com", private=True
    ) == [
        r"C:\Users\kirin\AppData\Local\Google\Chrome\Application\chrome.exe",
        "--incognito",
        "https://example.com",
    ]
    assert browsers.browser_argv(
        by_id["Microsoft Edge"], "https://example.com", private=True
    ) == [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "--inprivate",
        "https://example.com",
    ]
    assert browsers.browser_argv(
        by_id["Firefox-308046B0AF4A39CB"], "https://example.com", private=True
    ) == [
        r"C:\Program Files\Mozilla Firefox\firefox.exe",
        "--private-window",
        "https://example.com",
    ]
    assert by_id["MysteryBrowser"].command == (r"C:\Program Files\Mystery\mystery.exe",)
    assert by_id["MysteryBrowser"].private_command is None
    assert browsers._windows_default_browser_id(reader) == "Microsoft Edge"


# ---------------------------------------------------------------------------
# 1.5 30-second cache for list_browsers()
# ---------------------------------------------------------------------------


def test_list_browsers_cache_30_seconds(monkeypatch):
    clock = [100.0]
    calls = [0]

    def fake_discover():
        calls[0] += 1
        return [
            browsers.BrowserInfo(
                id=f"b{calls[0]}.desktop",
                name=f"Browser {calls[0]}",
                command=(f"/usr/bin/b{calls[0]}", "%u"),
            )
        ]

    monkeypatch.setattr(browsers, "is_windows", lambda: False)
    monkeypatch.setattr(browsers, "is_linux", lambda: True)
    monkeypatch.setattr(browsers, "_discover_linux_browsers", fake_discover)
    monkeypatch.setattr(browsers.time, "monotonic", lambda: clock[0])

    first = browsers.list_browsers()
    assert calls[0] == 1
    assert [b.id for b in first] == ["b1.desktop"]

    # Within 30 s: cache hit, no folder scan
    clock[0] = 129.9
    second = browsers.list_browsers()
    assert calls[0] == 1
    assert [b.id for b in second] == ["b1.desktop"]

    # Mutating returned list must not corrupt the cache
    second.clear()
    assert len(browsers.list_browsers()) == 1

    # After 30 s: cache expired, rescans
    clock[0] = 130.0
    third = browsers.list_browsers()
    assert calls[0] == 2
    assert [b.id for b in third] == ["b2.desktop"]


# ---------------------------------------------------------------------------
# 2.2 & 2.3 open_in_browser resolve logic and link kinds
# ---------------------------------------------------------------------------


def _make_api():
    from core import database
    from core.api import Api
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def test_open_in_browser_default_and_private_off_uses_system_opener(monkeypatch):
    api = _make_api()
    system_calls: list[tuple[str, str]] = []

    def fake_system(target: str, missing_error: str):
        system_calls.append((target, missing_error))
        return {"success": True}

    monkeypatch.setattr(api, "_open_with_system_handler", fake_system)
    monkeypatch.setattr(
        browsers,
        "list_browsers",
        lambda: (_ for _ in ()).throw(AssertionError("should not scan browsers")),
    )

    result = api.open_in_browser("https://example.com/thread/1")
    assert result == {"success": True}
    assert system_calls == [("https://example.com/thread/1", "No browser opener found")]


def test_open_in_browser_chosen_browser_and_private_branches(monkeypatch):
    from core import database
    from core.api_mixins import base as api_base

    api = _make_api()
    vivaldi = browsers.BrowserInfo(
        id="vivaldi-stable.desktop",
        name="Vivaldi",
        command=("/usr/bin/vivaldi-stable", "%U"),
        private_command=("/usr/bin/vivaldi-stable", "--incognito"),
    )
    plain = browsers.BrowserInfo(
        id="plain.desktop",
        name="Plain Browser",
        command=("/usr/bin/plain", "%u"),
        private_command=None,
    )
    launched: list[tuple[list[str], str]] = []

    monkeypatch.setattr(browsers, "list_browsers", lambda: [vivaldi, plain])
    monkeypatch.setattr(
        browsers, "default_browser_id", lambda: "vivaldi-stable.desktop"
    )
    monkeypatch.setattr(api_base, "is_windows", lambda platform=None: False)
    monkeypatch.setattr(
        api_base,
        "launch_browser_on_host",
        lambda argv, label="": launched.append((list(argv), label)) or (True, ""),
    )

    # Chosen browser, private off
    database.update_setting("link_browser", "vivaldi-stable.desktop")
    database.update_setting("link_browser_name", "Vivaldi")
    database.update_setting("link_private_window", "false")
    assert api.open_in_browser("https://example.com/t/1") == {"success": True}
    assert launched[-1] == (
        ["/usr/bin/vivaldi-stable", "https://example.com/t/1"],
        "Vivaldi",
    )

    # Chosen browser, private on -> page uses private, unknown kind counts as page
    database.update_setting("link_private_window", "true")
    assert api.open_in_browser("https://example.com/t/2", "weird") == {"success": True}
    assert launched[-1] == (
        ["/usr/bin/vivaldi-stable", "--incognito", "https://example.com/t/2"],
        "Vivaldi",
    )

    # Download and account links NEVER open in private
    assert api.open_in_browser("https://example.com/dl/1", "download") == {
        "success": True
    }
    assert launched[-1] == (
        ["/usr/bin/vivaldi-stable", "https://example.com/dl/1"],
        "Vivaldi",
    )
    assert api.open_in_browser("https://example.com/acct", "account") == {
        "success": True
    }
    assert launched[-1] == (
        ["/usr/bin/vivaldi-stable", "https://example.com/acct"],
        "Vivaldi",
    )

    # Missing chosen browser -> error with saved name, never falls back
    launched.clear()
    database.update_setting("link_browser", "zen.desktop")
    database.update_setting("link_browser_name", "Zen")
    missing = api.open_in_browser("https://example.com/t/3")
    assert missing["success"] is False
    assert (
        missing["error"] == "Zen is not installed. Choose another browser in Settings."
    )
    assert launched == []

    # Browser without private command -> error, never opens normal window
    database.update_setting("link_browser", "plain.desktop")
    database.update_setting("link_browser_name", "Plain Browser")
    no_priv = api.open_in_browser("https://example.com/t/4")
    assert no_priv["success"] is False
    assert no_priv["error"] == "Plain Browser has no private window option."
    assert launched == []

    # System default + private on + default unknown -> asks user to choose a browser
    database.update_setting("link_browser", "")
    database.update_setting("link_browser_name", "")
    monkeypatch.setattr(browsers, "default_browser_id", lambda: None)
    unknown = api.open_in_browser("https://example.com/t/5")
    assert unknown["success"] is False
    assert "Choose a browser in Settings" in str(unknown.get("error"))
    assert launched == []

    # System default + private on + default known -> uses default's private command
    monkeypatch.setattr(
        browsers, "default_browser_id", lambda: "vivaldi-stable.desktop"
    )
    assert api.open_in_browser("https://example.com/t/6") == {"success": True}
    assert launched[-1] == (
        ["/usr/bin/vivaldi-stable", "--incognito", "https://example.com/t/6"],
        "Vivaldi",
    )


def test_open_in_browser_windows_uses_no_console_window(monkeypatch):
    from unittest.mock import patch

    from core import database, host_platform
    from core.api_mixins import base as api_base

    api = _make_api()
    edge = browsers.BrowserInfo(
        id="Microsoft Edge",
        name="Microsoft Edge",
        command=(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",),
        private_command=(
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            "--inprivate",
        ),
    )
    database.update_setting("link_browser", "Microsoft Edge")
    database.update_setting("link_browser_name", "Microsoft Edge")
    database.update_setting("link_private_window", "true")
    monkeypatch.setattr(browsers, "list_browsers", lambda: [edge])
    monkeypatch.setattr(api_base, "is_windows", lambda platform=None: True)
    monkeypatch.setattr(host_platform, "is_windows", lambda platform=None: True)

    with patch("subprocess.Popen") as popen:
        result = api.open_in_browser("https://example.com/t/win")
    assert result == {"success": True}
    assert popen.call_args.args[0] == [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "--inprivate",
        "https://example.com/t/win",
    ]
    assert popen.call_args.kwargs["creationflags"] == host_platform.no_console_window()


def test_download_and_signin_never_use_private_window(monkeypatch):
    from core import database
    from core.api_mixins import base as api_base
    from core.update_downloads import UpdateDownloads

    api = _make_api()
    lw = browsers.BrowserInfo(
        id="librewolf.desktop",
        name="LibreWolf",
        command=("/usr/lib/librewolf/librewolf", "%u"),
        private_command=("/usr/lib/librewolf/librewolf", "--private-window", "%u"),
    )
    database.update_setting("link_browser", "librewolf.desktop")
    database.update_setting("link_browser_name", "LibreWolf")
    database.update_setting("link_private_window", "true")
    monkeypatch.setattr(browsers, "list_browsers", lambda: [lw])
    monkeypatch.setattr(api_base, "is_windows", lambda platform=None: False)

    launched: list[list[str]] = []
    monkeypatch.setattr(
        api_base,
        "launch_browser_on_host",
        lambda argv, label="": launched.append(list(argv)) or (True, ""),
    )

    # Sync sign-in passes kind="account" -> no private flag
    signin_res = api._open_signin(
        {"success": True, "url": "https://accounts.google.com/o/oauth2/auth"}, "Google"
    )
    assert signin_res["success"] is True
    assert launched[-1] == [
        "/usr/lib/librewolf/librewolf",
        "https://accounts.google.com/o/oauth2/auth",
    ]

    # Download row passes kind="download" -> no private flag
    dl_res, open_id = UpdateDownloads._open_browser_url(
        "https://gofile.io/d/abc", api.open_in_browser
    )
    assert dl_res == {"success": True}
    assert open_id is None
    assert launched[-1] == ["/usr/lib/librewolf/librewolf", "https://gofile.io/d/abc"]


# ---------------------------------------------------------------------------
# 3.1 & 3.2 Settings validation, device-local backup/sync and list_browsers()
# ---------------------------------------------------------------------------


def test_link_browser_settings_validation_and_partial_writes():
    api = _make_api()

    initial = api.get_settings()
    assert initial["link_browser"] == ""
    assert initial["link_browser_name"] == ""
    assert initial["link_private_window"] is False

    # Valid save of browser choice only leaves private switch unchanged
    assert (
        api.save_settings(
            {"link_browser": "vivaldi-stable.desktop", "link_browser_name": "Vivaldi"}
        )["success"]
        is True
    )
    after_browser = api.get_settings()
    assert after_browser["link_browser"] == "vivaldi-stable.desktop"
    assert after_browser["link_browser_name"] == "Vivaldi"
    assert after_browser["link_private_window"] is False

    # Valid save of private switch only leaves browser choice unchanged
    assert api.save_settings({"link_private_window": True})["success"] is True
    after_private = api.get_settings()
    assert after_private["link_browser"] == "vivaldi-stable.desktop"
    assert after_private["link_browser_name"] == "Vivaldi"
    assert after_private["link_private_window"] is True

    # String "false" accepted for link_private_window
    assert api.save_settings({"link_private_window": "false"})["success"] is True
    assert api.get_settings()["link_private_window"] is False

    # Invalid values are rejected without altering saved settings
    assert api.save_settings({"link_browser": "x" * 257})["success"] is False
    assert api.save_settings({"link_browser_name": "Bad\nName"})["success"] is False
    assert api.save_settings({"link_browser": "bad\x00id"})["success"] is False
    assert api.save_settings({"link_browser": 123})["success"] is False
    assert api.save_settings({"link_private_window": "yes"})["success"] is False
    assert api.save_settings({"link_private_window": 1})["success"] is False
    assert api.get_settings()["link_browser"] == "vivaldi-stable.desktop"


def test_link_browser_settings_are_device_local_for_backup_and_sync():
    from core import database, library_backup

    api = _make_api()
    assert (
        api.save_settings(
            {
                "link_browser": "librewolf.desktop",
                "link_browser_name": "LibreWolf",
                "link_private_window": True,
            }
        )["success"]
        is True
    )

    # Backup export must contain none of the three keys
    backup = library_backup.build_library_backup()
    general = backup.get("settings", {}).get("general", {})
    paths = backup.get("settings", {}).get("paths", {})
    for key in ("link_browser", "link_browser_name", "link_private_window"):
        assert key not in general
        assert key not in paths

    # Merging a backup/sync payload that tries to smuggle them keeps local values
    injected = dict(backup)
    injected_settings = {
        **backup.get("settings", {}),
        "general": {
            **general,
            "link_browser": "chrome.desktop",
            "link_browser_name": "Chrome",
            "link_private_window": "false",
        },
    }
    injected["settings"] = injected_settings
    library_backup.apply_library_backup(injected)
    assert database.get_setting("link_browser") == "librewolf.desktop"
    assert database.get_setting("link_browser_name") == "LibreWolf"
    assert database.get_setting("link_private_window") == "true"


def test_list_browsers_bridge_payload(monkeypatch):
    api = _make_api()
    lw = browsers.BrowserInfo(
        id="librewolf.desktop",
        name="LibreWolf",
        command=("/usr/lib/librewolf/librewolf", "%u"),
        private_command=("/usr/lib/librewolf/librewolf", "--private-window", "%u"),
    )
    plain = browsers.BrowserInfo(
        id="plain.desktop",
        name="Plain",
        command=("/usr/bin/plain", "%u"),
        private_command=None,
    )
    monkeypatch.setattr(browsers, "list_browsers", lambda: [lw, plain])
    monkeypatch.setattr(browsers, "default_browser_id", lambda: "librewolf.desktop")

    payload = api.list_browsers()
    assert payload == {
        "success": True,
        "browsers": [
            {"id": "librewolf.desktop", "name": "LibreWolf", "supports_private": True},
            {"id": "plain.desktop", "name": "Plain", "supports_private": False},
        ],
        "default_id": "librewolf.desktop",
        "default_name": "LibreWolf",
    }
