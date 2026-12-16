# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for personal bookmark validation, manual link boundary and isolation."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.personal_bookmarks import (
    PersonalBookmarkError,
    bookmark_dedup_key,
    classify_manual_link_url,
    decode_personal_bookmarks,
    validate_personal_bookmarks,
    validate_web_url,
)


def _new_api() -> Api:
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


class TestManualLinkBoundary:
    @pytest.mark.parametrize(
        "url",
        [
            "https://user:pass@example.com/game",
            "https://user@example.com/game",
            "https://:@example.com/game",
            "https://user:pass@f95zone.to/threads/123/",
            "https://user:pass@lewdcorner.com/threads/123/",
            "https://user:pass@vndb.org/v17",
            "https://user:pass@www.dlsite.com/maniax/work/=/product_id/RJ01000000.html",
        ],
    )
    def test_rejects_embedded_credentials_without_bookmark_fallback(self, url: str):
        api = _new_api()
        result = api.classify_manual_link(url)
        assert result["success"] is False
        assert result["kind"] == "invalid"
        assert result["error_code"] == "invalid_site_url"
        assert "username or password" in str(result["error"]).lower()

        added = api.add_game("Cred Test", "", links=[url], fetch_metadata=False)
        assert added["success"] is False
        assert added["error_code"] == "invalid_site_url"
        assert "bookmark_candidate" not in added

    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            "not a url",
            "example.com/game",
            "https://",
            "https:///path",
            "https://[::1]suffix/page",
            "https://ex|ample.com/game",
            "https://%76ndb.org/v1",
            "https://example.com/game\n",
            "https://:8080/path",
            "https://example.com:99999/game",
            "https://example.com:bad/game",
            "https://example.com/has space",
            "https://example.com/line\nbreak",
            "https://example.com/ctrl\x00char",
            r"https://example.com/back\slash",
            "https://..example.com/game",
            "https://.example.com/game",
            "https://example.com/" + ("a" * 2040),
        ],
    )
    def test_rejects_invalid_addresses_without_bookmark_fallback(self, url: str):
        api = _new_api()
        result = api.classify_manual_link(url)
        assert result["success"] is False
        assert result["kind"] == "invalid"
        assert result["error_code"] == "invalid_site_url"

    @pytest.mark.parametrize(
        "url",
        [
            "javascript:alert(1)",
            "file:///tmp/game.html",
            "ftp://example.com/game.zip",
            "data:text/html,<h1>hi</h1>",
            "mailto:dev@example.com",
            "steam://run/12345",
        ],
    )
    def test_rejects_non_web_schemes_without_bookmark_fallback(self, url: str):
        api = _new_api()
        result = api.classify_manual_link(url)
        assert result["success"] is False
        assert result["kind"] == "invalid"
        assert result["error_code"] == "invalid_site_url"
        assert "http://" in str(result["error"])

        added = api.add_game("Scheme Test", "", links=[url], fetch_metadata=False)
        assert added["success"] is False
        assert added["error_code"] == "invalid_site_url"
        assert "bookmark_candidate" not in added

    def test_mixed_case_web_schemes_normalize_cleanly(self):
        api = _new_api()

        # Unknown host with mixed-case HTTP and uppercase host + default port
        http_unknown = api.classify_manual_link(
            "HtTp://Example.COM:80/Devlog?page=2#chapter-3"
        )
        assert http_unknown["success"] is True
        assert http_unknown["kind"] == "unknown_host"
        assert http_unknown["url"] == "http://example.com/Devlog?page=2#chapter-3"
        assert http_unknown["host"] == "example.com"

        # Known work site with mixed-case HTTPS
        https_known = api.classify_manual_link("HtTpS://VNDB.ORG/v17")
        assert https_known["success"] is True
        assert https_known["kind"] == "store_link"
        assert https_known["site"] == "vndb"
        assert https_known["id"] == "v17"

        # Known thread site with mixed-case HTTP
        f95_mixed = api.classify_manual_link("HTTP://F95ZONE.TO/threads/game.42/")
        assert f95_mixed["success"] is True
        assert f95_mixed["kind"] == "thread"
        assert f95_mixed["site"] == "f95"
        assert f95_mixed["id"] == "42"

    @pytest.mark.parametrize(
        ("url", "expected_site"),
        [
            ("https://f95zone.to/threads/not-a-number/", "f95"),
            ("https://f95zone.to/forums/games.2/", "f95"),
            ("https://lewdcorner.com/threads/bad-thread/", "lc"),
            ("https://lewdcorner.com/members/1/", "lc"),
            ("https://www.dlsite.com/maniax/work/=/product_id/BAD.html", "dlsite"),
            (
                "https://www.dlsite.com/maniax/circle/profile/=/maker_id/RG12345.html",
                "dlsite",
            ),
            ("https://store.steampowered.com/app/notanumber/", "steam"),
            ("https://store.steampowered.com/developer/example", "steam"),
            ("https://creator.itch.io/", "itch"),
            ("https://www.itch.io/games", "itch"),
            ("https://itch.io/games/free", "itch"),
            ("https://www.dmm.co.jp/search/?q=game", "fanza"),
            ("https://vndb.org/vnotanumber", "vndb"),
            ("https://vndb.org/r1234", "vndb"),
            ("https://www.ryuugames.com/?p=abc", "ryuugames"),
            ("https://www.ryuugames.com/unknown-slug-page/", "ryuugames"),
            ("https://www.anime-sharing.com/threads/not-a-number/", "animesharing"),
            ("https://www.anime-sharing.com/forums/hentai-games.38/", "animesharing"),
            ("https://www.patreon.com/user", "patreon"),
            ("https://www.patreon.com/", "patreon"),
            ("https://subscribestar.adult/", "subscribestar"),
            ("https://gumroad.com/l", "gumroad"),
        ],
    )
    def test_rejects_malformed_known_pages_without_bookmark_fallback(
        self, url: str, expected_site: str
    ):
        api = _new_api()
        result = api.classify_manual_link(url)
        assert result["success"] is False
        assert result["kind"] == "malformed_known_site"
        assert result["site"] == expected_site
        assert result["error_code"] == "malformed_known_site"

        added = api.add_game("Malformed Known", "", links=[url], fetch_metadata=False)
        assert added["success"] is False
        assert added["error_code"] == "malformed_known_site"
        assert "bookmark_candidate" not in added

    @pytest.mark.parametrize(
        ("url", "expected_source", "expected_id"),
        [
            ("https://www.patreon.com/Creator", "patreon", "creator"),
            ("https://www.patreon.com/user?u=555", "patreon", "u:555"),
            ("https://subscribestar.adult/creator", "subscribestar", "creator"),
            ("https://creator.gumroad.com/l/game", "gumroad", "creator"),
            ("https://creator.itch.io/my-game", "itch", "creator/my-game"),
            (
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html",
                "dlsite",
                "RJ01000000",
            ),
            (
                "https://www.anime-sharing.com/threads/game.2144998/",
                "animesharing",
                "2144998",
            ),
        ],
    )
    def test_parses_known_work_and_creator_pages(
        self, url: str, expected_source: str, expected_id: str
    ):
        api = _new_api()
        result = api.classify_manual_link(url)
        assert result["success"] is True
        assert result["kind"] == "store_link"
        assert result["site"] == expected_source
        assert result["id"] == expected_id

    def test_unknown_host_returns_confirmation_candidate_and_never_saves_automatically(
        self,
    ):
        api = _new_api()
        url = "https://IndieDev.Example/games/alpha?ref=home#changelog"
        classified = api.classify_manual_link(url)
        assert classified["success"] is True
        assert classified["kind"] == "unknown_host"
        assert (
            classified["url"]
            == "https://indiedev.example/games/alpha?ref=home#changelog"
        )
        assert classified["host"] == "indiedev.example"

        # Submitting an unknown host in `links` fails with unknown_site and saves nothing.
        added = api.add_game("Unknown Host", "", links=[url], fetch_metadata=False)
        assert added["success"] is False
        assert added["error_code"] == "unknown_site"
        assert added["bookmark_candidate"] == {
            "url": "https://indiedev.example/games/alpha?ref=home#changelog",
            "host": "indiedev.example",
        }
        assert database.get_all_games() == []

    def test_lookalike_known_domain_treated_as_unknown_host(self):
        result = classify_manual_link_url(
            "https://dlsite.com.evil.example/product_id/RJ123.html"
        )
        assert result["kind"] == "unknown_host"
        assert result["host"] == "dlsite.com.evil.example"

    def test_open_in_browser_revalidates_credentials_and_control_chars(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        api = _new_api()
        opener = MagicMock(return_value={"success": True})
        monkeypatch.setattr(api, "_open_with_system_handler", opener)

        for bad in (
            "https://user:pass@example.com/game",
            "https://user@example.com/game",
            "https://example.com/a\nb",
            "https://example.com/game\r",
            "https://[::1]suffix/page",
            "https://example.com:99999/game",
            "ftp://example.com/game",
            "javascript:alert(1)",
        ):
            res = api.open_in_browser(bad)
            assert res["success"] is False
        opener.assert_not_called()

        ok = api.open_in_browser("https://Example.COM/page?x=1#section")
        assert ok["success"] is True
        opener.assert_called_once_with(
            "https://example.com/page?x=1#section", "No browser opener found"
        )


class TestBookmarkValidationHelpers:
    def test_deduplication_preserves_order_fragments_and_distinct_schemes(self):
        validated = validate_personal_bookmarks(
            [
                {"label": "Root", "url": "https://Example.COM"},
                {"label": "Root dup", "url": "https://example.com/"},
                {"label": "HTTP root", "url": "http://example.com:80/"},
                {"label": "Ch 1", "url": "https://example.com/log#ch1"},
                {"label": "Ch 2", "url": "https://example.com/log#ch2"},
                {"label": "Ch 1 dup", "url": "HTTPS://example.com:443/log#ch1"},
            ]
        )
        assert validated == [
            {"label": "Root", "url": "https://example.com"},
            {"label": "HTTP root", "url": "http://example.com/"},
            {"label": "Ch 1", "url": "https://example.com/log#ch1"},
            {"label": "Ch 2", "url": "https://example.com/log#ch2"},
        ]
        assert bookmark_dedup_key("https://example.com") == bookmark_dedup_key(
            "https://EXAMPLE.COM:443/"
        )

    def test_validate_web_url_rejects_control_chars_and_credentials(self):
        with pytest.raises(PersonalBookmarkError):
            validate_web_url("https://u:p@example.com/x")
        with pytest.raises(PersonalBookmarkError):
            validate_web_url("https://example.com/x\t1")

    def test_decode_personal_bookmarks_keeps_previously_unknown_hosts_and_drops_unsafe(
        self,
    ):
        decoded = decode_personal_bookmarks(
            [
                {
                    "label": "Saved before DLsite support",
                    "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html#info",
                },
                {"label": "Bad", "url": "javascript:alert(1)"},
                {"label": "Creds", "url": "https://user:pass@example.com/"},
                {"label": "Indie", "url": "https://indie.example/blog#notes"},
            ]
        )
        assert decoded == [
            {
                "label": "Saved before DLsite support",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html#info",
            },
            {"label": "Indie", "url": "https://indie.example/blog#notes"},
        ]


class TestBookmarkPersistenceAndBackup:
    def test_lc_partner_attach_checks_combined_bookmarks_before_installing(
        self, monkeypatch
    ):
        api = _new_api()
        monkeypatch.setattr("core.game_lookup.f95_for_lc", lambda _: "101")
        monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
        bookmarks = [
            {"label": str(i), "url": f"https://example.org/{i}"} for i in range(50)
        ]
        game_id = database.add_game(
            "Partner",
            "",
            "https://f95zone.to/threads/101/",
            personal_bookmarks=bookmarks,
        )
        assert game_id is not None
        lc = "https://lewdcorner.com/threads/21/"
        result = api.add_game(
            "Partner",
            "game.exe",
            lc_url=lc,
            personal_bookmarks=[{"url": "https://example.org/extra"}],
        )
        assert not result["success"]
        game = database.get_games_by_ids([game_id])[0]
        assert not game["lc_url"]
        assert not game["exe_path"]
        assert game["personal_bookmarks"] == bookmarks
        assert result["error_code"] == "invalid_personal_bookmarks"

        # The same URL does not count twice and the original label wins.
        result = api.add_game(
            "Partner",
            "game.exe",
            lc_url=lc,
            personal_bookmarks=[{"url": "https://example.org/1"}],
        )
        assert result["success"] and result["attached_lc"]
        assert (
            database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == bookmarks
        )

    def test_migration_is_idempotent_when_run_twice(self, tmp_path, monkeypatch):
        db_file = tmp_path / "migrate_twice.db"
        monkeypatch.setattr(database, "DB_PATH", str(db_file))
        database.init_db()
        game_id = database.add_game(
            "Indie Game",
            "",
            personal_bookmarks=[
                {"label": "Devlog", "url": "https://indie.example/log#v2"}
            ],
        )
        assert game_id is not None

        # Running init_db() again must be safe and preserve stored bookmarks.
        database.init_db()
        stored = database.get_games_by_ids([game_id])[0]
        assert stored["personal_bookmarks"] == [
            {"label": "Devlog", "url": "https://indie.example/log#v2"}
        ]

    def test_persists_ordered_pairs_deduplicates_and_deletes(self):
        api = _new_api()
        made = api.add_game(
            "Ordered Bookmarks",
            "",
            personal_bookmarks=[
                {"label": "Homepage", "url": "https://Creator.Example/game"},
                {"label": "Duplicate", "url": "HTTPS://creator.example:443/game"},
                {"label": "Changelog", "url": "https://creator.example/game#changes"},
                {"label": "", "url": "http://creator.example/game"},
            ],
            fetch_metadata=False,
        )
        assert made["success"] is True, made
        game_id = int(str(made["id"]))
        saved = api.get_games_by_ids([game_id])["games"][0]
        assert saved["personal_bookmarks"] == [
            {"label": "Homepage", "url": "https://creator.example/game"},
            {"label": "Changelog", "url": "https://creator.example/game#changes"},
            {"label": "", "url": "http://creator.example/game"},
        ]
        # Bookmarks never enter game_links.
        assert database.get_game_links(game_id) == []

        # Edit order and labels.
        edited = api.update_game(
            game_id,
            {
                "personal_bookmarks": [
                    {
                        "label": "Release Notes",
                        "url": "https://creator.example/game#changes",
                    },
                    {"label": "Site", "url": "https://creator.example/game"},
                ]
            },
        )
        assert edited["success"] is True
        after_edit = api.get_games_by_ids([game_id])["games"][0]
        assert after_edit["personal_bookmarks"] == [
            {
                "label": "Release Notes",
                "url": "https://creator.example/game#changes",
            },
            {"label": "Site", "url": "https://creator.example/game"},
        ]

        # Explicit empty list deletes all bookmarks.
        cleared = api.update_game(game_id, {"personal_bookmarks": []})
        assert cleared["success"] is True
        after_clear = api.get_games_by_ids([game_id])["games"][0]
        assert after_clear["personal_bookmarks"] == []

    def test_partial_import_without_metadata_preserves_bookmarks(self):
        from core.library_backup import (
            SECTION_USER_STATE,
            apply_library_backup,
            build_library_backup,
        )

        database.init_db()
        game_id = database.add_game(
            "Partial Backup Game",
            "",
            personal_bookmarks=[
                {"label": "Blog", "url": "https://blog.example/game#entry"}
            ],
        )
        assert game_id is not None
        backup = build_library_backup({"sections": [SECTION_USER_STATE]})
        backup["games"][0]["user_state"]["progress"] = "Updated note"
        # Simulate backup without metadata bookmarks section selected.
        backup["games"][0]["metadata"]["personal_bookmarks"] = []

        result = apply_library_backup(backup, {"sections": [SECTION_USER_STATE]})
        assert result["updated"] == 1
        stored = database.get_games_by_ids([game_id])[0]
        assert stored["progress"] == "Updated note"
        assert stored["personal_bookmarks"] == [
            {"label": "Blog", "url": "https://blog.example/game#entry"}
        ]

    def test_same_creator_bookmark_on_two_games_stays_separate_in_db_and_backup(
        self, tmp_path, monkeypatch
    ):
        from core.library_backup import (
            SECTION_METADATA,
            SECTION_USER_STATE,
            apply_library_backup,
            build_library_backup,
        )

        shared_bookmark = [
            {"label": "Creator Hub", "url": "https://indie-studio.example/hub#games"}
        ]
        api = _new_api()
        first = api.add_game(
            "Game Alpha",
            "",
            developer="Studio Indie",
            personal_bookmarks=shared_bookmark,
            fetch_metadata=False,
        )
        second = api.add_game(
            "Game Beta",
            "",
            developer="Studio Indie",
            personal_bookmarks=shared_bookmark,
            fetch_metadata=False,
        )
        assert first["success"] is True and second["success"] is True
        assert first["id"] != second["id"]

        # Same-title games sharing a developer bookmark also stay separate.
        twin = api.add_game(
            "Game Alpha",
            "",
            developer="Studio Indie",
            personal_bookmarks=shared_bookmark,
            fetch_metadata=False,
        )
        assert twin["success"] is True
        assert twin["id"] not in (first["id"], second["id"])

        backup = build_library_backup(
            {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
        )
        assert len(backup["games"]) == 3

        # Restore into a fresh DB: all 3 games remain distinct with their shared bookmark.
        monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "restored.db"))
        database.init_db()
        applied = apply_library_backup(
            backup, {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
        )
        assert applied["created"] == 3
        restored = database.get_all_games()
        assert len(restored) == 3
        for game in restored:
            assert game["personal_bookmarks"] == shared_bookmark
            assert game["links"] == []


class TestBookmarkRestoreAndSync:
    def test_restore_validates_entries_and_preserves_labels_and_fragments(
        self, tmp_path, monkeypatch
    ):
        from core.library_backup import (
            SECTION_METADATA,
            apply_library_backup,
            build_library_backup,
        )

        database.init_db()
        game_id = database.add_game("Restore Validation", "")
        assert game_id is not None
        backup = build_library_backup({"sections": [SECTION_METADATA]})
        backup["games"][0]["metadata"]["personal_bookmarks"] = [
            {
                "label": "Devlog & Patch Notes",
                "url": "HTTPS://Creator.Example:443/log?v=2#section-4",
            },
            {"label": "Bad JS", "url": "javascript:alert(1)"},
            {"label": "Bad File", "url": "file:///etc/passwd"},
            {"label": "Creds", "url": "https://user:pass@creator.example/private"},
            {"label": "Ctrl", "url": "https://creator.example/a\nb"},
            "not-a-dict",
            {
                "label": "Duplicate",
                "url": "https://creator.example/log?v=2#section-4",
            },
            {"label": "FAQ", "url": "http://creator.example:80/faq#q2"},
        ]

        monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "restore_valid.db"))
        database.init_db()
        applied = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
        assert applied["created"] == 1
        restored = database.get_all_games()[0]
        assert restored["personal_bookmarks"] == [
            {
                "label": "Devlog & Patch Notes",
                "url": "https://creator.example/log?v=2#section-4",
            },
            {"label": "FAQ", "url": "http://creator.example/faq#q2"},
        ]
        assert restored["links"] == []

    def test_previously_unknown_host_remains_bookmark_and_gains_no_provider_permissions(
        self, tmp_path, monkeypatch
    ):
        from core.library_backup import (
            SECTION_METADATA,
            apply_library_backup,
            build_library_backup,
        )
        from core.sources.identity import game_identities, has_check_source

        database.init_db()
        game_id = database.add_game("Future Provider Host", "")
        assert game_id is not None
        backup = build_library_backup({"sections": [SECTION_METADATA]})
        # Simulate bookmarks saved before a later version recognized these hosts.
        learned_host_bookmarks = [
            {
                "label": "Old DLsite bookmark",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html#reviews",
            },
            {"label": "Old VNDB bookmark", "url": "https://vndb.org/v17#main"},
            {
                "label": "Old AS bookmark",
                "url": "https://www.anime-sharing.com/threads/2144998/#post-1",
            },
            {
                "label": "Old F95 bookmark",
                "url": "https://f95zone.to/threads/555/#top",
            },
        ]
        backup["games"][0]["metadata"]["personal_bookmarks"] = learned_host_bookmarks

        monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "learned_host.db"))
        database.init_db()
        applied = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
        assert applied["created"] == 1
        restored = database.get_all_games()[0]
        assert restored["personal_bookmarks"] == learned_host_bookmarks
        assert restored["links"] == []
        assert restored["f95_url"] == ""
        assert restored["lc_url"] == ""
        assert game_identities(restored) == []
        assert has_check_source(restored) is False

    def test_omitted_list_preserves_bookmarks_while_explicit_empty_deletes_in_overwrite(
        self,
    ):
        from core.library_backup import (
            SECTION_METADATA,
            apply_library_backup,
            build_library_backup,
        )

        database.init_db()
        original = [
            {"label": "Main", "url": "https://one.example/page#a"},
            {"label": "Mirror", "url": "https://two.example/page#b"},
        ]
        game_id = database.add_game(
            "Omitted vs Explicit", "", personal_bookmarks=original
        )
        assert game_id is not None

        # 1. Legacy backup omitting personal_bookmarks preserves existing bookmarks.
        legacy_backup = build_library_backup({"sections": [SECTION_METADATA]})
        del legacy_backup["games"][0]["metadata"]["personal_bookmarks"]
        legacy_backup["games"][0]["metadata"]["developer"] = "Legacy Dev"
        res_legacy = apply_library_backup(
            legacy_backup, {"sections": [SECTION_METADATA], "merge_mode": "overwrite"}
        )
        assert res_legacy["updated"] == 1
        after_legacy = database.get_games_by_ids([game_id])[0]
        assert after_legacy["developer"] == "Legacy Dev"
        assert after_legacy["personal_bookmarks"] == original

        # 2. Explicit null value also preserves existing bookmarks.
        null_backup = build_library_backup({"sections": [SECTION_METADATA]})
        null_backup["games"][0]["metadata"]["personal_bookmarks"] = None
        res_null = apply_library_backup(
            null_backup, {"sections": [SECTION_METADATA], "merge_mode": "overwrite"}
        )
        assert res_null["updated"] == 1
        assert database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == original

        # A nonempty list containing only rejected entries is not a deletion.
        null_backup["games"][0]["metadata"]["personal_bookmarks"] = [
            {"url": "file:///bad"}
        ]
        apply_library_backup(
            null_backup, {"sections": [SECTION_METADATA], "merge_mode": "overwrite"}
        )
        assert database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == original

        # 3. Explicit empty list in fill_missing mode preserves local bookmarks.
        empty_backup = build_library_backup({"sections": [SECTION_METADATA]})
        empty_backup["games"][0]["metadata"]["personal_bookmarks"] = []
        res_fill = apply_library_backup(
            empty_backup, {"sections": [SECTION_METADATA], "merge_mode": "fill_missing"}
        )
        assert res_fill["updated"] == 1
        assert database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == original

        # 4. Explicit empty list in overwrite mode intentionally deletes bookmarks.
        res_overwrite = apply_library_backup(
            empty_backup, {"sections": [SECTION_METADATA], "merge_mode": "overwrite"}
        )
        assert res_overwrite["updated"] == 1
        assert database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == []

    def test_library_sync_round_trip_preserves_labels_fragments_edits_and_deletions(
        self, tmp_path, monkeypatch
    ):
        from core.library_backup import apply_library_backup, build_sync_backup

        db_a = str(tmp_path / "sync_a.db")
        db_b = str(tmp_path / "sync_b.db")

        monkeypatch.setattr(database, "DB_PATH", db_a)
        database.init_db()
        assert "personal_bookmarks" in database.SYNC_GAME_COLUMNS
        game_id = database.add_game("Synced Indie", "")
        assert game_id is not None
        before_mod = database.get_setting("sync_local_modified_at") or ""
        initial_bookmarks = [
            {
                "label": "Author Blog",
                "url": "https://author.example/posts/v1?lang=en#download-info",
            },
            {"label": "Wiki Guide", "url": "https://wiki.example/Game#endings"},
        ]
        database.update_game(game_id, {"personal_bookmarks": initial_bookmarks})
        after_mod = database.get_setting("sync_local_modified_at") or ""
        assert after_mod and after_mod >= before_mod

        uid = str(database.get_games_by_ids([game_id])[0]["sync_uid"])
        payload_1 = build_sync_backup("2026-12-16T10:00:00Z", "device-a")

        # Device B pulls Device A's bookmarks.
        monkeypatch.setattr(database, "DB_PATH", db_b)
        database.init_db()
        pull_b = apply_library_backup(
            payload_1, {"sections": ["metadata", "user_state"]}, sync=True
        )
        assert pull_b["created"] == 1
        b_game = database.get_all_games()[0]
        assert str(b_game["sync_uid"]) == uid
        assert b_game["personal_bookmarks"] == initial_bookmarks

        # Device B edits label and removes the second bookmark, then syncs back.
        edited_bookmarks = [
            {
                "label": "Release Notes (Updated)",
                "url": "https://author.example/posts/v1?lang=en#download-info",
            }
        ]
        database.update_game(
            int(str(b_game["id"])), {"personal_bookmarks": edited_bookmarks}
        )
        payload_2 = build_sync_backup("2026-12-16T11:00:00Z", "device-b")

        monkeypatch.setattr(database, "DB_PATH", db_a)
        pull_a = apply_library_backup(
            payload_2, {"sections": ["metadata", "user_state"]}, sync=True
        )
        assert pull_a["updated"] == 1
        assert (
            database.get_games_by_ids([game_id])[0]["personal_bookmarks"]
            == edited_bookmarks
        )

        # Older client sync omitting personal_bookmarks preserves Device A's bookmarks.
        legacy_sync = {
            **payload_2,
            "games": [
                {
                    **g,
                    "metadata": {
                        k: v
                        for k, v in g["metadata"].items()
                        if k != "personal_bookmarks"
                    },
                }
                for g in payload_2["games"]
            ],
        }
        pull_legacy = apply_library_backup(
            legacy_sync, {"sections": ["metadata", "user_state"]}, sync=True
        )
        assert pull_legacy["updated"] == 1
        assert (
            database.get_games_by_ids([game_id])[0]["personal_bookmarks"]
            == edited_bookmarks
        )

        # Device B explicitly clears bookmarks and syncs back to Device A.
        monkeypatch.setattr(database, "DB_PATH", db_b)
        database.update_game(int(str(b_game["id"])), {"personal_bookmarks": []})
        payload_3 = build_sync_backup("2026-12-16T12:00:00Z", "device-b")

        monkeypatch.setattr(database, "DB_PATH", db_a)
        pull_clear = apply_library_backup(
            payload_3, {"sections": ["metadata", "user_state"]}, sync=True
        )
        assert pull_clear["updated"] == 1
        assert database.get_games_by_ids([game_id])[0]["personal_bookmarks"] == []


class TestBookmarkIsolationAndZeroRequests:
    def test_bookmarks_excluded_from_provider_actions_and_duplicate_matching_while_title_matching_works(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from core.library_backup import _match_imported_game
        from core.sources.game_sources import sources_for_game
        from core.sources.identity import (
            game_identities,
            has_check_source,
            sources_in_use,
        )
        from core.update_downloads import download_sites

        def _forbid_network(*args: object, **kwargs: object) -> object:
            raise AssertionError(
                f"Unexpected automatic network call: {args!r} {kwargs!r}"
            )

        monkeypatch.setattr("urllib.request.urlopen", _forbid_network)

        api = _new_api()
        monkeypatch.setattr(api.scraper, "get_thread_metadata", _forbid_network)

        shared_bookmarks = [
            {"label": "Creator Page", "url": "https://creator.example/hub#games"},
            {
                "label": "Saved VNDB Bookmark",
                "url": "https://vndb.org/v17#main",
            },
        ]
        first = api.add_game(
            "Starlight Solo",
            "",
            developer="Solo Studio",
            personal_bookmarks=shared_bookmarks,
            fetch_metadata=False,
        )
        assert first["success"] is True, first
        game_id = int(str(first["id"]))
        game = api.get_games_by_ids([game_id])["games"][0]

        # 1. Bookmarks never grant provider identities, checks, sources or downloads.
        assert game_identities(game) == []
        assert sources_in_use(game) == []
        assert has_check_source(game) is False
        assert sources_for_game(game) == []
        assert (
            download_sites(game, lc_enabled=True, lc_plus=True, catalog_tier="") == []
        )
        sources_resp = api.get_game_sources(game_id)
        assert sources_resp["success"] is True
        assert sources_resp["sources"] == []

        # 2. Rendering, screenshot reads and update checks make zero network requests.
        assert len(api.get_games()) == 1
        shots = api.get_game_screenshots(game_id)
        assert shots["success"] is True
        assert shots["screenshots"] == []
        check_res = api.check_all_updates([game_id])
        assert check_res["success"] is True

        # 3. Bookmarks never drive duplicate matching: a second game with the same
        # bookmark (even one whose URL looks like a VNDB work) is not a duplicate.
        assert database.find_games_by_links([{"url": "https://vndb.org/v17"}]) == []
        second = api.add_game(
            "Starlight Sequel",
            "",
            developer="Solo Studio",
            links=["https://vndb.org/v17"],
            personal_bookmarks=shared_bookmarks,
            fetch_metadata=False,
        )
        assert second["success"] is True, second
        assert second["id"] != game_id

        # Two same-title games sharing a developer bookmark get no merge evidence
        # from the bookmark URL during backup matching.
        twin_id = database.add_game(
            "Starlight Solo",
            "",
            developer="Solo Studio",
            personal_bookmarks=shared_bookmarks,
        )
        assert twin_id is not None and twin_id != game_id
        match_result = _match_imported_game(
            {
                "metadata": {
                    "title": "Starlight Solo",
                    "developer": "Solo Studio",
                    "personal_bookmarks": shared_bookmarks,
                }
            },
            database.get_all_games(),
        )
        assert match_result["status"] == "ambiguous"

        # 4. Ordinary title matching remains available without contacting bookmarks.
        unique_game_id = database.add_game(
            "Unique Indie Adventure",
            "",
            developer="Solo Studio",
            personal_bookmarks=shared_bookmarks,
        )
        assert unique_game_id is not None
        title_match = _match_imported_game(
            {
                "metadata": {
                    "title": "Unique Indie Adventure",
                    "developer": "Solo Studio",
                }
            },
            database.get_all_games(),
        )
        assert title_match["status"] == "matched"
        assert title_match["local_id"] == unique_game_id
        assert title_match["match_type"] == "title_developer"
