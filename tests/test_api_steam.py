from unittest.mock import MagicMock
import pytest

from core.api import Api
from api_patching import patch_api_name


@pytest.fixture(autouse=True)
def isolated_library(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()


def test_unsupported_bridge_methods(monkeypatch):
    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: False)
    for call in (
        api.get_steam_status,
        api.add_wlib_to_steam,
        api.sync_steam_shortcuts,
        api.set_steam_games_mode,
        api.set_steam_account,
        api.set_game_steam_shortcut,
        api.get_game_steam_state,
    ):
        assert call()["code"] == "unsupported"


def test_game_update_schedules_sync(monkeypatch):
    from core.database import add_game

    api = Api()
    api.steam_sync = MagicMock()
    game = add_game("Example", "/game")
    assert api.update_game(game, {"title": "Renamed"})["success"]
    api.steam_sync.schedule.assert_called_once()


def test_linux_bridge_sets_mode_mark_and_retries(monkeypatch):
    from core import database, steam_sync

    api = Api()
    api.steam_sync = MagicMock()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(
        steam_sync,
        "environment",
        lambda: {"account_id": "123", "accounts": ["123"], "mode": "marked"},
    )
    game = database.add_game("Game", "/example")
    database.put_steam_shortcut("123", game, 42, "user_removed")
    assert api.set_steam_games_mode("marked")["success"]
    assert database.get_setting("steam_games_mode") == "marked"
    assert api.set_steam_account("123")["success"]
    assert not api.set_steam_account("missing")["success"]
    assert api.set_game_steam_shortcut(game, True)["success"]
    assert database.get_game(game)["steam_shortcut"] == 1
    assert database.list_steam_shortcuts("123") == []
    assert api.sync_steam_shortcuts()["success"]
    api.steam_sync.schedule.assert_called_with(0, retry_removed=True)


def test_status_counts_the_shortcuts_that_off_would_remove(monkeypatch):
    from core import database, steam_sync

    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(steam_sync, "environment", lambda: {"account_id": "123"})
    assert api.get_steam_status()["shortcuts"] == 0
    states = ("linked", "pending_update", "pending_removal", "pending_add")
    for index, state in enumerate((*states, "user_removed")):
        game = database.add_game(f"Game {index}", "/example")
        database.put_steam_shortcut("123", game, index + 1, state)
    other = database.add_game("Other account", "/example")
    database.put_steam_shortcut("999", other, 9, "linked")
    status = api.get_steam_status()
    assert (status["shortcuts"], status["shortcuts_unmarked"]) == (3, 3)


def test_marked_mode_removes_the_shortcuts_the_status_counts(monkeypatch, tmp_path):
    """`shortcuts_unmarked` is what a change to "Only marked games" removes."""
    from core import database, steam_shortcuts, steam_sync

    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(steam_sync, "environment", lambda: {"account_id": "123"})
    exe = tmp_path / "game.sh"
    exe.write_text("")
    for index, marked in enumerate((True, False, False)):
        game = database.add_game(f"Game {index}", str(exe))
        database.update_game(game, {"steam_shortcut": marked})
        database.put_steam_shortcut("123", game, index + 1, "linked")
    status = api.get_steam_status()
    assert (status["shortcuts"], status["shortcuts_unmarked"]) == (3, 2)

    links = {
        int(str(link["game_id"])): link for link in database.list_steam_shortcuts("123")
    }
    desired = steam_shortcuts.desired_games(
        database.get_all_games(), "marked", tmp_path / "wlib-steam"
    )
    records = {game_id: {} for game_id in links}
    actions = steam_shortcuts.plan(desired, links, records, False)
    assert list(actions.values()).count("remove") == 2


def test_status_has_the_account_names_beside_the_ids(monkeypatch, tmp_path):
    from core import steam_env, steam_sync

    root = tmp_path / "Steam"
    for account in ("1", "2"):
        (root / "userdata" / account / "config").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "config/loginusers.vdf").write_text(
        '"users" { "76561197960265729" { "PersonaName" "Player" "MostRecent" "1" } }'
    )
    monkeypatch.setattr(steam_env, "steam_root", lambda home=None: root)
    status = steam_sync.environment()
    assert status["accounts"] == ["1", "2"]
    assert status["account_names"] == {"1": "Player"}
    assert status["account_id"] == "1"


def test_game_steam_state_reports_why_a_game_is_ineligible(monkeypatch, tmp_path):
    from core import database, steam_sync

    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(
        steam_sync,
        "environment",
        lambda: {"account_id": "123", "accounts": ["123"], "mode": "marked"},
    )
    present = tmp_path / "game.sh"
    present.write_text("")
    page = tmp_path / "index.html"
    page.write_text("")
    cases = {
        str(present): (True, ""),
        str(tmp_path / "gone.exe"): (False, "missing_file"),
        str(page): (False, "browser_game"),
    }
    for path, (eligible, reason) in cases.items():
        game_id = database.add_game(path, path)
        if path == str(page):
            database.update_game(game_id, {"html_player": "browser"})
        state = api.get_game_steam_state(game_id)
        assert (state["eligible"], state["reason"]) == (eligible, reason)
    # The built-in player runs HTML as a process, so Steam can launch it.
    builtin = api.get_game_steam_state(database.add_game("Built-in", str(page)))
    assert (builtin["eligible"], builtin["reason"]) == (True, "")
