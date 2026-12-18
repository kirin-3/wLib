# pyright: reportMissingImports=false, reportPrivateUsage=false
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import sqlite3

import pytest

from core import database
from core.api import Api
from core.catalog import CatalogClient
from core.database import ONBOARDING_INTRO_SETTING

pytestmark = pytest.mark.setup_hold


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()


@pytest.fixture
def catalog_calls(monkeypatch) -> list[bool]:
    calls: list[bool] = []

    def fake_start(self, *, force: bool = False, allow_network_once: bool = False):
        calls.append(force)
        return True

    monkeypatch.setattr(CatalogClient, "start_background", fake_start)
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "")
    return calls


def _add_game() -> None:
    database.add_game("Existing game", "/games/existing/game.exe")


def test_fresh_install_state_and_step_validation(catalog_calls):
    api = Api()
    state = api.get_onboarding_state()
    assert state == {
        "success": True,
        "status": "",
        "step": "",
        "catalog_held": True,
        "profile": "fresh",
        "intro": False,
    }

    for step in ("welcome", "catalog", "import"):
        res = api.set_onboarding_step(step)
        assert res == {"success": True, "step": step}
        assert api.get_onboarding_state()["step"] == step

    for bad in ("", "unknown", "WELCOME", None, 123, ["welcome"]):
        res = api.set_onboarding_step(bad)
        assert res["success"] is False
        assert isinstance(res.get("error"), str) and res["error"]


@pytest.mark.parametrize(
    ("legacy", "mapped"),
    [
        ("welcome", "welcome"),
        ("catalog", "catalog"),
        ("lc", "catalog"),
        ("import", "import"),
        ("extension", "import"),
        ("done", "import"),
    ],
)
def test_every_legacy_step_resumes_at_its_new_step(catalog_calls, legacy, mapped):
    # A six-step session left by wLib 1.1 to 1.3, with games imported on the
    # way: it stays a pending setup, not an existing profile.
    _add_game()
    database.update_setting("onboarding_step", legacy)
    api = Api()
    state = api.get_onboarding_state()
    assert state["profile"] == "pending"
    assert state["step"] == mapped
    assert state["intro"] is False
    # Only a session that already left Information sources resumes unheld.
    assert state["catalog_held"] is (mapped != "import")
    assert catalog_calls == ([] if mapped != "import" else [False])
    # An old client sending an old id gets the new step stored.
    assert api.set_onboarding_step(legacy) == {"success": True, "step": mapped}
    assert database.get_setting("onboarding_step") == mapped


@pytest.mark.parametrize("status", ["done", "skipped"])
def test_finish_saves_status_clears_step_marks_intro_and_releases(
    catalog_calls, status
):
    api = Api()
    assert api.set_onboarding_step("import")["success"] is True
    res = api.finish_onboarding(status)
    assert res == {"success": True, "status": status, "catalog_started": True}
    assert catalog_calls == [True]
    assert api.get_onboarding_state() == {
        "success": True,
        "status": status,
        "step": "",
        "catalog_held": False,
        "profile": "fresh",
        "intro": False,
    }
    assert database.get_setting("onboarding") == status
    assert database.get_setting("onboarding_step") == ""
    assert database.get_setting(ONBOARDING_INTRO_SETTING) == "seen"

    # After a restart setup stays closed and no introduction shows.
    again = Api().get_onboarding_state()
    assert again["profile"] == "finished"
    assert again["intro"] is False


@pytest.mark.parametrize("status", ["done", "skipped"])
def test_finished_before_the_update_gets_only_the_introduction(catalog_calls, status):
    database.update_setting("onboarding", status)
    api = Api()
    state = api.get_onboarding_state()
    assert state["profile"] == "finished"
    assert state["intro"] is True
    assert state["catalog_held"] is False
    assert catalog_calls == [False]


def test_existing_library_without_setup_gets_only_the_introduction(catalog_calls):
    _add_game()
    api = Api()
    state = api.get_onboarding_state()
    assert state["profile"] == "existing"
    assert state["status"] == ""
    assert state["intro"] is True
    # Ordinary startup policy: no wait for the introduction.
    assert state["catalog_held"] is False
    assert catalog_calls == [False]
    assert database.get_setting(ONBOARDING_INTRO_SETTING) == "pending"


def test_dismissed_introduction_stays_closed_and_profile_stays_existing(catalog_calls):
    _add_game()
    api = Api()
    assert api.dismiss_onboarding_intro() == {"success": True}
    assert api.get_onboarding_state()["intro"] is False

    # The library empties later: still no full setup, no introduction.
    for game in database.get_all_games():
        database.delete_game(int(game["id"]))
    again = Api().get_onboarding_state()
    assert again["profile"] == "existing"
    assert again["intro"] is False
    assert again["catalog_held"] is False
    # No setting was reset.
    assert database.get_setting("onboarding") in (None, "")


def test_profile_with_a_catalog_copy_is_existing(monkeypatch):
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, *, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "abc")
    state = Api().get_onboarding_state()
    assert state["profile"] == "existing"
    assert state["catalog_held"] is False


def test_empty_initialized_profile_without_setup_is_fresh(catalog_calls):
    # First launch may write defaults before the bridge starts.
    database.update_setting("theme", "dark")
    state = Api().get_onboarding_state()
    assert state["profile"] == "fresh"
    assert state["catalog_held"] is True


def test_synced_completion_during_setup_closes_it_without_introduction(catalog_calls):
    database.update_setting("onboarding_step", "catalog")
    api = Api()
    assert api.get_onboarding_state()["profile"] == "pending"
    # Another device finished setup; the sync merge adopts its state.
    database.update_setting("onboarding", "done")
    assert api.get_onboarding_state()["status"] == "done"

    restarted = Api().get_onboarding_state()
    assert restarted["profile"] == "finished"
    assert restarted["step"] == ""
    assert restarted["intro"] is False
    assert restarted["catalog_held"] is False


def test_finish_rejects_invalid_status(catalog_calls):
    api = Api()
    for bad in ("", "finished", "DONE", None, True, 1):
        res = api.finish_onboarding(bad)
        assert res["success"] is False
        assert isinstance(res.get("error"), str) and res["error"]
    assert api._catalog_held is True
    assert catalog_calls == []


def test_release_is_idempotent_and_respects_catalog_enabled(catalog_calls):
    api = Api()
    first = api.release_catalog_hold()
    assert first == {"success": True, "released": True, "started": True}
    assert catalog_calls == [True]
    second = api.release_catalog_hold()
    assert second == {"success": True, "released": False, "started": False}
    assert catalog_calls == [True]

    catalog_calls.clear()
    api_off = Api()
    assert api_off.save_settings({"catalog_enabled": False})["success"] is True
    released = api_off.release_catalog_hold()
    assert released == {"success": True, "released": True, "started": False}
    assert catalog_calls == []
    assert api_off._catalog_held is False


def test_onboarding_methods_return_error_payload_on_db_failure(
    catalog_calls, monkeypatch
):
    api = Api()

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("core.api_mixins.onboarding.get_setting", boom)
    monkeypatch.setattr("core.api_mixins.onboarding.update_setting", boom)
    monkeypatch.setattr("core.api_mixins.onboarding.update_settings", boom)

    for res in (
        api.get_onboarding_state(),
        api.set_onboarding_step("catalog"),
        api.finish_onboarding("done"),
        api.dismiss_onboarding_intro(),
    ):
        assert res["success"] is False
        assert "locked" in str(res.get("error", ""))
    # A failed finish keeps the hold: nothing goes out.
    assert api._catalog_held is True
    assert catalog_calls == []

    monkeypatch.setattr(api, "_release_catalog_hold", boom)
    rel = api.release_catalog_hold()
    assert rel["success"] is False
    assert "locked" in str(rel.get("error", ""))


def test_upgrade_without_games_catalog_or_setup_is_existing(
    tmp_path, monkeypatch, catalog_calls
):
    path = tmp_path / "older.db"
    monkeypatch.setattr(database, "DB_PATH", str(path))
    conn = sqlite3.connect(path)
    try:
        conn.executescript("""
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO settings VALUES ('theme', 'dark');
        """)
    finally:
        conn.close()
    api = Api()
    state = api.get_onboarding_state()
    assert state["profile"] == "existing"
    assert state["intro"] and not state["catalog_held"]
    assert catalog_calls == [False]
    assert api.dismiss_onboarding_intro()["success"]
    assert Api().get_onboarding_state()["intro"] is False
    assert database.get_setting("theme") == "dark"
