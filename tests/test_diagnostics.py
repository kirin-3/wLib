# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sys
from types import SimpleNamespace

import pytest

from core import database, diagnostics


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    monkeypatch.setattr(diagnostics, "_stages", {})


@pytest.mark.parametrize(
    "flatpak,appimage,frozen,windows,root,expected",
    [
        (True, True, True, False, "/opt/wlib", "Flatpak"),
        (False, True, True, False, "/tmp", "AppImage"),
        (False, False, False, False, "/tmp", "Source"),
        (False, False, True, True, "/tmp", "Windows build"),
        (False, False, True, False, "/opt/wlib/_internal", "Native package"),
        (False, False, True, False, "/tmp", "tar.gz"),
    ],
)
def test_packaging(monkeypatch, flatpak, appimage, frozen, windows, root, expected):
    monkeypatch.setattr(diagnostics, "is_flatpak", lambda: flatpak)
    monkeypatch.setattr(diagnostics, "is_windows", lambda: windows)
    monkeypatch.setenv("APPIMAGE", "app" if appimage else "")
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", root, raising=False)
    assert diagnostics.packaging_label() == expected


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("windows-msi", "Windows MSI"),
        ("windows-portable", "Windows portable"),
        ("deb", "deb package"),
        ("rpm", "rpm package"),
        ("appimage", "AppImage"),
    ],
)
def test_packaging_uses_install_kind(monkeypatch, kind, expected):
    from core import app_update

    monkeypatch.setattr(diagnostics, "is_flatpak", lambda: False)
    monkeypatch.setattr(app_update, "detect_install_kind", lambda **_kwargs: kind)
    assert diagnostics.packaging_label() == expected


def test_basic_counts_sizes_and_stage_copies(monkeypatch):
    database.add_game("Private title sentinel", "/secret.exe")
    details = {"gpu": {"vendor": "test"}}
    diagnostics.record_renderer_stage("startup", details)
    details["gpu"]["vendor"] = "changed"
    snapshot = diagnostics.get_renderer_stages()
    assert snapshot["startup"]["gpu"]["vendor"] == "test"
    assert "runtime" not in snapshot
    monkeypatch.setattr(diagnostics.os.path, "getsize", lambda path: 123)
    monkeypatch.setattr(
        diagnostics.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ImportError()),
    )
    basic = diagnostics.collect_basic("1.2.3", "4.5.6")
    assert basic["game_count"] == 1
    assert basic["database_bytes"] == 246
    assert basic["app_version"] == "1.2.3"
    assert basic["qt"] is None
    assert "Private title sentinel" not in diagnostics.build_report(basic)
    json.dumps(basic)


@pytest.mark.parametrize("windows", [True, False])
def test_basic_os_and_qt_versions(monkeypatch, windows):
    monkeypatch.setattr(diagnostics, "is_windows", lambda: windows)
    monkeypatch.setattr(diagnostics, "is_linux", lambda: not windows)
    monkeypatch.setattr(
        diagnostics.platform, "win32_ver", lambda: ("11", "10.0", "", "")
    )
    monkeypatch.setattr(
        diagnostics.platform,
        "freedesktop_os_release",
        lambda: {"PRETTY_NAME": "Test Linux"},
    )
    monkeypatch.setattr(
        diagnostics.importlib,
        "import_module",
        lambda name: SimpleNamespace(
            qVersion=lambda: "6.9", qWebEngineVersion=lambda: "6.8"
        ),
    )
    basic = diagnostics.collect_basic("1", "2")
    assert basic["os"] == ("Windows 11 10.0" if windows else "Test Linux")
    assert basic["qt"] == "6.9"
    assert basic["webengine"] == "6.8"


def test_os_release_falls_back_and_missing_database_sizes(monkeypatch):
    monkeypatch.setattr(diagnostics, "is_linux", lambda: True)
    monkeypatch.setattr(
        diagnostics.platform,
        "freedesktop_os_release",
        lambda: (_ for _ in ()).throw(OSError()),
    )
    monkeypatch.setattr(diagnostics.platform, "platform", lambda: "fallback OS")
    monkeypatch.setattr(
        diagnostics.os.path,
        "getsize",
        lambda path: (_ for _ in ()).throw(FileNotFoundError()),
    )
    basic = diagnostics.collect_basic("1", "2")
    assert basic["os"] == "fallback OS"
    assert basic["database_bytes"] == 0
    assert basic["game_count"] == 0


@pytest.mark.parametrize("linux", [True, False])
def test_tools(monkeypatch, linux):
    monkeypatch.setattr(diagnostics, "is_linux", lambda: linux)
    monkeypatch.setattr(diagnostics, "host_which", lambda name: None)
    calls = []

    def runners():
        calls.append(True)
        return {"runners": []}

    tools = diagnostics.collect_tools(runners, lambda: {"reachable": False})
    assert tools["7zz"] is None
    assert ("wine" in tools) == linux
    assert bool(calls) == linux
    assert tools["extension"] == {"reachable": False}


@pytest.mark.parametrize(
    "windows,home,user,text,expected",
    [
        (
            False,
            "/home/kirin",
            "kirin",
            "/home/kirin/.local/share/wLib",
            "~/.local/share/wLib",
        ),
        (
            False,
            "/home/kirin",
            "kirin",
            "/run/media/kirin/tools/7zz",
            "/run/media/<user>/tools/7zz",
        ),
        (
            True,
            r"C:\Users\kirin",
            "kirin",
            r"c:\USERS\KIRIN\AppData\Local\wLib",
            r"~\AppData\Local\wLib",
        ),
        (True, r"C:\Users\kirin", "kirin", "C:/Users/Kirin/AppData", "~/AppData"),
        (
            False,
            "/home/ab",
            "ab",
            "/opt/ab/tool /home/abc/tool /home/ab/data",
            "/opt/ab/tool /home/abc/tool ~/data",
        ),
    ],
)
def test_redaction(monkeypatch, windows, home, user, text, expected):
    monkeypatch.setattr(diagnostics, "is_windows", lambda: windows)
    monkeypatch.setattr(diagnostics.os.path, "expanduser", lambda path: home)
    monkeypatch.setattr(diagnostics.getpass, "getuser", lambda: user)
    assert diagnostics.redact_paths(text) == expected


def test_report_marks_missing_tools_and_empty_stages():
    report = diagnostics.build_report(
        {"renderer_stages": {}, "game_count": 3},
        {"7zz": None, "bsdtar": "/usr/bin/bsdtar", "runners": []},
    )
    assert "renderer_stages: Not available" in report
    assert "  7zz: Not found" in report
    assert "  runners: Not found" in report
    assert "  bsdtar: /usr/bin/bsdtar" in report


def test_tools_include_umu_and_runtime(monkeypatch):
    monkeypatch.setattr(diagnostics, "is_linux", lambda: True)
    monkeypatch.setattr(diagnostics, "host_which", lambda _: None)
    monkeypatch.setattr(database, "get_setting", lambda _: "GE-Proton")
    monkeypatch.setattr(
        "core.umu.get_umu_status",
        lambda: {
            "path": "/host/umu-run",
            "source": "system",
            "version": "1.4.4",
            "python3": True,
        },
    )
    monkeypatch.setattr(
        "core.umu.runtime_status",
        lambda runner: {"runtime": "steamrt4", "ready": True, "path": "/runtime"},
    )
    result = diagnostics.collect_tools(lambda: {"runners": []}, lambda: {})
    assert result["umu"]["path"] == "/host/umu-run"
    assert result["umu"]["runtime"]["ready"] is True


def test_rendering_summary_comes_from_the_startup_stage():
    assert diagnostics.rendering_summary({}) == {}
    assert diagnostics.rendering_summary({"startup": {"qt_quick_backend": ""}}) == {}
    stages: dict[str, dict[str, object]] = {
        "startup": {
            "render_mode": "software",
            "render_mode_reason": "fallback",
            "render_mode_detail": "Failed to create GBM buffer",
            "render_fallback_at": "2026-12-14T10:00:00Z",
        }
    }
    assert diagnostics.rendering_summary(stages) == {
        "mode": "software",
        "reason": "fallback",
        "detail": "Failed to create GBM buffer",
        "fallback_at": "2026-12-14T10:00:00Z",
    }


def test_basic_and_report_show_the_rendering_decision(monkeypatch):
    monkeypatch.setattr(database, "get_game_count", lambda: 0)
    monkeypatch.setattr(diagnostics, "get_data_dir", lambda: "/data")
    monkeypatch.setattr(diagnostics.os.path, "expanduser", lambda _p: "/home/alice")
    monkeypatch.setattr(diagnostics.getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(diagnostics, "is_windows", lambda: False)
    message = "Failed to create GBM buffer in /home/alice/.cache/x"
    diagnostics.record_renderer_stage(
        "startup",
        {
            "render_mode": "software",
            "render_mode_reason": "fallback",
            "render_mode_detail": message,
            "render_fallback_at": "2026-12-14T10:00:00Z",
        },
    )
    basic = diagnostics.collect_basic("1.0", "2.0")
    assert basic["rendering"] == {
        "mode": "software",
        "reason": "fallback",
        "detail": message,
        "fallback_at": "2026-12-14T10:00:00Z",
    }
    report = diagnostics.build_report(basic)
    assert "rendering:\n  mode: software\n  reason: fallback\n" in report
    assert "fallback_at: 2026-12-14T10:00:00Z" in report
    # The failure message is redacted like every other report line.
    assert "detail: Failed to create GBM buffer in ~/.cache/x" in report
    assert "/home/alice" not in report


def test_diagnostics_source_status_registry_order_and_privacy(monkeypatch):
    from core import source_choices
    from core.sources.registry import PROVIDERS

    database.init_db()
    game_ids: list[int] = []
    for idx in range(12):
        gid = database.add_game(f"Secret Private Title {idx}", "")
        assert gid is not None
        database.update_game(
            gid, {"lc_url": f"https://lewdcorner.com/threads/{9000 + idx}/"}
        )
        game_ids.append(gid)

    database.write_source_health(
        [
            {
                "site": "lc",
                "operation": "versions",
                "state": "sign_in_required",
                "code": "lc_login_required",
                "retry_at": "",
                "game_ids": game_ids,
                "at": "2026-12-20T14:02:00Z",
            },
            {
                "site": "f95",
                "operation": "versions",
                "state": "",
                "code": "",
                "retry_at": "",
                "game_ids": [],
                "at": "2026-12-20T13:00:00Z",
            },
        ],
        bulk=True,
    )
    database.update_setting("sources_off", '["steam"]')
    source_choices.forget_policy()

    # Ensure collecting diagnostics sends zero provider network requests.
    def _no_network(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("Diagnostics must never send a network request")

    monkeypatch.setattr("urllib.request.urlopen", _no_network)
    monkeypatch.setattr("core.network_policy.open_game_request", _no_network)

    basic = diagnostics.collect_basic("1.4.0", "1.4.0")
    rows = basic["source_status"]
    assert isinstance(rows, list)
    assert [row["site"] for row in rows] == [p.id for p in PROVIDERS]

    by_site = {row["site"]: row for row in rows}
    assert by_site["itch"]["catalog_only"] is True
    assert by_site["animesharing"]["catalog_only"] is True
    # DLsite is read live (purchases, downloads), only not by update checks.
    assert by_site["dlsite"]["catalog_only"] is False
    assert by_site["dlsite"]["update_checked"] is False
    assert by_site["f95"]["update_checked"] is True
    assert by_site["vndb"]["checked"] is False
    assert by_site["steam"]["access"] == "off"
    assert by_site["f95"]["checked"] is True
    assert by_site["f95"]["state"] == ""
    assert by_site["f95"]["last_success_at"] == "2026-12-20T13:00:00Z"
    assert by_site["lc"]["state"] == "sign_in_required"
    assert by_site["lc"]["affected_games"] == 12
    assert "game_ids" not in by_site["lc"]

    report = diagnostics.build_report(basic)
    assert "source_status:" in report
    assert (
        "LewdCorner: on, state=sign_in_required, failed_at=2026-12-20T14:02:00Z, 12 games"
        in report
    )
    assert "itch.io: on, catalog only" in report
    assert "Anime-Sharing: on, catalog only" in report
    assert "VNDB: on, never checked" in report
    assert "DLsite: on, not read by update checks" in report
    assert "Secret Private Title" not in report
    assert "lewdcorner.com/threads" not in report


def test_the_report_is_english_and_names_the_language(test_languages):
    from core import i18n

    i18n.start("en", "")
    english = diagnostics.build_report(diagnostics.collect_basic("1.0", "2.0"))
    i18n.start("de", "")
    german = diagnostics.build_report(diagnostics.collect_basic("1.0", "2.0"))
    assert "language: en" in english
    assert german == english.replace("language: en", "language: de")
