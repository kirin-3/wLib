# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from core.api import Api
from core.database import add_game, get_all_games, init_db, update_setting
from core.sources.evidence_storage import FieldOrigin
from api_patching import patch_api_name


def test_added_game_metadata_saves_first_post_links(monkeypatch):
    from threading import Thread

    from core.database import get_game_links

    api = Api()
    links = [
        {
            "source": "dlsite",
            "id": "RJ123",
            "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html",
        }
    ]
    monkeypatch.setattr(
        api.scraper,
        "get_thread_metadata",
        lambda _: {"success": True, "store_links": links},
    )
    # Execute this add's worker synchronously so the test observes persistence,
    # without polling a daemon thread or sleeping.
    monkeypatch.setattr(Thread, "start", lambda self: self.run())
    result = api.add_game("Store game", "", "https://f95zone.to/threads/123/")
    assert result["success"]
    assert get_game_links(result["id"]) == links
    assert api._metadata_pending == set()


@pytest.mark.parametrize("metadata", [{}, {"store_links": []}, {"store_links": None}])
def test_metadata_without_visible_links_preserves_stored_links(metadata):
    from core.database import get_game_links, replace_game_links

    url = "https://f95zone.to/threads/123/"
    game_id = add_game("Store game", "", url)
    replace_game_links(game_id, "f95_post", [{"url": "https://vndb.org/v123"}])
    before = get_game_links(game_id)
    assert Api()._update_thread_edit_metadata_for_url(url, metadata) == []
    assert get_game_links(game_id) == before


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    init_db()


@pytest.mark.parametrize("title", [None, "", "   ", [], {"name": "x"}])
def test_add_game_rejects_invalid_title(title):
    result = Api().add_game(title=title, exe_path="game.exe")
    assert result["success"] is False
    assert result["error_code"] == "invalid_title"


@pytest.mark.parametrize(
    "url",
    [
        "not a url",
        "threads/123",
        "https://f95zone.to/forums/games.2/",
        "https://example.com/threads/123/",
    ],
)
def test_add_game_rejects_text_that_is_not_an_f95_thread(url):
    result = Api().add_game("Typed URL", "", url)
    assert result["success"] is False
    assert result["error_code"] == "invalid_f95_url"
    assert get_all_games() == []


@pytest.mark.parametrize(
    "url",
    ["https://f95zone.to/threads/a-game.123/", "f95zone.to/threads/123", "  "],
)
def test_add_game_accepts_f95_thread_urls_and_blank(url, monkeypatch):
    from threading import Thread

    monkeypatch.setattr(Thread, "start", lambda self: None)
    result = Api().add_game("Wishlist game", "", url)
    assert result["success"] is True


@pytest.mark.parametrize("default", ["false", "true"])
def test_manual_add_uses_sandbox_default(default):
    update_setting("sandbox_new_games", default)
    assert Api().add_game("Manual game", "/game")["success"]
    assert get_all_games()[0]["sandbox_enabled"] == int(default == "true")


@pytest.mark.parametrize("default", ["false", "true"])
def test_manual_add_uses_block_network_default(default, monkeypatch):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    update_setting("block_network_new_games", default)
    assert Api().add_game("Manual game", "/game")["success"]
    assert get_all_games()[0]["block_network"] == int(default == "true")


def test_manual_add_with_typed_rating_has_no_review_count():
    result = Api().add_game("Typed rating", "/game", rating="4.5")
    assert result["success"] is True
    game = get_all_games()[0]
    assert game["rating"] == "4.5"
    assert game["rating_count"] is None


def test_add_game_stores_original_title():
    result = Api().add_game(
        "Summer Witches!",
        "",
        developer="Yumiyanomori",
        tags="Married Person, Married Woman",
        original_title="なつまじょ！ -二人の魔女と真夏の田舎生活-",
    )
    assert result["success"] is True
    game = get_all_games()[0]
    assert game["title"] == "Summer Witches!"
    assert game["original_title"] == "なつまじょ！ -二人の魔女と真夏の田舎生活-"


def test_sandbox_status_endpoints(monkeypatch):
    calls = []
    status = {
        "status": "ready",
        "tool": "bwrap",
        "path": "/usr/bin/bwrap",
        "version": "0.13",
        "reason": "",
    }

    def fake_status(**kwargs):
        calls.append(kwargs)
        return status

    monkeypatch.setattr("core.game_sandbox.get_sandbox_status", fake_status)
    api = Api()
    assert api.get_sandbox_status() == status
    assert api.recheck_sandbox_status() == status
    assert calls == [{}, {"recheck": True}]
    assert api.get_platform_capabilities()["sandbox"] in ("bwrap", "sandboxie")


@pytest.mark.parametrize("default", ["false", "true"])
def test_extension_add_uses_sandbox_default(default, monkeypatch):
    update_setting("sandbox_new_games", default)
    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    # The extension opens the add form, which sends its metadata through Api.add_game.
    result = api.add_game(
        "Extension game",
        "",
        "https://f95zone.to/threads/game.123/",
        version="1.0",
        tags="RPG",
        developer="Developer",
        engine="RPGM",
    )
    assert result["success"]
    assert get_all_games()[0]["sandbox_enabled"] == int(default == "true")


@pytest.mark.parametrize("default", ["false", "true"])
def test_extension_add_uses_block_network_default(default, monkeypatch):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    update_setting("block_network_new_games", default)
    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *_: None)
    result = api.add_game(
        "Extension game",
        "",
        "https://f95zone.to/threads/game.123/",
        version="1.0",
        tags="RPG",
        developer="Developer",
        engine="RPGM",
    )
    assert result["success"]
    assert get_all_games()[0]["block_network"] == int(default == "true")


def test_tag_color_set_change_clear():
    api = Api()
    assert api.set_tag_color(" Sandbox ", "green")["tag_colors"] == {"sandbox": "green"}
    assert api.set_tag_color("SANDBOX", "blue")["tag_colors"] == {"sandbox": "blue"}
    assert api.set_tag_color("other", "pink")["success"]
    assert not api.set_tag_color("Sandbox", "magenta")["success"]
    assert api.get_settings()["tag_colors"] == {"sandbox": "blue", "other": "pink"}
    assert api.set_tag_color("sandbox", None)["tag_colors"] == {"other": "pink"}
    assert api.set_tag_color("OTHER", "")["tag_colors"] == {}
    assert not api.set_tag_color(" ", "blue")["success"]


def test_tag_color_belongs_to_every_spelling():
    from core.database import get_tag_colors, update_setting

    api = Api()
    # Two spellings with their own colors, stored before colors shared a key.
    update_setting(
        "tag_colors",
        json.dumps({"big tits": "blue", "big-tits": "red", "rpg": "teal"}),
    )
    assert get_tag_colors() == {"big tits": "blue", "big-tits": "red", "rpg": "teal"}
    assert api.set_tag_color("Big-Tits", "pink")["tag_colors"] == {
        "big-tits": "pink",
        "rpg": "teal",
    }
    assert api.set_tag_color("big tits", "green")["tag_colors"] == {
        "rpg": "teal",
        "big tits": "green",
    }
    assert api.set_tag_color("big_tits", None)["tag_colors"] == {"rpg": "teal"}


def test_tag_colors_of_other_scripts_stay_apart():
    api = Api()
    assert api.set_tag_color("любимое 2", "blue")["success"]
    assert api.set_tag_color("другое 2", "red")["tag_colors"] == {
        "любимое 2": "blue",
        "другое 2": "red",
    }
    assert api.set_tag_color("другое-2", "")["tag_colors"] == {"любимое 2": "blue"}


def test_tag_color_set_again_does_not_change_the_setting():
    from core.database import get_setting

    api = Api()
    _ = api.set_tag_color("rpg", "teal")
    _ = api.set_tag_color("sandbox", "blue")
    before = get_setting("tag_colors")
    _ = api.set_tag_color("rpg", "teal")
    assert get_setting("tag_colors") == before


def test_diagnostics_payloads_and_log_folder_error(tmp_path, monkeypatch):
    import json
    from core import diagnostics

    api = Api()
    monkeypatch.setattr(diagnostics, "host_which", lambda name: None)
    monkeypatch.setattr(api, "get_available_runners", lambda: {"runners": []})
    monkeypatch.setattr(
        api,
        "get_extension_service_status",
        lambda: {"success": True, "reachable": False},
    )
    for method in (
        api.get_diagnostics,
        api.get_diagnostics_tools,
        api.get_diagnostics_report,
    ):
        result = method()
        assert result["success"], result
        json.dumps(result)
    monkeypatch.setattr("core.host_platform.get_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(
        api,
        "_open_path_with_system_handler",
        lambda path: {"success": False, "error": "No file manager"},
    )
    result = api.open_log_folder()
    assert not result["success"]
    assert str(tmp_path / "logs") in result["error"]
    assert (tmp_path / "logs").is_dir()


def test_add_game_strips_title_and_reports_duplicate_url():
    api = Api()
    api._fetch_added_game_metadata = lambda *args: None
    url = "https://f95zone.to/threads/game.1/"
    first = api.add_game(title="  Game  ", exe_path="a.exe", f95_url=url)
    assert first["success"] is True
    assert first["title"] == "Game"
    second = api.add_game(title="Other", exe_path="b.exe", f95_url=url)
    assert second["error_code"] == "duplicate_url"


def test_update_game_validation():
    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")
    assert api.update_game(999999, {"title": "Ghost"})["error_code"] == "game_not_found"
    assert api.update_game(game_id, 123)["error_code"] == "invalid_fields"
    for title in ("   ", []):
        assert (
            api.update_game(game_id, {"title": title})["error_code"] == "invalid_title"
        )
    assert api.update_game(game_id, {"title": " Renamed "})["success"] is True


def test_delete_game_clears_metadata_pending():
    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")
    api._metadata_pending.add(game_id)
    assert api.delete_game(game_id)["success"] is True
    assert game_id not in api._metadata_pending


def test_check_path_rejects_folders_for_file_kinds(tmp_path):
    api = Api()
    assert api.check_path(str(tmp_path), "runner")["reason"] == "Expected a file"
    assert (
        api.check_path(str(tmp_path / "missing") + "/", "parent")["reason"]
        == "Expected a file"
    )
    assert api.check_path(str(tmp_path / "save.json"), "parent")["ok"] is True


# ── Game saves folder ──


@pytest.fixture
def saves_api(tmp_path, monkeypatch):
    # expanduser("~") reads USERPROFILE on Windows and HOME elsewhere.
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    root = tmp_path / "save-backups"
    api = Api()
    monkeypatch.setattr(Api, "_save_backups_root", staticmethod(lambda: str(root)))
    return api, root


def _saves_game(tmp_path, **kwargs):
    game_id = add_game("Saves Game", str(tmp_path / "game" / "run.exe"), **kwargs)
    assert game_id is not None
    return game_id


def _write_save(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_saves_api_rejects_unknown_game_and_bad_backup_names(saves_api, tmp_path):
    api, root = saves_api
    for call in (
        lambda: api.get_game_saves(999),
        lambda: api.set_game_save_folder(999, str(tmp_path)),
        lambda: api.backup_game_saves(999),
        lambda: api.import_game_saves(999, str(tmp_path)),
        lambda: api.restore_game_saves_backup(999, "2026-10-23_12-00-00"),
        lambda: api.open_game_save_backup(999, "2026-10-23_12-00-00"),
        lambda: api.get_game_saves("nope"),
    ):
        assert call()["success"] is False

    game_id = _saves_game(tmp_path)
    (root / str(game_id + 1) / "2026-10-23_12-00-00").mkdir(parents=True)
    for bad in ("../2/2026-10-23_12-00-00", "..", "", "2026-10-23_12-00-00"):
        assert api.restore_game_saves_backup(game_id, bad)["success"] is False
        assert api.open_game_save_backup(game_id, bad)["success"] is False


def test_saves_api_override_backup_import_restore_flow(saves_api, tmp_path):
    api, root = saves_api
    game_id = _saves_game(tmp_path, version="0.9")
    saves = tmp_path / "my-saves"
    _write_save(saves / "1.save", "one")
    _write_save(saves / "2.save", "two-old")

    result = api.set_game_save_folder(game_id, str(saves))
    assert result["success"] is True and result["override_exists"] is True
    info = api.get_game_saves(game_id)
    assert info["override"] == str(saves)
    assert info["effective"] == str(saves)
    assert info["detected"] == []
    assert info["backups"] == []

    first = api.backup_game_saves(game_id)
    assert first["success"] is True
    assert [b["name"] for b in first["backups"]] == [first["backup"]]

    source = tmp_path / "incoming"
    _write_save(source / "2.save", "two-new")
    _write_save(source / "3.save", "three")
    merged = api.import_game_saves(game_id, str(source))
    assert merged["success"] is True and merged["backup"]
    assert (saves / "1.save").read_text() == "one"
    assert (saves / "2.save").read_text() == "two-new"
    assert (saves / "3.save").read_text() == "three"
    assert len(api.get_game_saves(game_id)["backups"]) == 2

    restored = api.restore_game_saves_backup(game_id, first["backup"])
    assert restored["success"] is True
    # Newest first, each with its reason and the game version at that time.
    assert [
        (b["kind"], b.get("version")) for b in api.get_game_saves(game_id)["backups"]
    ] == [("restore", "0.9"), ("import", "0.9"), ("manual", "0.9")]
    assert (saves / "2.save").read_text() == "two-old"
    assert (saves / "3.save").read_text() == "three"  # merge keeps other files

    assert api.set_game_save_folder(game_id, "")["override"] == ""
    assert api.get_game_saves(game_id)["override"] == ""


def test_saves_api_rejects_invalid_overrides(saves_api, tmp_path):
    api, root = saves_api
    game_id = _saves_game(tmp_path)
    good = tmp_path / "good"
    assert api.set_game_save_folder(game_id, str(good))["success"] is True
    for bad in ("relative/dir", str(root / "1"), 5):
        assert api.set_game_save_folder(game_id, bad)["success"] is False
    assert api.get_game_saves(game_id)["override"] == str(good)
    assert api.get_game_saves(game_id)["override_exists"] is False


def test_update_game_validates_save_override_like_the_saves_api(saves_api, tmp_path):
    api, root = saves_api
    game_id = _saves_game(tmp_path)
    for bad in ("relative/dir", str(root / "1"), 5):
        result = api.update_game(game_id, {"save_path_override": bad})
        assert result["success"] is False
    assert api.get_game_saves(game_id)["override"] == ""

    assert api.update_game(game_id, {"save_path_override": "~/saves"})["success"]
    assert api.get_game_saves(game_id)["override"] == str(tmp_path / "home" / "saves")
    assert api.update_game(game_id, {"save_path_override": ""})["success"]
    assert api.get_game_saves(game_id)["override"] == ""


def test_saves_api_backup_needs_a_folder(saves_api, tmp_path):

    api, _root = saves_api
    game_id = _saves_game(tmp_path)
    for refused in (
        api.backup_game_saves(game_id),
        api.import_game_saves(game_id, str(tmp_path)),
    ):
        assert refused["success"] is False
        assert refused["error_code"] == "no_saves_folder"
    api.set_game_save_folder(game_id, str(tmp_path / "missing"))
    result = api.backup_game_saves(game_id)
    assert result["success"] is False and "nothing to back up" in str(result["error"])


def test_saves_api_detects_single_folder_and_ignores_exe_folder(saves_api, tmp_path):

    api, _root = saves_api
    game_id = _saves_game(tmp_path)
    _write_save(tmp_path / "game" / "slot.save")
    info = api.get_game_saves(game_id)
    assert info["effective"] == ""
    assert [d["eligible"] for d in info["detected"]] == [False]

    _write_save(tmp_path / "game" / "game" / "saves" / "1.save")
    info = api.get_game_saves(game_id)
    assert info["effective"] == str(tmp_path / "game" / "game" / "saves")


def test_saves_api_busy_guard(saves_api, tmp_path):

    api, _root = saves_api
    game_id = _saves_game(tmp_path)
    saves = tmp_path / "saves"
    _write_save(saves / "a.save")
    api.set_game_save_folder(game_id, str(saves))
    source = tmp_path / "src"
    _write_save(source / "b.save")

    api._saves_busy.add(game_id)
    # Backing up many games counts it as skipped.
    assert api.backup_game_saves(game_id)["error_code"] == "busy"
    for result in (
        api.backup_game_saves(game_id),
        api.import_game_saves(game_id, str(source)),
    ):
        assert result["success"] is False
        assert "already running" in str(result["error"])
    assert not (saves / "b.save").exists()
    api._saves_busy.discard(game_id)

    assert api.backup_game_saves(game_id)["success"] is True
    assert game_id not in api._saves_busy


def test_saves_api_busy_guard_released_after_exception(saves_api, tmp_path):

    api, _root = saves_api
    with pytest.raises(RuntimeError):
        with api._save_operation(7):
            assert 7 in api._saves_busy
            raise RuntimeError("boom")
    assert 7 not in api._saves_busy


def test_launch_uses_stored_sandbox_flag_for_extra_target(monkeypatch):
    game_id = add_game(
        "Sandbox game", "/game.exe", sandbox_enabled=True, block_network=True
    )
    api = Api()
    captured = {}

    def launch(*args, **kwargs):
        captured.update(kwargs)
        return {"success": True, "tracks_playtime": False}

    monkeypatch.setattr(api.launcher, "launch", launch)
    assert api.launch_game(game_id, exe_path="/extra.exe")["success"]
    assert captured["sandbox_enabled"] is True
    assert captured["block_network"] is True
    assert captured["game_title"] == "Sandbox game"


def test_additional_target_uses_stored_display_server(monkeypatch):
    from core.database import add_game_launch_target, update_game, update_setting
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr("core.steam_env.gaming_mode", lambda: False)
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    game_id = add_game("Game", "/game.exe")
    add_game_launch_target(game_id, "Extra", "/extra.exe")
    update_game(game_id, {"display_server": "x11"})
    api = Api()
    captured = []

    def launch(path, *args, **kwargs):
        captured.append((path, kwargs["display_mode"]))
        return {"success": True, "tracks_playtime": False}

    monkeypatch.setattr(api.launcher, "launch", launch)
    assert api.launch_game(game_id, exe_path="/extra.exe")["success"]
    assert api.launch_game(game_id, exe_path="/extra.exe", display_server="wayland")[
        "success"
    ]
    assert captured == [("/extra.exe", "x11"), ("/extra.exe", "wayland")]


def test_failed_settings_save_keeps_the_raw_cause_in_the_log(monkeypatch, capsys):
    import sqlite3

    from core import database

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    api = Api()
    monkeypatch.setattr(database, "update_settings", locked)
    result = api.save_settings({"urm_rpa_path": ""})
    assert result == {"success": False, "error": "database is locked"}
    assert "OperationalError: database is locked" in capsys.readouterr().out


def test_sandbox_bulk_api_and_custom_path_validation():
    api = Api()
    one = add_game("One", "/one")
    assert api.set_sandbox_for_all_games(True) == {
        "success": True,
        "changed": 1,
        "undo_ids": [one],
    }
    assert api.set_sandbox_for_all_games(True)["changed"] == 0
    assert not api.set_sandbox_for_all_games("yes")["success"]
    assert api.set_sandbox_for_games([one], False) == {"success": True, "changed": 1}
    for bad in (("1", False), ([one], "no"), (["x"], False), (None, True)):
        assert not api.set_sandbox_for_games(*bad)["success"]
    assert api.save_settings({"sandboxie_custom_path": r"C:\Sandboxie\Start.exe"})[
        "success"
    ]
    assert not api.save_settings(
        {"sandboxie_custom_path": r"C:\Sandboxie\SandMan.exe"}
    )["success"]
    assert api.get_settings()["sandboxie_custom_path"] == r"C:\Sandboxie\Start.exe"
    assert api.save_settings({"sandbox_new_games": True})["success"]
    assert api.get_settings()["sandbox_new_games"] is True
    assert api.get_settings()["block_network_new_games"] is False
    assert api.save_settings({"block_network_new_games": True})["success"]
    saved = api.get_settings()
    assert saved["block_network_new_games"] is True
    assert saved["sandbox_new_games"] is True
    assert api.save_settings({"block_network_new_games": False})["success"]
    saved = api.get_settings()
    assert saved["block_network_new_games"] is False
    assert saved["sandbox_new_games"] is True


def test_locale_emulator_path_setting_validation():
    api = Api()
    assert api.get_settings()["locale_emulator_path"] == ""
    assert api.save_settings({"locale_emulator_path": r" D:\LE\LEProc.exe "})["success"]
    assert api.get_settings()["locale_emulator_path"] == r"D:\LE\LEProc.exe"
    wrong = api.save_settings({"locale_emulator_path": r"D:\LE\LEGUI.exe"})
    assert wrong == {
        "success": False,
        "error": "Choose the Locale Emulator LEProc.exe executable.",
    }
    assert not api.save_settings({"locale_emulator_path": 5})["success"]
    assert api.get_settings()["locale_emulator_path"] == r"D:\LE\LEProc.exe"
    assert api.save_settings({"locale_emulator_path": ""})["success"]
    assert api.get_settings()["locale_emulator_path"] == ""


def test_sandbox_install_failure_is_reported_and_rechecked(monkeypatch):
    from core import game_sandbox

    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    patch_api_name(monkeypatch, "is_windows", lambda: False)
    calls = []

    def status(**kwargs):
        calls.append(kwargs)
        return {"status": "missing", "reason": "Bubblewrap is not installed."}

    def failed(*args):
        raise RuntimeError("Authentication cancelled")

    monkeypatch.setattr(game_sandbox, "get_sandbox_status", status)
    monkeypatch.setattr(game_sandbox, "install_sandbox_tool", failed)

    class InlineThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr("threading.Thread", InlineThread)
    assert api.install_sandbox_tool("bwrap")["success"]
    progress = api.get_sandbox_install_status()
    assert not progress["running"] and "cancelled" in progress["error"]
    assert calls == [{"recheck": True}]
    assert api.install_sandbox_tool("sandboxie")["code"] == "unsupported_platform"


def test_add_links_duplicate_attach_and_conflicting_thread(monkeypatch):
    from core.database import get_game_links, get_game

    api = Api()
    calls = []
    monkeypatch.setattr(
        api, "_fetch_added_game_metadata", lambda *args: calls.append(args)
    )
    links = [{"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}]
    first = api.add_game("Work", "", links=links)
    assert first["success"]
    assert get_game_links(first["id"])[0]["id"] == "RJ123"
    assert api.add_game("Duplicate", "", links=links)["error_code"] == "duplicate_url"
    attached = api.add_game(
        "Thread", "", "https://f95zone.to/threads/123/", links=links
    )
    assert attached["success"] and attached["attached"]
    assert attached["id"] == first["id"]
    assert get_game(first["id"])["f95_url"] == "https://f95zone.to/threads/123/"
    assert len(get_all_games()) == 1
    assert api.add_game("Duplicate", "", links=links)["error_code"] == "duplicate_url"

    other = api.add_game(
        "Other thread", "", "https://f95zone.to/threads/456/", links=links
    )
    assert other["success"] and not other["attached"]
    assert other["id"] != first["id"]
    assert len(get_all_games()) == 2


@pytest.mark.parametrize(("first_thread", "second_thread"), [(100, 200), (200, 100)])
def test_add_f95_games_in_either_order_with_a_shared_itch_link(
    first_thread, second_thread
):
    from core.database import get_game, get_game_links

    api = Api()
    link = {"source": "itch", "id": "dev/game-a", "url": "https://dev.itch.io/game-a"}
    f95 = "https://f95zone.to/threads/"
    first = api.add_game(
        "First", "", f"{f95}{first_thread}/", links=[link], fetch_metadata=False
    )
    assert first["success"]
    before = get_game(first["id"])
    second = api.add_game(
        "Second", "", f"{f95}{second_thread}/", links=[link], fetch_metadata=False
    )

    assert second["success"] and not second["attached"]
    assert second["id"] != first["id"]
    assert get_game(second["id"])["f95_url"] == f"{f95}{second_thread}/"
    assert get_game(first["id"]) == before
    assert get_game_links(first["id"]) == get_game_links(second["id"]) == [link]
    assert len(get_all_games()) == 2


def test_add_attaches_to_threadless_game_when_another_thread_shares_its_link():
    from core.database import get_game, replace_game_links

    api = Api()
    links = [{"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}]
    threadless = add_game("DLsite work", "")
    other = add_game("Other thread", "", "https://f95zone.to/threads/100/")
    for game_id in (threadless, other):
        replace_game_links(game_id, "page", links)
    before = get_game(other)
    thread = "https://f95zone.to/threads/200/"

    result = api.add_game("New thread", "", thread, links=links, fetch_metadata=False)

    assert result["success"] and result["attached"] and result["id"] == threadless
    assert get_game(threadless)["f95_url"] == thread
    assert get_game(other) == before
    assert len(get_all_games()) == 2


def test_attaching_with_an_executable_installs_the_wishlisted_match(monkeypatch):
    from core.database import get_game

    api = Api()
    monkeypatch.setattr(api, "_fetch_added_game_metadata", lambda *args: None)
    links = [{"url": "https://vndb.org/v123"}]
    wishlisted = api.add_game("Work", "", links=links)
    attached = api.add_game(
        "Thread",
        "/games/work/game.exe",
        "https://f95zone.to/threads/123/",
        version="1.0",
        links=links,
    )
    assert attached["attached"] and attached["id"] == wishlisted["id"]
    game = get_game(wishlisted["id"])
    assert game["exe_path"] == "/games/work/game.exe"
    assert game["version"] == "1.0"
    assert len(get_all_games()) == 1


def test_ambiguous_add_does_not_attach_or_change_links(monkeypatch):
    from core.database import replace_game_links

    api = Api()
    links = [{"url": "https://vndb.org/v123"}]
    for name in ("One", "Two"):
        replace_game_links(add_game(name, ""), "page", links)
    before = get_all_games()
    assert (
        api.add_game("Thread", "", "https://f95zone.to/threads/123/", links=links)[
            "error_code"
        ]
        == "duplicate_url"
    )
    assert get_all_games() == before


def test_cover_cache_api_validity_and_delete(tmp_path, monkeypatch):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    api = Api()
    url = "https://attachments.f95zone.to/image.png"
    game_id = add_game("Cache", "", "", cover_image=url)
    name = game_covers.store_cached_cover(b"\x89PNG\r\n\x1a\nimage")
    assert database.set_game_cover_cache(game_id, url, name)
    assert "cover_cache_url" not in api.get_games()[0]
    api.library_sync.server_available = True
    assert api.get_games()[0]["cover_cache_url"].endswith("/covers/cache/" + name)
    database.update_game(game_id, {"cover_image_path": url + "new"})
    assert "cover_cache_url" not in api.get_games()[0]
    database.update_game(game_id, {"cover_image_path": url})
    game_covers.delete_cached_cover(name)
    assert "cover_cache_url" not in api.get_games()[0]
    name = game_covers.store_cached_cover(b"\x89PNG\r\n\x1a\nimage")
    assert database.set_game_cover_cache(game_id, url, name)
    assert api.delete_game(game_id)["success"]
    assert not game_covers.cached_cover_path(name).exists()


def test_performance_settings_round_trip():
    api = Api()
    assert api.save_settings({"gamemode_enabled": True, "mangohud_enabled": True})[
        "success"
    ]
    settings = api.get_settings()
    assert settings["gamemode_enabled"] is True
    assert settings["mangohud_enabled"] is True


def test_web_player_devtools_setting_round_trip():
    api = Api()
    assert api.get_settings()["web_player_devtools"] is True
    assert api.save_settings({"web_player_devtools": False})["success"]
    from core.database import get_setting

    assert get_setting("web_player_devtools") == "false"
    assert api.get_settings()["web_player_devtools"] is False
    assert api.save_settings({"web_player_devtools": True})["success"]
    assert api.get_settings()["web_player_devtools"] is True


def test_performance_tool_detection_cache(monkeypatch):
    api = Api()
    calls = []
    patch_api_name(monkeypatch, "is_windows", lambda: False)
    patch_api_name(
        monkeypatch,
        "host_which",
        lambda name: (
            calls.append(name) or ("/bin/mangohud" if name == "mangohud" else None)
        ),
    )
    expected = {"gamemode": False, "mangohud": True, "gamescope": False}
    assert api.get_performance_tools() == expected
    assert api.get_performance_tools() == expected
    assert len(calls) == 3
    api.get_performance_tools(True)
    assert len(calls) == 6


def test_gamescope_settings_defaults_and_round_trip():
    api = Api()
    settings = api.get_settings()
    assert settings["gamescope_enabled"] is False
    assert settings["gamescope_window_mode"] == "fullscreen"
    assert settings["gamescope_scaler"] == "auto"
    assert settings["gamescope_filter"] == "linear"
    assert settings["gamescope_output_resolution"] == ""
    assert settings["gamescope_fps_limit"] == ""
    result = api.save_settings(
        {
            "gamescope_enabled": True,
            "gamescope_window_mode": "borderless",
            "gamescope_output_resolution": "2560 x 1440",
            "gamescope_game_resolution": "",
            "gamescope_scaler": "Integer",
            "gamescope_filter": "nearest",
            "gamescope_fps_limit": 60,
            "gamescope_args": "--hdr-enabled",
        }
    )
    assert result["success"]
    settings = api.get_settings()
    assert settings["gamescope_enabled"] is True
    assert settings["gamescope_window_mode"] == "borderless"
    assert settings["gamescope_output_resolution"] == "2560x1440"
    assert settings["gamescope_scaler"] == "integer"
    assert settings["gamescope_fps_limit"] == "60"
    assert settings["gamescope_args"] == "--hdr-enabled"


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("gamescope_output_resolution", "0x600", "1 to 16384"),
        ("gamescope_fps_limit", "0", "1 to 1000"),
        ("gamescope_args", '--hdr-enabled "unclosed', "quoting is not closed"),
        ("gamescope_args", "-f -- foo", "`--` is not allowed"),
        ("gamescope_scaler", "bogus", "scaler"),
    ],
)
def test_gamescope_settings_reject_bad_values(key, value, message):
    from core.database import get_setting

    api = Api()
    before = get_setting(key)
    result = api.save_settings({key: value, "gamemode_enabled": True})
    assert result["success"] is False
    assert result["field"] == key
    assert message in result["error"]
    assert get_setting(key) == before
    assert get_setting("gamemode_enabled") != "true"


def test_gamescope_status_install_hint(monkeypatch):
    api = Api()
    patch_api_name(monkeypatch, "is_windows", lambda: False)
    patch_api_name(
        monkeypatch,
        "host_which",
        lambda name: "/usr/bin/pacman" if name == "pacman" else None,
    )
    import core.host_platform as host_platform

    monkeypatch.setattr(host_platform, "host_system_layout", lambda: (False, {}))
    assert api.get_gamescope_status(True) == {
        "installed": False,
        "command": "sudo pacman -S gamescope",
        "package_manager": "pacman",
        "nixos": False,
    }
    monkeypatch.setattr(host_platform, "host_system_layout", lambda: (True, {}))
    assert (
        api.get_gamescope_status(True)["command"] == "programs.gamescope.enable = true;"
    )
    patch_api_name(
        monkeypatch,
        "host_which",
        lambda name: "/usr/bin/gamescope" if name == "gamescope" else None,
    )
    assert api.get_gamescope_status(True) == {
        "installed": True,
        "command": "",
        "package_manager": "",
        "nixos": False,
    }


def test_performance_tool_hints_cover_only_missing_tools(monkeypatch):
    import core.host_platform as host_platform

    installed = {"dnf"}
    calls: list[str] = []
    patch_api_name(monkeypatch, "is_windows", lambda: False)
    patch_api_name(
        monkeypatch,
        "host_which",
        lambda name: calls.append(name) or (name if name in installed else None),
    )
    monkeypatch.setattr(host_platform, "host_system_layout", lambda: (False, {}))
    api = Api()
    hints = api.get_performance_tool_hints()
    assert hints == {
        tool: {
            "command": f"sudo dnf install {tool}",
            "package_manager": "dnf",
            "nixos": False,
        }
        for tool in ("gamemode", "mangohud")
    }
    # Each package manager is looked up once for both tools.
    assert calls.count("dnf") == 1
    installed.add("gamemoderun")
    api.get_performance_tools(True)
    assert list(api.get_performance_tool_hints()) == ["mangohud"]
    installed.add("mangohud")
    api.get_performance_tools(True)
    assert api.get_performance_tool_hints() == {}
    patch_api_name(monkeypatch, "is_windows", lambda: True)
    assert Api().get_performance_tool_hints() == {}


def test_performance_overrides_passed_to_launcher(monkeypatch):
    api = Api()
    game_id = add_game("Tools", "/game")
    from core.database import update_game, update_setting

    update_game(game_id, {"gamemode": "off", "mangohud": "on"})
    update_setting("gamemode_enabled", "true")
    update_setting("mangohud_enabled", "false")
    captured = {}

    def launch(*args, **kwargs):
        captured.update(kwargs)
        return {"success": True, "tracks_playtime": False}

    monkeypatch.setattr(api.launcher, "launch", launch)
    assert api.launch_game(game_id, "/game")["success"]
    assert captured["gamemode"] is False
    assert captured["mangohud"] is True


def _mark_running(api, game_id, prefix=""):
    from core.launcher import RunningGame

    api.launcher._running[game_id] = RunningGame(
        None, None, prefix=prefix, title="Busy game"
    )


def test_save_restore_refused_while_game_runs(saves_api, tmp_path):

    api, _root = saves_api
    game_id = _saves_game(tmp_path)
    saves = tmp_path / "my-saves"
    _write_save(saves / "1.save", "one")
    assert api.set_game_save_folder(game_id, str(saves))["success"] is True
    backup = api.backup_game_saves(game_id)
    _write_save(saves / "1.save", "newer")
    _mark_running(api, game_id)
    # Backups only read the folder, so they stay allowed while playing.
    assert api.backup_game_saves(game_id)["success"] is True
    restored = api.restore_game_saves_backup(game_id, backup["backup"])
    assert restored["success"] is False
    assert "Close the game" in restored["error"]
    assert (saves / "1.save").read_text() == "newer"


def test_launch_and_install_refused_while_game_files_are_busy(tmp_path):
    api = Api()
    game_id = add_game("Busy", str(tmp_path / "run.exe"))
    assert game_id is not None
    api._tool_status[game_id] = {"running": True, "action": "extract"}
    launched = api.launch_game(game_id, str(tmp_path / "run.exe"))
    assert launched["success"] is False and launched["code"] == "game_busy"
    import zipfile

    with zipfile.ZipFile(tmp_path / "x.zip", "w") as zf:
        zf.writestr("run.exe", b"MZ")
    (tmp_path / "lib").mkdir()
    update_setting("library_folder", str(tmp_path / "lib"))
    installed = api.install_archive(
        {"archive_path": str(tmp_path / "x.zip"), "game_id": game_id, "title": "Busy"}
    )
    assert installed["success"] is False and installed["error_code"] == "game_busy"
    assert api._archive_install_status["running"] is False
    _ = api._tool_status.pop(game_id)
    with api._saves_busy_lock:
        api._saves_writing.add(game_id)
    assert api.launch_game(game_id, str(tmp_path / "run.exe"))["code"] == "game_busy"


def test_install_archive_into_wishlisted_game_with_same_thread_url(tmp_path):
    import zipfile

    url = "https://f95zone.to/threads/game.123/"
    game_id = add_game("Game", "", f95_url=url)
    assert game_id is not None
    with zipfile.ZipFile(tmp_path / "Game-1.0.zip", "w") as zf:
        zf.writestr("Game.exe", b"MZ")
    (tmp_path / "lib").mkdir()
    update_setting("library_folder", str(tmp_path / "lib"))
    update_setting("library_folders", f'["{tmp_path / "lib"}"]')
    api = Api()
    installed = api.install_archive(
        {
            "archive_path": str(tmp_path / "Game-1.0.zip"),
            "game_id": game_id,
            "title": "Game",
            "f95_url": url,
        }
    )
    assert installed["success"] is True, installed
    games = get_all_games()
    assert len(games) == 1
    assert str(games[0]["exe_path"]).endswith("Game.exe")
    # A partial refresh of the installed game equals its full record.
    assert installed["changed_game_ids"] == [game_id]
    full = {game["id"]: game for game in api.get_games()}
    assert api.get_games_by_ids([game_id])["games"] == [full[game_id]]


def test_mod_tool_refused_while_archive_update_runs(tmp_path):
    from core.game_tools import GameToolError

    api = Api()
    api._archive_install_status["running"] = True
    api._archive_install_game_id = 7
    with pytest.raises(GameToolError, match="being updated"):
        with api._tool_run(7, "extract"):
            pass
    api._set_archive_install_status(running=False)
    assert api._archive_install_game_id is None
    with api._tool_run(7, "extract"):
        pass


def test_delete_game_keeps_its_save_backups_aside(tmp_path, monkeypatch):
    root = tmp_path / "save-backups"
    monkeypatch.setattr(Api, "_save_backups_root", staticmethod(lambda: str(root)))
    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")
    other_id = add_game(title="Other", exe_path="other.exe")
    (root / str(game_id) / "20260101-000000").mkdir(parents=True)
    (root / str(other_id)).mkdir()
    assert api.delete_game(game_id)["success"] is True
    assert not (root / str(game_id)).exists()
    kept = list((root / "removed").iterdir())
    assert len(kept) == 1 and kept[0].name.startswith(f"{game_id}_")
    assert (kept[0] / "20260101-000000").is_dir()
    assert (root / str(other_id)).is_dir()


def test_delete_game_refuses_running_or_busy_game(monkeypatch):
    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    assert api.delete_game(game_id)["error_code"] == "game_running"
    monkeypatch.setattr(api, "get_running_games", lambda: [])
    with api._tool_run(game_id, "extract"):
        assert api.delete_game(game_id)["error_code"] == "game_busy"
    assert api.delete_game(game_id)["success"] is True


def test_cover_change_reports_locked_database(tmp_path, monkeypatch):
    import sqlite3

    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("core.game_covers.copy_cover_file", lambda _path: "x.png")
    monkeypatch.setattr("core.database.set_game_local_cover", locked)
    monkeypatch.setattr("core.database.clear_game_local_cover", locked)
    image = tmp_path / "cover.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
    assert api.set_game_cover_file(game_id, str(image)) == {
        "success": False,
        "error": "database is locked",
    }
    assert api.clear_game_cover(game_id) == {
        "success": False,
        "error": "database is locked",
    }


def test_delete_game_moves_its_sandbox_aside(tmp_path, monkeypatch):
    import os

    from core import game_sandbox

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    api = Api()
    game_id = add_game(title="Game", exe_path="game.exe")
    home = game_sandbox.prepare_sandbox_home(game_id)
    (tmp_path / "data" / "sandbox" / str(game_id) / "home" / "save.dat").write_text("x")
    assert api.delete_game(game_id)["success"] is True
    # A later game with the same ID must not inherit this home or prefix.
    assert not os.path.exists(home)
    removed = tmp_path / "data" / "sandbox" / "removed"
    (kept,) = removed.iterdir()
    assert kept.name.startswith(f"{game_id}_")
    assert (kept / "home" / "save.dat").read_text() == "x"
    # Kept for 30 days, then pruned.
    assert game_sandbox.prune_removed_sandboxes() == 0
    later = kept.stat().st_mtime + game_sandbox.REMOVED_SANDBOX_KEEP_SECONDS + 1
    assert game_sandbox.prune_removed_sandboxes(now=later) == 1
    assert not kept.exists()


def test_cancel_archive_install_only_before_the_move(monkeypatch):
    api = Api()
    assert api.cancel_archive_install()["error_code"] == "not_running"
    api._archive_install_status = {
        "running": True,
        "stage": "extracting",
        "done": 0,
        "total": 0,
        "cancellable": True,
    }
    assert api.cancel_archive_install()["success"] is True
    assert api._archive_install_cancel.is_set()
    assert api.get_archive_install_status()["stage"] == "cancelling"
    # A later stage report keeps showing the cancel in progress.
    api._set_archive_install_status(running=True, stage="fixing permissions")
    assert api.get_archive_install_status()["stage"] == "cancelling"
    api._archive_install_cancel.clear()
    api._set_archive_install_status(
        running=True, stage="moving into place", done=5, total=9
    )
    status = api.get_archive_install_status()
    assert status["cancellable"] is False and status["done"] == 5
    assert api.cancel_archive_install()["error_code"] == "not_cancellable"
    # Mods are turned off before the move; a cancel turns them on again.
    api._set_archive_install_status(running=True, stage="turning mods off")
    assert api.get_archive_install_status()["cancellable"] is True
    api._set_archive_install_status(running=True, stage="moving mods")
    assert api.get_archive_install_status()["cancellable"] is False


def test_web_player_exports_reject_unknown_game():
    api = Api()
    for game_id in (True, -1, 1024):
        assert api.get_web_player_exports(game_id)["error_code"] == "game_not_found"
        assert (
            api.open_web_player_exports_folder(game_id)["error_code"]
            == "game_not_found"
        )


def test_web_player_exports_count_and_open(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    api = Api()
    game_id = add_game("Web", "index.html")
    assert game_id is not None
    folder = tmp_path / "web-player" / str(game_id) / "exports"
    opened = []
    monkeypatch.setattr(
        api,
        "_open_path_with_system_handler",
        lambda path: opened.append(path) or {"success": True},
    )

    assert api.get_web_player_exports(game_id) == {"success": True, "count": 0}
    assert api.open_web_player_exports_folder(game_id)["success"] is False
    assert not folder.exists() and not opened

    folder.mkdir(parents=True)
    for name in ("game.save", "game (1).save", ".hidden", "unfinished.crdownload"):
        (folder / name).touch()
    (folder / "nested").mkdir()
    (folder / "nested" / "ignored.save").touch()
    assert api.get_web_player_exports(game_id) == {"success": True, "count": 2}
    assert api.open_web_player_exports_folder(game_id) == {"success": True}
    assert opened == [str(folder)]


def test_delete_game_moves_web_player_storage_aside_and_prunes_it(
    tmp_path, monkeypatch
):
    import os

    from core import game_sandbox

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    api = Api()
    game_id = add_game(title="Game", exe_path="index.html")
    storage = game_sandbox.web_player_folder(game_id)
    os.makedirs(storage)
    with open(os.path.join(storage, "save.dat"), "w") as handle:
        handle.write("x")
    exports = tmp_path / "data" / "web-player" / str(game_id) / "exports"
    exports.mkdir()
    (exports / "game.save").write_text("export")
    assert api.delete_game(game_id)["success"] is True
    assert not os.path.exists(storage)
    (kept,) = (tmp_path / "data" / "web-player" / "removed").iterdir()
    assert (
        kept.name.startswith(f"{game_id}_") and (kept / "save.dat").read_text() == "x"
    )
    assert (kept / "exports" / "game.save").read_text() == "export"
    assert game_sandbox.prune_removed_sandboxes() == 0
    later = kept.stat().st_mtime + game_sandbox.REMOVED_SANDBOX_KEEP_SECONDS + 1
    assert game_sandbox.prune_removed_sandboxes(now=later) == 1
    assert not kept.exists()


def test_builtin_player_saves_are_detected_and_refuse_changes_while_running(
    saves_api, tmp_path, monkeypatch
):
    from core import game_sandbox

    from core.database import update_game

    api, _root = saves_api
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    html = tmp_path / "web" / "index.html"
    _write_save(html)
    game_id = add_game("Web", str(html))
    assert game_id is not None
    storage = game_sandbox.web_player_folder(game_id)
    _write_save(__import__("pathlib").Path(storage) / "data" / "state.bin", "s")
    info = api.get_game_saves(game_id)
    assert info["effective"] == storage and info["detected"][0]["type"] == "Web Player"
    # The system browser keeps its saves elsewhere.
    update_game(game_id, {"html_player": "browser"})
    assert api.get_game_saves(game_id)["effective"] == ""
    update_game(game_id, {"html_player": ""})
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    source = tmp_path / "incoming"
    _write_save(source / "a.save", "a")
    refused = api.import_game_saves(game_id, str(source))
    assert refused["success"] is False and "Close the game" in str(refused["error"])


def test_delete_game_deletes_the_video_check_and_export_leaves_it_out(
    tmp_path, monkeypatch
):
    import json
    import os

    from core import web_video
    from core.library_backup import build_library_backup

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    api = Api()
    folder = tmp_path / "web"
    folder.mkdir()
    (folder / "clip.mp4").write_bytes(b"x")
    game_id = add_game(title="Game", exe_path=str(folder / "index.html"))
    assert game_id is not None
    _ = web_video.scan_game(game_id, str(folder))
    _ = web_video.set_play_anyway(game_id, str(folder))
    cache = web_video.scan_cache_path(game_id)
    exported = json.dumps(build_library_backup(), default=str)
    assert "clip.mp4" not in exported and "play_anyway" not in exported
    assert api.delete_game(game_id)["success"] is True
    assert not os.path.exists(cache)


def test_game_ratings_report_their_source_and_preserve_user_ratings():
    from core import database

    game_id = database.add_game("DLsite game", "")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [
            {
                "source": "dlsite",
                "id": "RJ01",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html",
            }
        ],
    )
    database.upsert_game_source_state(
        game_id,
        "dlsite",
        "RJ01",
        "own",
        field_values={"rating": "4.5/5", "rating_count": 120},
    )
    database.update_game(game_id, {"rating": "4.5/5", "rating_count": 120})
    api = Api()
    # Without a recorded origin, an equal value names no site.
    assert api.get_games()[0]["rating_site"] == ""
    database.record_field_origins(
        game_id,
        {
            "rating": FieldOrigin(
                "rating", "dlsite", "RJ01", "catalog", "", "automatic", "4.5/5"
            )
        },
    )
    assert api.get_games()[0]["rating_site"] == "dlsite"
    assert api.update_game(game_id, {"rating": "2.5/5"})["success"]
    assert api.get_games()[0]["rating_site"] == ""


def test_hand_entered_site_links_route_threads_and_validate_atomically():
    from core import database

    api = Api()
    dlsite = "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html"
    f95 = "https://f95zone.to/threads/100/"
    lc = "https://lewdcorner.com/threads/200/"
    made = api.add_game("DLsite only", "", links=[dlsite], fetch_metadata=False)
    game_id = made["id"]
    assert (
        api.add_game("Duplicate", "", links=[dlsite], fetch_metadata=False)[
            "error_code"
        ]
        == "duplicate_url"
    )
    assert database.get_game_links(game_id) == [
        {"source": "dlsite", "id": "RJ01000000", "url": dlsite}
    ]
    assert (
        api.update_game(
            game_id, {"title": "Rejected", "links": ["https://example.com/game"]}
        )["error_code"]
        == "unknown_site"
    )
    assert database.get_game(game_id)["title"] == "DLsite only"
    assert api.update_game(game_id, {"links": [f95, lc, dlsite]})["success"]
    stored = database.get_game(game_id)
    assert (stored["f95_url"], stored["lc_url"], stored["lc_mode"]) == (f95, lc, "on")
    assert len(database.get_game_links(game_id)) == 1
    for url in [
        "https://f95zone.to/threads/101/",
        "https://lewdcorner.com/threads/201/",
    ]:
        assert (
            api.update_game(game_id, {"links": [url]})["error_code"]
            == "thread_conflict"
        )
    assert database.get_game_links(game_id)[0]["id"] == "RJ01000000"
    assert api.update_game(game_id, {"links": []})["success"]
    assert database.get_game_links(game_id) == []


def test_rating_site_follows_the_applied_origin_not_provider_order():
    from core import database

    f95 = "https://f95zone.to/threads/100/"
    game_id = database.add_game("Two sources", "", f95)
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [
            {
                "source": "dlsite",
                "id": "RJ01",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html",
            }
        ],
    )
    # A stale F95 row comes first in provider order but did not give the value.
    database.upsert_game_source_state(
        game_id, "f95", "100", "own", field_values={"rating": "4.0/5"}
    )
    database.upsert_game_source_state(
        game_id, "dlsite", "RJ01", "own", field_values={"rating": "4.5/5"}
    )
    database.update_game(game_id, {"rating": "4.5/5"})
    database.record_field_origins(
        game_id,
        {
            "rating": FieldOrigin(
                "rating", "dlsite", "RJ01", "catalog", "", "automatic", "4.5/5"
            )
        },
    )
    assert Api().get_games()[0]["rating_site"] == "dlsite"


def test_lc_add_is_not_a_duplicate_of_another_f95_thread_with_its_link(monkeypatch):
    from core import game_lookup

    api = Api()
    itch = {"source": "itch", "id": "dev/game-a", "url": "https://dev.itch.io/game-a"}
    first = api.add_game(
        "First",
        "",
        "https://f95zone.to/threads/100/",
        links=[itch],
        fetch_metadata=False,
    )
    assert first["success"]
    # LC thread 300 is the catalog partner of F95 thread 200, not 100.
    monkeypatch.setattr(game_lookup, "f95_for_lc", lambda _lc_id: "200")
    monkeypatch.setattr(game_lookup, "lc_thread_entries", lambda _ids: {})

    second = api.add_game(
        "Second",
        "",
        lc_url="https://lewdcorner.com/threads/300/",
        links=[itch],
        fetch_metadata=False,
    )

    assert second["success"] and not second["attached"], second
    assert second["id"] != first["id"]
    assert len(get_all_games()) == 2


def test_lc_add_saves_hand_entered_links_and_derives_catalog_links(monkeypatch):
    from core import database, game_lookup

    lc = "https://lewdcorner.com/threads/300/"
    vndb = "https://vndb.org/v17"
    dlsite = "https://www.dlsite.com/maniax/work/=/product_id/RJ02000000.html"
    monkeypatch.setattr(game_lookup, "f95_for_lc", lambda _lc_id: None)
    monkeypatch.setattr(
        game_lookup,
        "lc_thread_entries",
        lambda ids: {
            "300": {
                "title": "LC game",
                "links": [{"source": "dlsite", "id": "RJ02000000", "url": dlsite}],
            }
        },
    )
    made = Api().add_game("LC game", "", lc_url=lc, links=[vndb], fetch_metadata=False)
    assert made["success"], made
    stored = {link["source"] for link in database.get_game_links(made["id"])}
    assert stored == {"vndb"}


def test_launch_target_version_marking_root_detection_and_unmarking(tmp_path):
    """Manual version marking detects the install root, keeps kind on edit, unmarks cleanly, and touches no files."""
    import json
    import os
    from core.database import update_setting

    lib_root = tmp_path / "Library"
    v09_dir = lib_root / "Dev" / "Story" / "0.9"
    v07_root = lib_root / "Dev" / "Story" / "0.7"
    v07_bin = v07_root / "bin"
    v09_dir.mkdir(parents=True)
    v07_bin.mkdir(parents=True)
    v09_exe = v09_dir / "Game.sh"
    v07_exe = v07_bin / "Game.sh"
    v09_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    v07_exe.write_text("#!/bin/sh\n", encoding="utf-8")

    update_setting("library_folder", str(lib_root))
    update_setting("library_folders", json.dumps([str(lib_root)]))
    update_setting("library_folder_pattern", "{creator}/{title}/{version}")

    api = Api()
    game_id = add_game("Story", str(v09_exe), developer="Dev", version="0.9")
    assert game_id is not None

    # Preview root detection before saving matches pattern root, not bin/ subfolder.
    preview = api.detect_launch_target_root(game_id, str(v07_exe), "0.7")
    assert preview["success"] is True
    assert os.path.normpath(str(preview["install_root"])) == os.path.normpath(
        str(v07_root)
    )
    assert preview["root_source"] == "pattern"

    # Creating a target with version promotes it to kind 'installed' and detects root.
    created = api.create_launch_target(game_id, "", str(v07_exe), version="0.7")
    assert created["success"] is True
    target = created["target"]
    assert target["label"] == "v0.7"
    assert target["version"] == "0.7"
    assert target["version_kind"] == "installed"
    assert os.path.normpath(target["install_root"]) == os.path.normpath(str(v07_root))

    # Unmarking with not_a_version clears version, kind, and install_root without moving files.
    unmarked = api.update_launch_target(target["id"], {"not_a_version": True})
    assert unmarked["success"] is True
    assert unmarked["target"]["version"] == ""
    assert unmarked["target"]["version_kind"] == ""
    assert unmarked["target"]["install_root"] == ""
    assert v07_exe.exists()

    # Marking an ordinary target again sets kind 'installed' and detects root.
    marked = api.update_launch_target(target["id"], {"version": "0.7"})
    assert marked["success"] is True
    assert marked["target"]["version"] == "0.7"
    assert marked["target"]["version_kind"] == "installed"
    assert os.path.normpath(marked["target"]["install_root"]) == os.path.normpath(
        str(v07_root)
    )

    # Editing the version of a 'kept' version target keeps kind 'kept' and explicit root.
    kept_res = api.create_launch_target(
        game_id,
        "v0.8",
        str(v07_exe),
        version="0.8",
        version_kind="kept",
        install_root=str(v07_root),
    )
    assert kept_res["success"] is True
    kept_id = kept_res["target"]["id"]
    edited = api.update_launch_target(kept_id, {"version": "0.8.1"})
    assert edited["success"] is True
    assert edited["target"]["version"] == "0.8.1"
    assert edited["target"]["version_kind"] == "kept"
    assert os.path.normpath(edited["target"]["install_root"]) == os.path.normpath(
        str(v07_root)
    )
    assert v07_exe.exists()
    assert v09_exe.exists()


def test_thread_duplicates_name_the_other_game(tmp_path):
    """The UI offers to add the file to that game as a part."""
    from core import database
    from core.api import Api

    f95 = "https://f95zone.to/threads/134764/"
    lc = "https://lewdcorner.com/threads/4321/"
    api = Api()
    first = database.add_game("Scion", str(tmp_path / "a.exe"), f95, lc_url=lc)
    second = database.add_game("Scion 2", str(tmp_path / "b.exe"))
    assert first is not None and second is not None
    exe = str(tmp_path / "c.exe")

    replies = [
        api.update_game(second, {"f95_url": f95}),
        api.update_game(second, {"lc_url": lc}),
        api.update_game(second, {"links": [{"url": f95}]}),
        api.add_game("New", exe, f95),
        api.add_game("New", exe, "", lc_url=lc),
    ]
    for reply in replies:
        assert reply["success"] is False, reply
        assert reply["error_code"] == "duplicate_url", reply
        assert (reply["existing_game_id"], reply["existing_title"]) == (first, "Scion")
        assert reply["same_thread"] is True
    assert (database.get_game(second) or {})["f95_url"] in ("", None)


def test_a_shared_store_link_is_not_the_same_thread(tmp_path):
    from core import database
    from core.api import Api

    api = Api()
    link = {"url": "https://store.steampowered.com/app/1234560/"}
    first = api.add_game("Scion", str(tmp_path / "a.exe"), "", links=[link])
    assert first["success"], first
    reply = api.add_game("Other", str(tmp_path / "b.exe"), "", links=[link])
    assert reply["error_code"] == "duplicate_url"
    assert reply["existing_game_id"] == first["id"]
    assert reply["same_thread"] is False
    assert len(database.get_all_games()) == 1
