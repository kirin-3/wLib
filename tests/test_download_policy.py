# SPDX-License-Identifier: GPL-3.0-or-later
"""Download source preferences and their one ranking (configure-game-download-sources)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import cast

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.download_policy import (
    DOWNLOAD_POLICY_COLUMN,
    DOWNLOAD_POLICY_SETTING,
    DOWNLOAD_SITES,
    DownloadPolicy,
    DownloadPolicyError,
    EffectiveDownloadPolicy,
    download_policy_payload,
    download_policy_written,
    effective_download_policy,
    normalize_download_policy,
    validate_download_policy,
)
from core.download_ranking import (
    DIFFERENT_VERSION,
    EDITION_UNCERTAIN,
    INCOMPARABLE,
    OLDER_VERSION,
    UNKNOWN_VERSION,
    rank_download_sites,
)
from core.downloads import credentials
from core.library_backup import (
    SECTION_METADATA,
    SECTION_SETTINGS_GENERAL,
    SUPPORTED_SECTIONS,
    apply_library_backup,
    build_library_backup,
    build_sync_backup,
)
from core.sources.registry import build_providers

F95 = "https://f95zone.to/threads/game.100/"
LC = "https://lewdcorner.com/threads/200/"


@pytest.fixture(autouse=True)
def _db() -> None:
    database.init_db()


def _api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _game() -> int:
    game_id = database.add_game("Both", "/both", F95, "1.0", lc_url=LC, lc_mode="on")
    assert game_id is not None
    return game_id


def _stored(game_id: int) -> object:
    game = database.get_game(game_id)
    assert game is not None
    raw = game[DOWNLOAD_POLICY_COLUMN]
    if not download_policy_written(raw):
        return None
    return download_policy_payload(normalize_download_policy(raw))


# --- 1.1 portable global and game orders ------------------------------------


def test_download_sites_are_the_providers_with_builds():
    assert DOWNLOAD_SITES == tuple(provider.id for provider in build_providers())


def test_unknown_sites_are_dropped_on_read_and_refused_on_write():
    assert normalize_download_policy('{"order": ["itch", "lc", "lc", "f95"]}') == (
        DownloadPolicy(("lc", "f95"), None)
    )
    # Only a newer wLib's sites: unusable, never an automatic order.
    assert normalize_download_policy('{"order": ["itch"]}') == DownloadPolicy()
    assert normalize_download_policy('{"order": []}').order == ()
    assert normalize_download_policy("not json") == DownloadPolicy()
    for bad in (
        {"order": ["itch"]},
        {"order": ["lc", "lc"]},
        {"order": "lc"},
        {"prefer_purchases": "yes"},
        {"other": 1},
        [],
    ):
        with pytest.raises(DownloadPolicyError):
            _ = validate_download_policy(bad)


def test_game_keys_override_global_keys():
    global_policy = DownloadPolicy(("f95",), True)
    assert effective_download_policy(DownloadPolicy(), global_policy) == (
        EffectiveDownloadPolicy(("f95",), "global", True, "global")
    )
    # An explicit empty game order keeps the game automatic.
    assert effective_download_policy(DownloadPolicy((), False), global_policy) == (
        EffectiveDownloadPolicy((), "game", False, "game")
    )
    assert effective_download_policy(DownloadPolicy(), DownloadPolicy()).automatic


def test_global_policy_set_reset_and_undo():
    api = _api()
    try:
        result = api.set_download_policy({"order": ["lc", "f95"]})
        assert result["policy"] == {"order": ["lc", "f95"], "prefer_purchases": False}
        assert result["previous"] == {"order": [], "prefer_purchases": False}
        # Only the given keys change.
        result = api.set_download_policy({"prefer_purchases": True})
        assert result["policy"] == {"order": ["lc", "f95"], "prefer_purchases": True}
        refused = api.set_download_policy({"order": ["steam"]})
        assert refused["error_code"] == "unknown_site"
        assert api.get_download_policy()["policy"] == result["policy"]
        reset = api.reset_download_policy()
        assert database.get_setting(DOWNLOAD_POLICY_SETTING) == "{}"
        assert reset["policy"] == {"order": [], "prefer_purchases": False}
        _ = api.set_download_policy(cast(dict[str, object], reset["previous"]))
        assert api.get_download_policy()["policy"] == result["policy"]
        # An empty order is automatic and is not stored.
        _ = api.set_download_policy({"order": [], "prefer_purchases": False})
        assert database.get_setting(DOWNLOAD_POLICY_SETTING) == "{}"
    finally:
        api.source_resolver.shutdown()


def test_game_policy_inherit_override_clear_and_undo():
    api = _api()
    game_id = _game()
    try:
        _ = api.set_download_policy({"order": ["f95"]})
        view = api.get_game_download_policy(game_id)
        assert view["game_policy"] == {}
        assert view["effective"] == {
            "order": ["f95"],
            "order_from": "global",
            "prefer_purchases": False,
            "purchases_from": "default",
        }
        first = api.set_game_download_policy(game_id, {"order": ["lc"]})
        assert first["previous"] is None and first["changed"] is True
        second = api.set_game_download_policy(game_id, {"prefer_purchases": True})
        assert second["game_policy"] == {"order": ["lc"], "prefer_purchases": True}
        effective = api.get_game_download_policy(game_id)["effective"]
        assert cast(dict[str, object], effective)["order_from"] == "game"
        # A key set to None inherits again; the other key stays.
        third = api.set_game_download_policy(game_id, {"order": None})
        assert third["game_policy"] == {"prefer_purchases": True}
        # Undo restores the earlier policy exactly.
        _ = api.set_game_download_policy(game_id, third["previous"], replace=True)
        assert api.get_game_download_policy(game_id)["game_policy"] == {
            "order": ["lc"],
            "prefer_purchases": True,
        }
        # Clear: an explicit `{}` that syncs; Undo of the first write: never written.
        cleared = api.set_game_download_policy(game_id, None)
        assert cleared["game_policy"] == {}
        with closing(database.get_connection()) as conn:
            row = conn.execute(
                "SELECT download_policy FROM games WHERE id=?", (game_id,)
            ).fetchone()
        assert row[0] == "{}"
        _ = api.set_game_download_policy(game_id, None, replace=True)
        assert _stored(game_id) is None
        assert api.set_game_download_policy(9999, {"order": []})["error_code"] == (
            "game_not_found"
        )
    finally:
        api.source_resolver.shutdown()


def _signed_in_with_purchase() -> None:
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps(
                {"cookies": [{"name": "secret-cookie"}], "user_agent": "UA-SECRET"}
            ),
            credentials.DLSITE_SESSION_STATE: "connected",
        }
    )
    database.replace_dlsite_purchases(
        [{"workno": "RJ01609862", "site_id": "maniax", "name_en": "Game"}]
    )


def _import_metadata(extra: dict[str, object], *, merge_mode: str = "overwrite"):
    metadata: dict[str, object] = {"title": "Both", "f95_url": F95, **extra}
    backup = build_library_backup({"sections": [SECTION_METADATA]})
    backup["games"] = [{"metadata": metadata}]
    return apply_library_backup(
        backup, {"sections": [SECTION_METADATA]}, merge_mode=merge_mode
    )


def test_backup_and_sync_carry_the_policy_without_account_data():
    game_id = _game()
    _signed_in_with_purchase()
    policy = {"order": ["lc", "dlsite"], "prefer_purchases": True}
    database.update_game(game_id, {DOWNLOAD_POLICY_COLUMN: policy})
    database.update_setting(DOWNLOAD_POLICY_SETTING, '{"order":["f95"]}')
    backup = build_library_backup({"sections": list(SUPPORTED_SECTIONS)})
    sync = build_sync_backup("2026-01-01T00:00:00Z", "device")
    for data in (backup, sync):
        text = json.dumps(data)
        assert "secret-cookie" not in text and "UA-SECRET" not in text
        assert "RJ01609862" not in text, "the purchase cache stays on the device"
        games = cast(list[dict[str, dict[str, object]]], data["games"])
        assert games[0]["metadata"][DOWNLOAD_POLICY_COLUMN] == policy
    general = cast(dict[str, dict[str, str]], backup["settings"])["general"]
    assert json.loads(general[DOWNLOAD_POLICY_SETTING]) == {"order": ["f95"]}

    # An older file (no key or null) and only unknown sites keep the local policy.
    _ = _import_metadata({})
    _ = _import_metadata({DOWNLOAD_POLICY_COLUMN: None})
    _ = _import_metadata({DOWNLOAD_POLICY_COLUMN: {"order": ["itch"]}})
    assert _stored(game_id) == policy
    _ = _import_metadata(
        {DOWNLOAD_POLICY_COLUMN: {"order": ["f95"]}}, merge_mode="fill_missing"
    )
    assert _stored(game_id) == policy
    _ = _import_metadata({DOWNLOAD_POLICY_COLUMN: {"order": ["f95"]}})
    assert _stored(game_id) == {"order": ["f95"]}
    # An explicit empty object clears it.
    _ = _import_metadata({DOWNLOAD_POLICY_COLUMN: {}})
    assert _stored(game_id) == {}


def _import_setting(value: object | None):
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    general = cast(dict[str, dict[str, object]], backup["settings"])["general"]
    if value is None:
        _ = general.pop(DOWNLOAD_POLICY_SETTING, None)
    else:
        general[DOWNLOAD_POLICY_SETTING] = value
    return apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})


def test_global_policy_import_keeps_local_unless_explicitly_reset():
    stored = '{"order":["lc"],"prefer_purchases":true}'
    database.update_setting(DOWNLOAD_POLICY_SETTING, stored)
    for value in (None, "", '{"order": ["steam"]}', "[]"):
        _ = _import_setting(value)
        assert database.get_setting(DOWNLOAD_POLICY_SETTING) == stored
    _ = _import_setting('{"order": ["ryuugames", "steam"]}')
    assert database.get_setting(DOWNLOAD_POLICY_SETTING) == '{"order":["ryuugames"]}'
    _ = _import_setting("{}")
    assert database.get_setting(DOWNLOAD_POLICY_SETTING) == "{}"


def test_migration_adds_the_column_again_safely():
    game_id = _game()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("DROP TRIGGER IF EXISTS sync_games_update")
        _ = conn.execute(f"ALTER TABLE games DROP COLUMN {DOWNLOAD_POLICY_COLUMN}")
    for _ in range(2):
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
    assert _stored(game_id) is None


# --- ranking ---------------------------------------------------------------


def _option(site: str, version: str = "") -> dict[str, object]:
    return {"site": site, "version": version, "older": False}


AUTO = EffectiveDownloadPolicy()


def _rank(game, options, policy=AUTO, **kwargs):  # noqa: ANN001, ANN202
    return rank_download_sites(game, options, policy, **kwargs)


@pytest.mark.parametrize(
    ("latest", "expected"), [("lc", "lc"), ("f95", "f95"), ("both", "f95"), ("", "f95")]
)
def test_automatic_ranking_keeps_the_legacy_opening_site(latest, expected):
    game = {"latest_site": latest, "latest_version": "1.1"}
    options = [_option("f95", "1.1"), _option("lc", "1.1")]
    ranking = _rank(game, options)
    assert ranking["recommended"] == expected
    assert ranking["reason_code"] == "tracked"
    assert [site["review"] for site in ranking["sites"]] == ["", ""]
    assert ranking["fallback"] == ""


def test_game_order_wins_over_global_order_on_a_tie():
    game = {"latest_site": "both", "latest_version": "1.2"}
    options = [_option("f95", "1.2"), _option("lc", "1.2")]
    own = effective_download_policy(
        DownloadPolicy(("lc",), None), DownloadPolicy(("f95",), None)
    )
    ranking = _rank(game, options, own)
    assert (ranking["recommended"], ranking["reason_code"]) == ("lc", "game_order")
    assert "for this game" in ranking["reason"]
    global_only = effective_download_policy(
        DownloadPolicy(), DownloadPolicy(("lc",), None)
    )
    ranking = _rank(game, options, global_only)
    assert (ranking["recommended"], ranking["reason_code"]) == ("lc", "global_order")
    assert "for this game" not in ranking["reason"]


def test_a_preferred_site_that_is_not_offered_is_explained_and_not_turned_on():
    game = {"latest_site": "both", "latest_version": "1.2"}
    policy = effective_download_policy(DownloadPolicy(("lc",), None), DownloadPolicy())
    ranking = _rank(
        game,
        [_option("f95", "1.2")],
        policy,
        unavailable={"lc": "off"},
    )
    assert ranking["recommended"] == "f95"
    assert [site["site"] for site in ranking["sites"]] == ["f95"]
    assert ranking["fallback"] == (
        "LewdCorner is first in your download order, but it is turned off in Settings."
    )


def test_selected_lc_target_and_newer_f95_compare_by_evidence():
    """F95 1.2 is not older than the tracked LC 1.1, and neither stands in silently."""
    game = {"latest_site": "lc", "latest_version": "1.1"}
    options = [_option("f95", "1.2"), _option("lc", "1.1")]
    ranking = _rank(game, options)
    f95, lc = ranking["sites"]
    assert (f95["older"], f95["review"]) == (False, DIFFERENT_VERSION)
    assert "1.2" in f95["review_message"] and "1.1" in f95["review_message"]
    assert (lc["older"], lc["review"]) == (False, "")
    assert ranking["recommended"] == "lc"
    # Even an order that puts F95 first does not substitute 1.2 for 1.1.
    f95_first = effective_download_policy(DownloadPolicy(("f95",)), DownloadPolicy())
    ranking = _rank(game, options, f95_first)
    assert ranking["recommended"] == "lc"
    assert "F95Zone is first in your download order, but" in ranking["fallback"]
    # LC gone: F95 is still offered, but only for review.
    alone = _rank(game, [_option("f95", "1.2")])
    assert alone["recommended"] == "f95"
    assert alone["sites"][0]["review"] == DIFFERENT_VERSION


@pytest.mark.parametrize(
    ("site", "version", "target_site", "older", "review"),
    [
        ("f95", "1.0", "lc", True, OLDER_VERSION),
        ("f95", "Ep 3", "lc", False, INCOMPARABLE),
        ("f95", "", "lc", False, UNKNOWN_VERSION),
        ("ryuugames", "V1.2", "f95", False, INCOMPARABLE),
        ("f95", "0.9", "ryuugames", False, INCOMPARABLE),
        ("dlsite", "", "f95", False, UNKNOWN_VERSION),
        ("lc", "", "", False, UNKNOWN_VERSION),
        ("lc", "", "both", False, UNKNOWN_VERSION),
        ("lc", "1.2", "lc", False, DIFFERENT_VERSION),
        ("f95", "1.0", "both", True, OLDER_VERSION),
    ],
)
def test_review_codes(site, version, target_site, older, review):
    game = {"latest_site": target_site, "latest_version": "1.1"}
    ranking = _rank(game, [_option(site, version)], purchase="exact")
    assert (ranking["sites"][0]["older"], ranking["sites"][0]["review"]) == (
        older,
        review,
    )


@pytest.mark.parametrize(
    ("site", "version", "message"),
    [
        ("f95", "1.0", "F95Zone has 1.0, older than the tracked version 1.1."),
        ("lc", "1.2", "LewdCorner has 1.2, not the tracked version 1.1."),
        (
            "lc",
            "",
            "LewdCorner gives no version, so it may not be the tracked version 1.1.",
        ),
        (
            "dlsite",
            "",
            "Your DLsite purchase gives no version, so it may not be the tracked"
            " version 1.1.",
        ),
    ],
)
def test_a_review_names_the_site_and_both_versions(site, version, message):
    game = {"latest_site": "both", "latest_version": "1.1"}
    ranking = _rank(game, [_option(site, version)], purchase="exact")
    assert ranking["sites"][0]["review_message"] == message


@pytest.mark.parametrize(
    ("tracked", "target", "older"),
    [("both", "1.2", [False, True]), ("lc", "1.1", [False, False])],
)
def test_the_version_of_the_tracked_site_stands_in_for_a_missing_one(
    tracked, target, older
):
    game = {"latest_site": tracked, "latest_version": ""}
    ranking = _rank(game, [_option("f95", "1.2"), _option("lc", "1.1")])
    assert ranking["target_version"] == target
    assert [site["older"] for site in ranking["sites"]] == older


@pytest.mark.parametrize(
    ("primary", "expected"), [("dlsite", "dlsite"), ("", "lc"), ("f95", "lc")]
)
def test_the_primary_source_opens_first_when_the_latest_site_is_not_offered(
    primary, expected
):
    options = [_option("lc"), _option("dlsite")]
    for latest in ("", "f95"):
        ranking = _rank({"latest_site": latest}, options, primary=primary)
        assert ranking["recommended"] == expected
        assert ranking["reason_code"] == "automatic"


@pytest.mark.parametrize("latest", ["", "both"])
def test_f95_opens_before_the_primary_source_without_one_latest_site(latest):
    options = [_option("lc"), _option("f95")]
    ranking = _rank({"latest_site": latest}, options, primary="lc")
    assert ranking["recommended"] == "f95"


def test_a_tracked_site_that_is_not_offered_is_explained():
    game = {"latest_site": "lc", "latest_version": "1.2"}
    options = [_option("f95", "1.1"), _option("ryuugames", "V1.2")]
    ranking = _rank(game, options, unavailable={"lc": "off"})
    assert ranking["fallback"] == (
        "LewdCorner has the tracked version, but it is turned off in Settings."
    )
    assert ranking["reason"] == "No site has a verified match; F95Zone opens first."


def test_no_target_needs_no_review():
    ranking = _rank({"latest_site": ""}, [_option("dlsite")], purchase="exact")
    assert ranking["sites"][0]["review"] == ""
    assert ranking["sites"][0]["older"] is False
    assert ranking["recommended"] == "dlsite"


def test_purchase_preference_promotes_only_an_exact_verified_purchase():
    prefer = effective_download_policy(DownloadPolicy(None, True), DownloadPolicy())
    options = [_option("f95"), _option("dlsite")]
    # A first download without a tracked version: the purchase comes first.
    first = _rank({"latest_site": ""}, options, prefer, purchase="exact")
    assert (first["recommended"], first["reason_code"]) == ("dlsite", "purchase")
    # A related listing (another edition or language) is never promoted.
    related = _rank({"latest_site": ""}, options, prefer, purchase="related")
    assert related["recommended"] == "f95"
    assert related["sites"][1]["review"] == EDITION_UNCERTAIN
    assert "related listing" in related["fallback"]
    # A specific update: the unversioned purchase is offered for review only.
    update = _rank(
        {"latest_site": "f95", "latest_version": "1.2"},
        [_option("f95", "1.2"), _option("dlsite")],
        prefer,
        purchase="exact",
    )
    assert update["recommended"] == "f95"
    assert update["sites"][1]["review"] == UNKNOWN_VERSION
    assert update["fallback"].startswith("Your DLsite purchase is not chosen")
    # No purchase can be used on this device: the reason is shown.
    lost = _rank(
        {"latest_site": ""},
        [_option("f95")],
        prefer,
        unavailable={"dlsite": "purchase_signed_out"},
    )
    assert lost["recommended"] == "f95"
    assert lost["fallback"] == (
        "No verified DLsite purchase can be used: you are not signed in to DLsite."
    )


@pytest.mark.parametrize(
    ("why", "text"),
    [
        ("off", "it is turned off in Settings"),
        ("purchase_expired", "your DLsite sign-in expired"),
        ("purchase_signed_out", "you are not signed in to DLsite"),
        ("purchase_missing", "this DLsite account has no purchase of this game"),
    ],
)
def test_a_tracked_dlsite_version_that_cannot_be_downloaded_is_explained(why, text):
    ranking = _rank(
        {"latest_site": "dlsite", "latest_version": "1.2"},
        [_option("f95", "1.2")],
        unavailable={"dlsite": why},
    )
    assert ranking["fallback"] == f"DLsite has the tracked version, but {text}."


def test_only_an_uncertain_site_is_still_offered_for_review():
    ranking = _rank(
        {"latest_site": "f95", "latest_version": "1.2"},
        [_option("dlsite")],
        purchase="exact",
    )
    assert ranking["recommended"] == "dlsite"
    assert ranking["sites"][0]["review"] == UNKNOWN_VERSION
    assert ranking["reason"] == "DLsite is the only site with downloads for this game."


def test_tracking_target_differs_from_legacy_latest_site(monkeypatch):
    """LC 1.1 is tracked while the legacy columns say F95 1.2 (task 1.4)."""
    from core import update_downloads
    from core.downloads.manager import DownloadManager
    from core.sources import state
    from core.tracking_policy import TRACKING_POLICY_COLUMN

    database.update_setting("lc_enabled", "1")
    game_id = _game()
    for site, ext, version in (("f95", "100", "1.2"), ("lc", "200", "1.1")):
        with closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            _ = state.record_version(
                game_id, site, ext, version, at="", connection=conn
            )
    legacy = database.get_game(game_id)
    assert legacy is not None
    assert (legacy["latest_version"], legacy["latest_site"]) == ("1.2", "f95")
    database.update_game(
        game_id,
        {TRACKING_POLICY_COLUMN: {"version": {"mode": "preferred", "sources": ["lc"]}}},
    )
    reads: list[str] = []

    def fetch(url, site="f95"):  # noqa: ANN001, ANN202
        _ = url
        reads.append(site)
        version = "1.1" if site == "lc" else "1.2"
        return {"success": True, "version": version, "builds": []}

    monkeypatch.setattr(update_downloads.scraper, "fetch_thread_download_links", fetch)
    service = update_downloads.UpdateDownloads(DownloadManager())
    links = service.get_links(game_id)
    assert links["site"] == "lc"
    ranking = cast(dict[str, object], links["ranking"])
    assert (ranking["target_version"], ranking["target_site"]) == ("1.1", "lc")
    sites = {s["site"]: s for s in cast(list[dict[str, object]], links["sites"])}
    # F95 1.2 is not older than the tracked LC 1.1, and not a silent stand-in.
    assert (sites["f95"]["older"], sites["f95"]["review"]) == (
        False,
        DIFFERENT_VERSION,
    )
    assert (sites["lc"]["older"], sites["lc"]["review"]) == (False, "")
    # A user who picks F95 sees the review before downloading.
    f95 = service.get_links(game_id, "f95")
    assert cast(dict[str, object], f95["review"])["code"] == DIFFERENT_VERSION
    assert reads == ["lc", "f95"]
    # The legacy columns are unchanged for older wLib.
    after = database.get_game(game_id)
    assert after is not None
    assert (after["latest_version"], after["latest_site"]) == ("1.2", "f95")
