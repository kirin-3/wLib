# pyright: reportMissingImports=false, reportPrivateUsage=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""The first-run hold: no automatic game request before the user's choices."""

from __future__ import annotations

import socket
import sqlite3

import pytest

from core import database, network_policy, source_choices
from core.api import Api
from core.catalog import CatalogClient
from core.source_choices import BUILTIN_PROVIDER_ORDER

pytestmark = pytest.mark.setup_hold


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    source_choices.forget_policy()


@pytest.fixture
def catalog_calls(monkeypatch) -> list[bool]:
    calls: list[bool] = []

    def fake_start(self, *, force: bool = False, allow_network_once: bool = False):
        calls.append(force)
        return True

    monkeypatch.setattr(CatalogClient, "start_background", fake_start)
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "")
    return calls


@pytest.fixture
def connections(monkeypatch) -> list[object]:
    """Every outgoing socket connection any helper tries (all fail)."""
    attempts: list[object] = []

    def record_connect(self, address, *args, **kwargs):
        attempts.append(address)
        raise OSError("network disabled in tests")

    def record_create(address, *args, **kwargs):
        attempts.append(address)
        raise OSError("network disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", record_connect)
    monkeypatch.setattr(socket, "create_connection", record_create)
    return attempts


def _blocked_sites() -> list[str]:
    return [
        site
        for site in BUILTIN_PROVIDER_ORDER
        if not network_policy.request_allowed(site=site)[0]
    ]


def test_new_install_holds_every_automatic_request_and_catalog_path(
    catalog_calls, connections
):
    api = Api()
    assert api._catalog_held is True
    assert catalog_calls == []

    # Every automatic dispatch is refused with its own code.
    assert _blocked_sites() == list(BUILTIN_PROVIDER_ORDER)
    allowed, code, _ = network_policy.request_allowed(site="f95")
    assert (allowed, code) == (False, "setup_pending")
    assert source_choices.automatic_network_allowed() is False
    assert source_choices.automatic_site_allowed("lc") is False
    # Settings keeps showing the stored choice, not the hold.
    assert api.get_settings()["local_only"] is False

    # Setup changes: catalog off and on, LC and its threads, sites.
    assert api.save_settings({"catalog_enabled": False})["success"] is True
    assert api.save_settings({"catalog_enabled": True})["success"] is True
    assert api.save_settings({"lc_enabled": True})["success"] is True
    assert api.save_settings({"sources_off": ["dlsite"]})["success"] is True
    assert api.save_settings({"sources_override_enabled": True})["success"] is True
    assert api.save_settings({"sources_off_override": ["vndb"]})["success"] is True

    # Manual catalog check and a forced start during the hold.
    check = api.check_catalog_now()
    assert check["success"] is True
    assert check["started"] is False
    assert api._start_catalog(force=True) is False
    assert catalog_calls == []
    assert connections == []


def test_skip_on_welcome_with_defaults_starts_one_catalog_check(catalog_calls):
    api = Api()
    res = api.finish_onboarding("skipped")
    assert res["success"] is True
    assert res["catalog_started"] is True
    assert catalog_calls == [True]
    assert _blocked_sites() == []
    # A second end (double click) does not start another check.
    assert api.finish_onboarding("skipped")["catalog_started"] is False
    assert api.release_catalog_hold()["released"] is False
    assert catalog_calls == [True]


def test_next_with_catalog_off_never_contacts_the_catalog(catalog_calls, connections):
    api = Api()
    assert api.save_settings({"catalog_enabled": False})["success"] is True
    assert api.release_catalog_hold() == {
        "success": True,
        "released": True,
        "started": False,
    }
    assert api.finish_onboarding("done")["catalog_started"] is False
    # Restart: finished, catalog off, still no contact.
    Api()
    assert catalog_calls == []
    assert connections == []


def test_local_only_keeps_traffic_blocked_after_setup_and_restart(
    catalog_calls, connections
):
    api = Api()
    assert api.save_settings({"local_only": True})["success"] is True
    assert api.release_catalog_hold()["started"] is False
    assert api.finish_onboarding("done")["success"] is True
    assert catalog_calls == []
    assert network_policy.request_allowed(site="f95")[1] == "local_only"

    restarted = Api()
    assert restarted._catalog_held is False
    assert catalog_calls == []
    assert _blocked_sites() == list(BUILTIN_PROVIDER_ORDER)
    assert connections == []


def test_failed_skip_save_keeps_the_hold_and_retry_releases_once(
    catalog_calls, monkeypatch
):
    api = Api()

    real_update = database.update_settings
    fail = {"on": True}

    def flaky(*args, **kwargs):
        if fail["on"]:
            raise sqlite3.OperationalError("database is locked")
        return real_update(*args, **kwargs)

    monkeypatch.setattr("core.api_mixins.onboarding.update_settings", flaky)
    failed = api.finish_onboarding("skipped")
    assert failed["success"] is False
    assert api._catalog_held is True
    assert source_choices.setup_hold_active() is True
    assert catalog_calls == []

    fail["on"] = False
    assert api.finish_onboarding("skipped")["success"] is True
    assert catalog_calls == [True]
    assert database.get_setting("onboarding") == "skipped"


def test_restart_on_sources_step_holds_again(catalog_calls):
    database.update_setting("onboarding_step", "catalog")
    api = Api()
    assert api._catalog_held is True
    assert catalog_calls == []
    assert source_choices.setup_hold_active() is True


def test_resumed_final_step_follows_saved_local_only(catalog_calls, connections):
    # Build your library with Local only saved and the catalog on.
    database.update_settings({"onboarding_step": "import", "local_only": "true"})
    source_choices.forget_policy()
    api = Api()
    assert api._catalog_held is False
    assert source_choices.setup_hold_active() is False
    assert catalog_calls == []
    assert api.finish_onboarding("done")["catalog_started"] is False
    assert catalog_calls == []
    assert connections == []


def test_resumed_final_step_starts_the_check_when_permitted(catalog_calls):
    database.update_setting("onboarding_step", "import")
    api = Api()
    assert api._catalog_held is False
    assert catalog_calls == [False]
    # Finishing later does not start a second one.
    assert api.finish_onboarding("done")["catalog_started"] is False
    assert catalog_calls == [False]


def test_prior_profile_without_completion_or_catalog_runs_ordinary_check(
    catalog_calls,
):
    database.add_game("Old game", "/games/old/game.exe")
    api = Api()
    assert api._catalog_held is False
    assert api.get_onboarding_state()["intro"] is True
    assert catalog_calls == [False]
    assert _blocked_sites() == []


def test_catalog_copy_means_a_prior_profile(monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(
        CatalogClient,
        "start_background",
        lambda self, *, force=False: calls.append(force) or True,
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "abc123")
    api = Api()
    assert api._catalog_held is False
    assert calls == [False]


@pytest.mark.parametrize("status", ["done", "skipped"])
def test_not_held_when_onboarding_is_finished(catalog_calls, status):
    database.update_setting("onboarding", status)
    api = Api()
    assert api._catalog_held is False
    assert catalog_calls == [False]


def test_catalog_off_on_a_new_install_still_holds_other_traffic(catalog_calls):
    database.update_setting("catalog_enabled", "0")
    api = Api()
    assert api._catalog_held is True
    assert _blocked_sites() == list(BUILTIN_PROVIDER_ORDER)
    # Turning the catalog on during setup waits for the release.
    assert api.save_settings({"catalog_enabled": True})["success"] is True
    assert catalog_calls == []
    assert api.release_catalog_hold()["started"] is True
    assert catalog_calls == [True]


def test_explicit_one_time_requests_pass_the_hold(catalog_calls):
    Api()
    assert network_policy.request_allowed(site="f95", allow_once=True)[0] is True
    with network_policy.explicit_network_scope(sites=["f95"]):
        assert network_policy.request_allowed(site="f95")[0] is True
    assert network_policy.request_allowed(site="f95")[0] is False


def test_startup_hold_precedes_download_services(monkeypatch, catalog_calls):
    observed = []
    build = Api._build_download_queue

    def record_policy(self, *args, **kwargs):
        observed.append(
            (source_choices.setup_hold_active(), source_choices.local_only())
        )
        return build(self, *args, **kwargs)

    monkeypatch.setattr(Api, "_build_download_queue", record_policy)
    api = Api()
    assert observed == [(True, True)]
    assert not source_choices.current_policy().local_only
    assert not network_policy.renderer_url_allowed("https://example.org/cover.jpg")
    assert api.release_catalog_hold()["success"]
    assert not source_choices.local_only()
