# SPDX-License-Identifier: GPL-3.0-or-later
import zipfile
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)


@pytest.fixture
def archive_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    # Keep the metadata worker from starting network work after the install.
    monkeypatch.setattr(Api, "_fetch_added_game_metadata", lambda *_args: None)
    api = Api()
    library = tmp_path / "library"
    library.mkdir()
    database.update_setting("library_folder", str(library))
    archive = tmp_path / "Game.zip"
    with zipfile.ZipFile(archive, "w") as game_zip:
        game_zip.writestr("Game.exe", b"game")
    return api, library, {"archive_path": str(archive), "title": "Game"}


@pytest.mark.parametrize("thread_site", ["", "f95", "lc"])
def test_archive_install_keeps_typed_site_pages(archive_install, thread_site):
    api, _library, options = archive_install
    dlsite = {
        "source": "dlsite",
        "id": "RJ01000000",
        "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000000.html",
    }
    links = [dlsite, "https://vndb.org/v17"]
    thread = ""
    if thread_site:
        host = "f95zone.to" if thread_site == "f95" else "lewdcorner.com"
        thread = f"https://{host}/threads/123/"
        links.append(thread)

    bookmarks = [
        {"label": "Devlog", "url": "https://creator.example/news?lang=en#update"}
    ]
    result = api.install_archive(
        {**options, "links": links, "personal_bookmarks": bookmarks}
    )

    assert result["success"] is True, result
    game = database.get_game(result["game_id"])
    assert game is not None
    assert Path(game["exe_path"]).is_file()
    assert game["f95_url"] == (thread if thread_site == "f95" else "")
    assert game["lc_url"] == (thread if thread_site == "lc" else "")
    assert (
        database.get_games_by_ids([result["game_id"]])[0]["personal_bookmarks"]
        == bookmarks
    )
    stored_links = database.get_game_links(result["game_id"])
    assert {(link["source"], link["id"]) for link in stored_links} == {
        ("dlsite", "RJ01000000"),
        ("vndb", "v17"),
    }


@pytest.mark.parametrize(
    ("fields", "error_code"),
    [
        ({"links": ["https://example.com/game"]}, "unknown_site"),
        (
            {
                "f95_url": "https://f95zone.to/threads/123/",
                "links": ["https://f95zone.to/threads/456/"],
            },
            "thread_conflict",
        ),
        (
            {
                "lc_url": "https://lewdcorner.com/threads/123/",
                "links": ["https://lewdcorner.com/threads/456/"],
            },
            "thread_conflict",
        ),
    ],
)
def test_archive_install_rejects_invalid_site_pages_before_extracting(
    archive_install, fields, error_code
):
    api, library, options = archive_install

    result = api.install_archive({**options, **fields})

    assert result["success"] is False, result
    assert result["error_code"] == error_code
    assert list(library.iterdir()) == []
    assert database.get_all_games() == []
    assert api.get_archive_install_status()["running"] is False


@pytest.mark.parametrize("site", ["f95", "lc", "vndb"])
def test_archive_install_checks_duplicates_for_typed_site_pages(archive_install, site):
    api, library, options = archive_install
    url = {
        "f95": "https://f95zone.to/threads/123/",
        "lc": "https://lewdcorner.com/threads/123/",
        "vndb": "https://vndb.org/v17",
    }[site]
    existing = api.add_game("Existing", "", links=[url], fetch_metadata=False)
    assert existing["success"] is True, existing

    result = api.install_archive({**options, "links": [url]})

    assert result["success"] is False, result
    assert result["error_code"] == "duplicate_url"
    assert result["game_id"] == existing["id"]
    assert list(library.iterdir()) == []


@pytest.mark.parametrize(
    ("field", "host"), [("f95_url", "f95zone.to"), ("lc_url", "lewdcorner.com")]
)
def test_archive_install_allows_a_different_thread_with_a_shared_link(
    archive_install, field, host
):
    api, library, options = archive_install
    site = f"https://{host}/threads/"
    links = ["https://dev.itch.io/game-a"]
    existing = api.add_game(
        "Existing", "", links=[site + "100/", *links], fetch_metadata=False
    )
    assert existing["success"]
    options = {**options, "links": links}

    duplicate = api.install_archive(options)
    assert duplicate["error_code"] == "duplicate_url"
    assert duplicate["game_id"] == existing["id"]
    assert list(library.iterdir()) == []

    result = api.install_archive({**options, field: site + "200/"})
    assert result["success"], result
    assert result["game_id"] != existing["id"]
    game = database.get_game(result["game_id"])
    assert game is not None and game[field] == site + "200/"
    assert Path(game["exe_path"]).is_file()
    assert database.get_game_links(result["game_id"]) == database.get_game_links(
        existing["id"]
    )
