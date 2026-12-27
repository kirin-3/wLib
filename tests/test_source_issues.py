# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for device-local source issue detection (design D1)."""

from __future__ import annotations

import sqlite3

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database
from core.source_choices import SOURCES_OFF_SETTING, forget_sites_off
from core.sources.issues import source_issues_for_games


@pytest.fixture
def issues_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    forget_sites_off()
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    yield conn
    conn.close()
    forget_sites_off()


def _ryuu_link(post_id: str) -> list[dict[str, str]]:
    return [
        {
            "source": "ryuugames",
            "id": post_id,
            "url": f"https://www.ryuugames.com/?p={post_id}",
        }
    ]


def test_better_source_for_ryuugames_game_with_group_f95_thread(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    games = database.get_all_games()

    assert source_issues_for_games(games) == {game_id: ["better_source"]}


def test_better_source_skips_ignored_partner(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    database.update_game(game_id, {"ignored_sources": ["f95:100"]})

    assert source_issues_for_games(database.get_all_games()) == {}


def test_better_source_skips_partner_held_by_another_game(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    ryuu_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(ryuu_id, "page", _ryuu_link("42"))
    database.add_game("F95 Game", "", "https://f95zone.to/threads/100/")

    # Both full list and single-game slice must skip the claimed thread.
    assert source_issues_for_games(database.get_all_games()) == {}
    assert source_issues_for_games(database.get_games_by_ids([ryuu_id])) == {}


def test_better_source_respects_lc_rules_and_premium_tier(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, tier, url, first_seen, last_seen) "
        "VALUES (200, 'Free LC', 'free', 'https://lewdcorner.com/threads/200/', '', '')"
    )
    issues_catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, tier, url, first_seen, last_seen) "
        "VALUES (201, 'Premium LC', 'premium', 'https://lewdcorner.com/threads/201/', '', '')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [
            ("g_free", "ryuugames", "10"),
            ("g_free", "lc", "200"),
            ("g_prem", "ryuugames", "11"),
            ("g_prem", "lc", "201"),
        ],
    )
    issues_catalog.commit()
    free_id = database.add_game("Free LC Partner", "")
    database.replace_game_links(free_id, "page", _ryuu_link("10"))
    prem_id = database.add_game("Prem LC Partner", "")
    database.replace_game_links(prem_id, "page", _ryuu_link("11"))
    games = database.get_all_games()

    # LC disabled -> neither gets better_source.
    assert source_issues_for_games(games, lc_enabled=False, lc_plus=False) == {}
    # LC enabled, no Plus -> only free partner counts.
    assert source_issues_for_games(games, lc_enabled=True, lc_plus=False) == {
        free_id: ["better_source"]
    }
    # LC enabled + Plus -> both count.
    assert source_issues_for_games(games, lc_enabled=True, lc_plus=True) == {
        free_id: ["better_source"],
        prem_id: ["better_source"],
    }
    # Ignoring the LC partner excludes it from better_source.
    database.update_game(free_id, {"ignored_sources": ["lc:200"]})
    assert source_issues_for_games(
        database.get_all_games(), lc_enabled=True, lc_plus=True
    ) == {prem_id: ["better_source"]}


def test_source_gone_detected_and_cleared_when_thread_returns(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (300, 'Gone F95', 'https://f95zone.to/threads/300/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (301, 'Current F95', 'https://f95zone.to/threads/301/', '', '', NULL)"
    )
    issues_catalog.commit()

    gone_id = database.add_game("Gone", "", "https://f95zone.to/threads/300/")
    database.add_game("Current", "", "https://f95zone.to/threads/301/")
    database.add_game("Unknown", "", "https://f95zone.to/threads/999999/")

    assert source_issues_for_games(database.get_all_games()) == {
        gone_id: ["source_gone"]
    }

    # Thread comes back to current in a later catalog.
    issues_catalog.execute(
        "UPDATE f95_threads SET removed_at = NULL WHERE thread_id = 300"
    )
    issues_catalog.commit()
    assert source_issues_for_games(database.get_all_games()) == {}


def test_source_off_and_catalog_off(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (400, 'Gone F95', 'https://f95zone.to/threads/400/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "401")],
    )
    issues_catalog.commit()

    ryuu_id = database.add_game("Ryuu Only", "")
    database.replace_game_links(ryuu_id, "page", _ryuu_link("42"))
    dual_id = database.add_game(
        "F95 + LC",
        "",
        "https://f95zone.to/threads/400/",
        lc_url="https://lewdcorner.com/threads/500/",
    )

    # Turn off Ryuugames and F95:
    # - ryuu_id: own source is off, no remaining check source -> source_off.
    #   F95 is also off, so group partner f95:401 cannot be used -> no better_source.
    # - dual_id: F95 is off, but LC is still in use -> no source_off; F95 is removed -> source_gone.
    database.update_setting(SOURCES_OFF_SETTING, '["ryuugames", "f95"]')
    forget_sites_off()
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["source_off"],
        dual_id: ["source_gone"],
    }

    # Turn only Ryuugames off (F95 back on): ryuu_id has both better_source and source_off.
    database.update_setting(SOURCES_OFF_SETTING, '["ryuugames"]')
    forget_sites_off()
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["better_source", "source_off"],
        dual_id: ["source_gone"],
    }

    # Catalog turned off: only source_off remains (no better_source, no source_gone).
    database.update_setting("catalog_enabled", "0")
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["source_off"]
    }


def test_api_get_games_and_get_games_by_ids_return_same_source_issues(issues_catalog):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (500, 'Gone', 'https://f95zone.to/threads/500/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [
            ("g1", "ryuugames", "10"),
            ("g1", "f95", "501"),
            ("g2", "ryuugames", "11"),
            ("g2", "f95", "502"),
        ],
    )
    issues_catalog.commit()

    better_id = database.add_game("Better", "")
    database.replace_game_links(better_id, "page", _ryuu_link("10"))
    claimed_ryuu_id = database.add_game("Claimed Partner", "")
    database.replace_game_links(claimed_ryuu_id, "page", _ryuu_link("11"))
    holder_id = database.add_game("Holder", "", "https://f95zone.to/threads/502/")
    gone_id = database.add_game("Gone", "", "https://f95zone.to/threads/500/")

    api = Api()
    try:
        all_by_id = {int(str(g["id"])): g for g in api.get_games()}
        for gid in (better_id, claimed_ryuu_id, holder_id, gone_id):
            partial = api.get_games_by_ids([gid])
            assert partial["success"] is True
            partial_game = partial["games"][0]
            assert partial_game.get("source_issues") == all_by_id[gid].get(
                "source_issues"
            )
        assert all_by_id[better_id]["source_issues"] == ["better_source"]
        assert all_by_id[gone_id]["source_issues"] == ["source_gone"]
        assert "source_issues" not in all_by_id[claimed_ryuu_id]
        assert "source_issues" not in all_by_id[holder_id]
    finally:
        if hasattr(api, "shutdown"):
            api.shutdown()


def _dlsite_link(work: str) -> list[dict[str, str]]:
    return [
        {
            "source": "dlsite",
            "id": work,
            "url": f"https://www.dlsite.com/maniax/work/=/product_id/{work}.html",
        }
    ]


def _report(games):
    from core.sources.issues import source_issue_report

    return source_issue_report(games, lc_enabled=False, lc_plus=False, off=())


def test_store_only_game_gets_forum_version_benefit(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "dlsite", "RJ000001"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Store Game", "")
    database.replace_game_links(game_id, "page", _dlsite_link("RJ000001"))
    before = database.get_game_links(game_id)

    report = _report(database.get_all_games())
    assert report.issues == {game_id: ["better_source"]}
    [row] = report.suggestions[game_id]
    assert (row.site, row.external_id) == ("f95", "100")
    assert row.benefits == ("version", "status", "build")
    # Computing issues changes no links.
    assert database.get_game_links(game_id) == before


def test_metadata_only_addition_from_unseen_partner(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO dlsite_works (product_id, title, circle, cover_url, url, "
        "first_seen, last_seen) VALUES ('RJ000002', 'Work', 'Circle', "
        "'https://img/cover.jpg', 'https://www.dlsite.com/x/RJ000002.html', '', '')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "f95", "100"), ("g1", "dlsite", "RJ000002")],
    )
    issues_catalog.commit()
    game_id = database.add_game("F95 Off", "", "https://f95zone.to/threads/100/")
    database.update_game(game_id, {"ignored_sources": ["f95:100"]})

    report = _report(database.get_all_games())
    [row] = report.suggestions[game_id]
    assert row.site == "dlsite"
    # Not bought on this device: no build is advertised.
    assert row.benefits == ("artwork", "metadata")
    database.update_game(game_id, {"metadata_locked": True})
    assert not _report(database.get_all_games()).suggestions


def test_vndb_status_is_not_a_version_check(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "vndb", "v77"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("VNDB", "")
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "vndb", "id": "v77", "url": "https://vndb.org/v77"}],
    )
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert row.benefits == ("version", "build")


def test_owned_purchase_is_the_only_dlsite_build_evidence(issues_catalog, monkeypatch):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "f95", "100"), ("g1", "dlsite", "RJ000003")],
    )
    issues_catalog.commit()
    game_id = database.add_game("F95 Off", "", "https://f95zone.to/threads/100/")
    database.update_game(game_id, {"ignored_sources": ["f95:100"]})

    # No values and no purchase: nothing to add, so no suggestion.
    assert _report(database.get_all_games()).suggestions == {}

    database.replace_dlsite_purchases([{"workno": "RJ000003"}])
    monkeypatch.setattr("core.downloads.credentials.get", lambda _key: "")
    assert not _report(database.get_all_games()).suggestions
    monkeypatch.setattr("core.downloads.credentials.get", lambda _key: "stored")
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert row.benefits == ("build",)


def test_unavailable_build_is_never_suggested(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "vndb", "v7"), ("g1", "dlsite", "RJ000004")],
    )
    issues_catalog.commit()
    game_id = database.add_game("VN Game", "")
    database.replace_game_links(
        game_id, "page", [{"source": "vndb", "id": "v7", "url": "https://vndb.org/v7"}]
    )
    database.replace_dlsite_purchases([{"workno": "RJ000004"}])
    # The DLsite partner is already shown through the VNDB source's group, so
    # attaching it adds nothing the game does not have.
    assert _report(database.get_all_games()).issues == {}


def test_claimed_link_is_not_suggested(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "f95", "100"), ("g1", "ryuugames", "42")],
    )
    issues_catalog.commit()
    game_id = database.add_game("F95 Off", "", "https://f95zone.to/threads/100/")
    database.update_game(game_id, {"ignored_sources": ["f95:100"]})
    assert [
        row.site for row in _report(database.get_all_games()).suggestions[game_id]
    ] == ["ryuugames"]

    other = database.add_game("Other", "")
    database.replace_game_links(other, "page", _ryuu_link("42"))
    assert game_id not in _report(database.get_all_games()).suggestions


def test_excluded_and_rejected_games_get_no_suggestions(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    assert game_id in _report(database.get_all_games()).suggestions

    database.update_game(game_id, {database.MATCH_REJECTIONS_COLUMN: ["F95:100"]})
    assert _report(database.get_all_games()).issues == {}

    database.update_game(
        game_id,
        {database.MATCH_REJECTIONS_COLUMN: [], database.MATCH_EXCLUDED_COLUMN: True},
    )
    assert _report(database.get_all_games()).issues == {}


def test_working_f95_game_gets_vndb_status_but_no_shown_values(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO vndb_vns (vn_id, title, cover_url, url, first_seen, last_seen) "
        "VALUES ('v7', 'VN', 'https://img/v7.jpg', 'https://vndb.org/v7', '', '')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "f95", "100"), ("g1", "vndb", "v7")],
    )
    issues_catalog.commit()
    game_id = database.add_game("F95 Game", "", "https://f95zone.to/threads/100/")

    [row] = _report(database.get_all_games()).suggestions[game_id]
    # The cover already shows through the catalog group; the release status
    # needs the link itself.
    assert (row.site, row.benefits) == ("vndb", ("status",))


# ---------------------------------------------------------------------------
# Observed and potential gains, galleries (redesign-game-source-management)
# ---------------------------------------------------------------------------

SIX_SCREENS = '["' + '","'.join(f"https://img/s{i}.jpg" for i in range(6)) + '"]'


def _f95_row(conn, *, version="", screens="[]", cover=""):
    conn.execute(
        "INSERT INTO f95_threads (thread_id, title, creator, version, cover_url, "
        "screens, url, first_seen, last_seen) VALUES (100, 'F95 Title', 'Dev', ?, ?, "
        "?, 'https://f95zone.to/threads/100/', '', '')",
        (version, cover, screens),
    )


def _ryuu_game_turned_off(conn):
    conn.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    conn.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    database.update_game(game_id, {"ignored_sources": ["ryuugames:42"]})
    return game_id


def test_a_version_check_is_potential_until_the_catalog_lists_a_version(
    issues_catalog,
):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "dlsite", "RJ000001"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Store Game", "")
    database.replace_game_links(game_id, "page", _dlsite_link("RJ000001"))
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert row.benefits == ("version", "status", "build")
    assert row.observed == ()
    assert row.as_payload()["observed"] == []

    _f95_row(issues_catalog, version="0.5")
    issues_catalog.commit()
    [row] = _report(database.get_all_games()).suggestions[game_id]
    # A listed version is observed; status and forum builds stay potential.
    assert row.observed == ("version",)


def test_a_partner_gallery_is_a_benefit_only_for_a_game_without_one(issues_catalog):
    _f95_row(issues_catalog, screens=SIX_SCREENS)
    game_id = _ryuu_game_turned_off(issues_catalog)
    before = database.get_game_links(game_id)

    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert row.site == "f95"
    assert "gallery" in row.benefits and "gallery" in row.observed
    # Review only: no link or screenshot is written.
    assert database.get_game_links(game_id) == before
    assert not str(database.get_game(game_id).get("screenshots") or "").strip("[]")

    database.update_game(game_id, {"user_screenshots": ["https://img/mine.jpg"]})
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert "gallery" not in row.benefits


def test_a_locked_gallery_and_locked_fields_take_no_benefit(issues_catalog):
    _f95_row(issues_catalog, screens=SIX_SCREENS, cover="https://img/cover.jpg")
    game_id = _ryuu_game_turned_off(issues_catalog)
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert {"artwork", "gallery", "metadata"} <= set(row.benefits)

    database.update_game(
        game_id, {"locked_fields": ["screenshots", "cover_image_path"]}
    )
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert "gallery" not in row.benefits and "artwork" not in row.benefits
    assert "metadata" in row.benefits


def test_rejected_claimed_and_local_games_skip_a_gallery_partner(issues_catalog):
    _f95_row(issues_catalog, screens=SIX_SCREENS)
    game_id = _ryuu_game_turned_off(issues_catalog)
    assert game_id in _report(database.get_all_games()).suggestions

    database.update_game(game_id, {database.MATCH_REJECTIONS_COLUMN: ["f95:100"]})
    assert game_id not in _report(database.get_all_games()).suggestions
    database.update_game(game_id, {database.MATCH_REJECTIONS_COLUMN: []})

    database.update_game(game_id, {database.MATCH_EXCLUDED_COLUMN: True})
    assert game_id not in _report(database.get_all_games()).suggestions
    database.update_game(game_id, {database.MATCH_EXCLUDED_COLUMN: False})

    other = database.add_game("Owner", "", "https://f95zone.to/threads/100/")
    assert other is not None
    assert game_id not in _report(database.get_all_games()).suggestions


def test_a_partner_with_only_satisfied_fields_is_not_suggested(issues_catalog):
    _f95_row(issues_catalog, screens=SIX_SCREENS, cover="https://img/cover.jpg")
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "f95", "100"), ("g1", "steam", "9")],
    )
    issues_catalog.commit()
    # An F95 game that already checks versions, shows a cover and details.
    game_id = database.add_game("F95 Game", "", "https://f95zone.to/threads/100/")
    database.update_game(game_id, {"developer": "Dev", "overview": "Text"})
    report = _report(database.get_all_games())
    assert game_id not in report.suggestions


def test_vndb_gallery_respects_content_and_provider_settings(
    issues_catalog, monkeypatch
):
    from core import artwork, game_lookup
    from core.sources.issues import gallery_counts

    refs = [
        {"url": f"https://t.vndb.org/sf/0{i}/{i}.jpg", "content": content}
        for i, content in enumerate(("safe", "explicit", "unclassified"), 1)
    ]
    monkeypatch.setattr(game_lookup, "store_gallery", lambda *_: {"v17": refs})
    key = ("vndb", "v17")
    assert gallery_counts([key]) == {key: 3}
    database.update_setting(artwork.SHOW_MATURE_SETTING, "false")
    database.update_setting(artwork.SHOW_UNCLASSIFIED_SETTING, "false")
    assert gallery_counts([key]) == {key: 1}
    database.update_setting(SOURCES_OFF_SETTING, '["vndb"]')
    forget_sites_off()
    assert gallery_counts([key]) == {}


def test_placeholder_version_is_only_a_potential_benefit():
    from core.sources.issues import observed_benefits

    assert observed_benefits(["version"], "f95", version=" Unknown ") == ()


def test_withdrawn_vndb_partner_cannot_offer_status(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "vndb", "v77"), ("g1", "f95", "100")],
    )
    issues_catalog.execute(
        "INSERT INTO vndb_vns (vn_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES ('v77', 'Work', 'https://vndb.org/v77', '', '', '2026-01-01')"
    )
    issues_catalog.commit()
    database.add_game("Game", "", "https://f95zone.to/threads/100/")
    assert not _report(database.get_all_games()).suggestions


def test_itch_gallery_counts_batch_the_package_read(issues_catalog, monkeypatch):
    from core import catalog_packages, game_lookup
    from core.sources.issues import gallery_counts

    database.update_setting(game_lookup.CATALOG_OPTIONAL_SETTING, "true")
    calls = []

    def read(data_dir, site, ids, roles):
        calls.append((site, ids))
        return {"a/game": [{"url": "https://img.itch.zone/a.png"}]}

    monkeypatch.setattr(catalog_packages, "gallery_references", read)
    assert gallery_counts([("itch", "a/game"), ("itch", "b/game")]) == {
        ("itch", "a/game"): 1
    }
    assert calls == [("itch", ["a/game", "b/game"])]


def test_added_screenshot_files_count_as_a_gallery_without_reading_folders(
    issues_catalog, monkeypatch
):
    from core import user_screenshots

    _f95_row(issues_catalog, screens=SIX_SCREENS)
    game_id = _ryuu_game_turned_off(issues_catalog)
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert "gallery" in row.benefits
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert user_screenshots.add_images(game_id, [("shot", png)]).added

    def no_folders(_game_id):
        raise AssertionError("a library pass must not read folders")

    monkeypatch.setattr(user_screenshots, "list_files", no_folders)
    [row] = _report(database.get_all_games()).suggestions[game_id]
    assert "gallery" not in row.benefits
