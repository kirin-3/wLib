# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for portable manual game details, migrations, validation, and separation."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)


@pytest.fixture
def api(tmp_path, monkeypatch):
    db_file = tmp_path / "manual-details.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    inst = Api()
    inst._fetch_added_game_metadata = lambda *a, **k: (
        inst._metadata_pending.discard(a[0]) if a else None
    )
    return inst


def test_manual_detail_migrations_are_rerunnable_and_preserve_values(
    tmp_path, monkeypatch
):
    db_file = tmp_path / "upgrade.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))

    # Build a minimal pre-upgrade games table missing the new manual columns.
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """CREATE TABLE games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            exe_path TEXT NOT NULL,
            f95_url TEXT,
            version TEXT,
            cover_image_path TEXT,
            developer TEXT,
            progress TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO games (title, exe_path, developer) VALUES ('Legacy', '', 'Studio A')"
    )
    conn.commit()
    conn.close()

    database.init_db()
    games = database.get_all_games()
    assert len(games) == 1
    assert games[0]["publisher"] == ""
    assert games[0]["release_date"] == ""
    assert games[0]["translation_status"] == ""
    assert games[0]["development_status"] == ""
    assert games[0]["user_screenshots"] == []

    game_id = int(str(games[0]["id"]))
    database.update_game(
        game_id,
        {
            "publisher": "Indie Pub",
            "release_date": "2024-02-29",
            "translation_status": "fan",
            "development_status": "ongoing",
            "user_screenshots": ["https://cdn.example.com/shot1.png"],
        },
    )

    # Rerunning init_db() must succeed and preserve all stored manual values.
    database.init_db()
    after = database.get_all_games()[0]
    assert after["publisher"] == "Indie Pub"
    assert after["release_date"] == "2024-02-29"
    assert after["translation_status"] == "fan"
    assert after["development_status"] == "ongoing"
    assert after["user_screenshots"] == ["https://cdn.example.com/shot1.png"]


def test_release_date_validation_rejects_impossible_dates_before_writing(api):
    created = api.add_game(title="Date Check", exe_path="")
    assert created["success"] is True
    gid = created["id"]

    # Valid leap year date saves cleanly.
    ok = api.update_game(gid, {"release_date": "2024-02-29", "publisher": "Valid Pub"})
    assert ok["success"] is True

    # Invalid dates fail with invalid_release_date and do NOT mutate sibling fields.
    for bad_date in (
        "2023-02-29",
        "2024-02-30",
        "2024-04-31",
        "2024-13-01",
        "2024-00-10",
        "2024/02/29",
        "tomorrow",
        12345,
    ):
        res = api.update_game(
            gid, {"release_date": bad_date, "publisher": "Should Not Write"}
        )
        assert res["success"] is False, bad_date
        assert res["error_code"] == "invalid_release_date", bad_date

    saved = next(g for g in api.get_games() if g["id"] == gid)
    assert saved["release_date"] == "2024-02-29"
    assert saved["publisher"] == "Valid Pub"

    # Empty string clears the date.
    assert api.update_game(gid, {"release_date": ""})["success"] is True
    saved_cleared = next(g for g in api.get_games() if g["id"] == gid)
    assert saved_cleared["release_date"] == ""


def test_user_screenshots_validation_isolation_and_network_policy(api):
    created = api.add_game(
        title="Gallery Game",
        exe_path="",
        f95_url="https://f95zone.to/threads/gallery.4242/",
    )
    assert created["success"] is True
    gid = created["id"]

    # Reject non-web / malformed references atomically before any write.
    for bad in (
        ["file:///etc/passwd"],
        ["javascript:alert(1)"],
        ["data:image/png;base64,AA=="],
        ["/home/user/screen.png"],
        ["https://[invalid/shot.png"],
        "https://cdn.example.com/ok.png\nftp://example.com/bad.png",
        123,
    ):
        res = api.update_game(
            gid, {"user_screenshots": bad, "publisher": "Should Not Write"}
        )
        assert res["success"] is False, bad
        assert res["error_code"] == "invalid_user_screenshots", bad

    saved = next(g for g in api.get_games() if g["id"] == gid)
    assert saved["publisher"] == ""
    assert saved["user_screenshots"] == []

    # Save valid web references (deduplicated) alongside distinct source screenshots.
    ok = api.update_game(
        gid,
        {
            "user_screenshots": (
                "https://cdn.example.com/user1.png\n"
                "https://cdn.example.com/user1.png\n"
                "https://attachments.f95zone.to/2026/01/f95shot.jpg"
            )
        },
    )
    assert ok["success"] is True

    with database.get_connection() as conn:
        conn.execute(
            "UPDATE games SET screenshots = ? WHERE id = ?",
            (json.dumps(["https://attachments.f95zone.to/2026/01/source.jpg"]), gid),
        )
        conn.commit()

    # Unlinking the F95 thread clears source screenshots but preserves user_screenshots.
    assert api.update_game(gid, {"f95_url": ""})["success"] is True
    after_unlink = next(g for g in api.get_games() if g["id"] == gid)
    assert after_unlink["screenshots"] == []
    assert after_unlink["user_screenshots"] == [
        "https://cdn.example.com/user1.png",
        "https://attachments.f95zone.to/2026/01/f95shot.jpg",
    ]

    # Disabling F95 in sources_off hides F95-hosted screenshot refs while keeping general web refs.
    assert api.save_settings({"sources_off": ["f95"]})["success"] is True
    shots = api.get_game_screenshots(gid)
    assert shots["success"] is True
    assert [{"thumb": x["thumb"], "full": x["full"]} for x in shots["screenshots"]] == [
        {
            "thumb": "https://cdn.example.com/user1.png",
            "full": "https://cdn.example.com/user1.png",
        }
    ]


def test_manual_status_and_personal_ratings_stay_separate_from_provider_fields(api):
    created = api.add_game(
        title="Distinct Facts",
        exe_path="",
        rating="4.2/5 (120)",
    )
    assert created["success"] is True
    gid = created["id"]

    assert (
        api.update_game(
            gid,
            {
                "development_status": "completed",
                "translation_status": "official",
                "rating_graphics": 5,
                "rating_story": 4,
                "rating_fappability": 3,
                "rating_gameplay": 4,
            },
        )["success"]
        is True
    )

    game = next(g for g in api.get_games() if g["id"] == gid)
    assert game["development_status"] == "completed"
    assert game["translation_status"] == "official"
    # Setting manual development_status must never forge thread flags or alter play_status.
    assert game["thread_completed"] == 0
    assert game["thread_onhold"] is None
    assert game["thread_abandoned"] is None
    assert game["play_status"] == "Not Started"
    # Personal category ratings remain distinct from stored site rating.
    assert game["rating"] == "4.2/5 (120)"
    assert game["rating_graphics"] == 5.0
    assert game["rating_story"] == 4.0
    assert game["rating_fappability"] == 3.0
    assert game["rating_gameplay"] == 4.0

    bad_dev = api.update_game(gid, {"development_status": "finished"})
    assert bad_dev["success"] is False
    assert bad_dev["error_code"] == "invalid_development_status"

    bad_tr = api.update_game(gid, {"translation_status": "pirated"})
    assert bad_tr["success"] is False
    assert bad_tr["error_code"] == "invalid_translation_status"


def test_manual_entry_preserves_id_notes_ownership_and_collections_through_file_setup_archive_install_and_link_attach(
    api, tmp_path
):
    import zipfile

    from core.archive_install import install_archive

    api.create_collection("RPG")
    api.create_collection("Indie")

    def seed_manual(title: str, ownership: str, notes: str) -> tuple[int, str]:
        created = api.add_game(title=title, exe_path="", ownership=ownership)
        assert created["success"] is True
        gid = int(str(created["id"]))
        assert api.set_game_collections(gid, ["RPG", "Indie"])["success"] is True
        assert (
            api.update_game(
                gid,
                {
                    "progress": notes,
                    "publisher": "Solo Pub",
                    "release_date": "2024-02-29",
                    "translation_status": "official",
                    "development_status": "ongoing",
                    "user_screenshots": ["https://cdn.example.com/keep.png"],
                },
            )["success"]
            is True
        )
        row = next(g for g in api.get_games() if g["id"] == gid)
        return gid, str(row["sync_uid"])

    # 1. File setup transition on an Owned title-only entry.
    file_gid, file_uid = seed_manual("File Setup Game", "owned", "My file setup notes")
    exe_file = tmp_path / "game-dir" / "play.sh"
    exe_file.parent.mkdir(parents=True)
    exe_file.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    exe_file.chmod(0o755)
    assert api.update_game(file_gid, {"exe_path": str(exe_file)})["success"] is True

    after_file = [g for g in api.get_games() if g["title"] == "File Setup Game"]
    assert len(after_file) == 1
    assert after_file[0]["id"] == file_gid
    assert after_file[0]["sync_uid"] == file_uid
    assert after_file[0]["exe_path"] == str(exe_file)
    assert after_file[0]["ownership"] == "owned"
    assert after_file[0]["progress"] == "My file setup notes"
    assert after_file[0]["collections"] == ["RPG", "Indie"]
    assert after_file[0]["publisher"] == "Solo Pub"
    assert after_file[0]["user_screenshots"] == ["https://cdn.example.com/keep.png"]

    # 2. Archive installation transition on an Owned title-only entry.
    arch_gid, arch_uid = seed_manual(
        "Archive Setup Game", "owned", "My archive setup notes"
    )
    archive_path = tmp_path / "ArchiveSetup-1.0.zip"
    with zipfile.ZipFile(archive_path, "w") as zf:
        zf.writestr("ArchiveSetup/Game.exe", b"MZ-dummy-exe")
    library_root = tmp_path / "library"
    library_root.mkdir()
    installed = install_archive(
        str(archive_path),
        library_folder=str(library_root),
        pattern="{title}",
        game_id=arch_gid,
        title="Archive Setup Game",
        version="1.0",
    )
    assert installed["success"] is True
    assert installed["game_id"] == arch_gid

    after_arch = [g for g in api.get_games() if g["title"] == "Archive Setup Game"]
    assert len(after_arch) == 1
    assert after_arch[0]["id"] == arch_gid
    assert after_arch[0]["sync_uid"] == arch_uid
    assert after_arch[0]["exe_path"] != ""
    assert after_arch[0]["ownership"] == "owned"
    assert after_arch[0]["progress"] == "My archive setup notes"
    assert after_arch[0]["collections"] == ["RPG", "Indie"]
    assert after_arch[0]["publisher"] == "Solo Pub"
    assert after_arch[0]["user_screenshots"] == ["https://cdn.example.com/keep.png"]

    # 3. Explicit link attachment transition (both via update_game and add_game attach).
    link_gid, link_uid = seed_manual("Link Attach Game", "owned", "My link notes")
    dlsite_url = "https://www.dlsite.com/maniax/work/=/product_id/RJ998877.html"
    assert api.update_game(link_gid, {"links": [dlsite_url]})["success"] is True

    # Adding an F95 thread that shares the exact DLsite work ID attaches to the same row.
    attach_res = api.add_game(
        title="Different Thread Title",
        exe_path="",
        f95_url="https://f95zone.to/threads/link-attach.778899/",
        links=[{"source": "dlsite", "id": "RJ998877", "url": dlsite_url}],
        fetch_metadata=False,
    )
    assert attach_res["success"] is True
    assert attach_res["attached"] is True
    assert attach_res["id"] == link_gid

    after_link = [g for g in api.get_games() if g["id"] == link_gid]
    assert len(after_link) == 1
    assert len(api.get_games()) == 3
    assert after_link[0]["sync_uid"] == link_uid
    assert after_link[0]["ownership"] == "owned"
    assert after_link[0]["progress"] == "My link notes"
    assert after_link[0]["collections"] == ["RPG", "Indie"]
    assert after_link[0]["publisher"] == "Solo Pub"
    assert after_link[0]["user_screenshots"] == ["https://cdn.example.com/keep.png"]
    assert after_link[0]["f95_url"] == "https://f95zone.to/threads/link-attach.778899/"
    assert any(
        link["source"] == "dlsite" and link["id"] == "RJ998877"
        for link in after_link[0]["links"]
    )


def test_gallery_applies_disabled_sites_to_manual_references(api):
    gid = api.add_game(title="Manual gallery", exe_path="")["id"]
    hosts = {
        "f95": "cdn.f95zone.to",
        "lc": "images.lewdcorner.com",
        "dlsite": "img.dlsite.jp",
        "steam": "shared.fastly.steamstatic.com",
        "vndb": "t.vndb.org",
        "itch": "img.itch.zone",
        "animesharing": "www.anime-sharing.com",
        "ryuugames": "www.ryuugames.com",
    }
    other = "https://notf95zone.to/example.png"
    urls = [f"https://{host}/image.png" for host in hosts.values()] + [other]
    assert api.update_game(gid, {"user_screenshots": urls})["success"]
    assert api.save_settings({"sources_off": list(hosts)})["success"]
    assert [
        {"thumb": x["thumb"], "full": x["full"]}
        for x in api.get_game_screenshots(gid)["screenshots"]
    ] == [{"thumb": other, "full": other}]
    assert database.get_all_games()[0]["user_screenshots"] == urls
    assert api.save_settings({"sources_off": []})["success"]
    assert urls[3] in [
        entry["full"] for entry in api.get_game_screenshots(gid)["screenshots"]
    ]


def test_manual_limits_reject_the_whole_edit_instead_of_truncating(api):
    gid = api.add_game(title="Limits", exe_path="")["id"]
    urls = [f"https://example.com/{n}.png" for n in range(50)]
    for field, value in [
        ("publisher", "a" * 201),
        ("user_screenshots", [*urls, "file:///invalid"]),
        ("user_screenshots", [*urls, "https://example.com/extra.png"]),
        ("user_screenshots", ["https://example.com/a\\bad.png"]),
    ]:
        response = api.update_game(gid, {field: value, "developer": "Do not save"})
        assert response.get("error_code") == f"invalid_{field}", field
        assert not database.get_game(gid)["developer"]
    assert api.update_game(gid, {"user_screenshots": [*urls, urls[0]]})["success"]
    assert database.get_all_games()[0]["user_screenshots"] == urls
