# SPDX-License-Identifier: GPL-3.0-or-later
"""DLsite and Steam store facts in the app (enrich-store-provider-metadata):
provider readers over a catalog the current builder store wrote, and over an
older snapshot without the optional columns."""

import json
import sqlite3

import pytest

from core import database, source_choices
from core.game_lookup import (
    OBSERVATION_KEYS,
    catalog_listing_observations,
    source_catalog_values,
)

_SEEN = "2026-12-01T00:00:00Z"


def _steam_row(app_id: int, **extra: object) -> dict[str, object]:
    return {
        "app_id": app_id,
        "title": f"App {app_id}",
        "developers": ["Dev Studio"],
        "publishers": ["Big Publisher"],
        "released_at": "2020-09-17",
        "cover_url": None,
        "header_url": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg",
        "rating": 96.0,
        "review_count": 23975,
        "tag_ids": [],
        "descriptor_ids": [3],
        "url": f"https://store.steampowered.com/app/{app_id}/",
        **extra,
    }


@pytest.fixture
def store_catalog(tmp_path, monkeypatch):
    from catalog_server.store import CatalogStore

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    store = CatalogStore(str(tmp_path / "catalog.db"))
    store.upsert(
        "steam_apps",
        "app_id",
        [
            _steam_row(
                1145360,
                review_score=9,
                review_label="Overwhelmingly Positive",
                franchises=["Hades"],
                asset_revision="1736461926",
                release_precision="day",
                release_planned=None,
                coming_soon=0,
                coming_soon_text=None,
                original_released_at="2019-12-10",
                early_access=0,
            ),
            # Only a publisher: it must never become the developer.
            _steam_row(
                2000,
                developers=[],
                review_score=None,
                review_label=None,
                franchises=[],
                asset_revision=None,
                release_precision="month",
                release_planned="2032-10",
                released_at=None,
                coming_soon=1,
                coming_soon_text="Coming soon",
                original_released_at=None,
                early_access=1,
            ),
        ],
        _SEEN,
    )
    _ = store.set_steam_extras(
        1145360,
        {
            "languages": [
                {
                    "language": "English",
                    "interface": True,
                    "audio": True,
                    "subtitles": True,
                },
                {
                    "language": "French",
                    "interface": True,
                    "audio": False,
                    "subtitles": True,
                },
                {
                    "language": "Japanese",
                    "interface": False,
                    "audio": False,
                    "subtitles": True,
                },
            ],
            "platforms": ["windows", "mac"],
        },
        _SEEN,
    )
    store.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": "RJ01795246",
                "site": "maniax",
                "title": "原作",
                "circle": "サークル",
                "released_at": "2026-12-19 00:00:00",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01795246.html",
                "options": ["SND", "JPN", "ENG"],
                "languages": ["Japanese", "English"],
                "series_id": "SRI0000059914",
                "series_name": "壁尻",
                "translation_role": "original",
                "translation_children": ["RJ01900001"],
                "translation_original": None,
                "translation_language": None,
            },
            {
                "product_id": "RJ01900001",
                "site": "maniax",
                "title": "Translation",
                "circle": "サークル",
                "released_at": "2026-12-25 00:00:00",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01900001.html",
                "options": ["ENG"],
                "languages": ["English"],
                "series_id": None,
                "series_name": None,
                "translation_children": [],
                "translation_role": "translation",
                "translation_original": "RJ01795246",
                "translation_language": "English",
            },
        ],
        _SEEN,
    )
    _ = store.set_dlsite_details(
        "RJ01795246",
        {
            "description": None,
            "description_language": "ja",
            "creators": {"scenario": ["Writer A"], "voice": ["Voice D"]},
            "platforms": ["pc"],
            "editions": [
                {
                    "product_id": "RJ01795246",
                    "label": "PC版",
                    "languages": ["Japanese"],
                    "order": 1,
                },
                {
                    "product_id": "RJ01795284",
                    "label": "Android版",
                    "languages": ["English"],
                    "order": 2,
                },
            ],
            "listing_updated_at": "2026-12-18 22:08:34",
            "file_date": "2026-12-16 18:22:36",
            "file_type": "EXE",
            "file_size": 297419373,
        },
        "2026-12-19T01:00:00Z",
    )
    store.conn.commit()
    store.close()
    source_choices.forget_policy()
    yield tmp_path / "catalog.db"
    source_choices.forget_policy()


def _observe(*identities):
    return catalog_listing_observations(list(identities))


def test_steam_language_roles_publishers_and_review_scale(store_catalog):
    found = _observe(("steam", "1145360"))[("steam", "1145360")]
    support = {entry["language"]: entry for entry in found["language_support"]}
    # A subtitle-only language is never full audio.
    assert support["Japanese"] == {
        "language": "Japanese",
        "interface": False,
        "audio": False,
        "subtitles": True,
    }
    assert support["English"]["audio"] is True
    assert support["French"]["audio"] is False
    assert found["publishers"] == ["Big Publisher"]
    assert found["series"] == ["Hades"]
    assert found["review_percent"] == 96 and found["review_count"] == 23975
    assert found["review_label"] == "Overwhelmingly Positive"
    assert found["review_score"] == 9
    assert found["platforms"] == ["windows", "mac"]
    assert found["release_date"] == "2020-09-17"
    assert found["original_release_date"] == "2019-12-10"
    assert "coming_soon" not in found and "early_access" not in found
    # No optional package: no artwork, and no entitlement-like key at all.
    assert "artwork" not in found
    assert set(found) <= set(OBSERVATION_KEYS)


def test_an_upcoming_steam_app_has_no_synthetic_date(store_catalog):
    found = _observe(("steam", "2000"))[("steam", "2000")]
    assert "release_date" not in found
    assert found["release_precision"] == "month"
    assert found["release_planned"] == "2032-10"
    assert found["coming_soon"] is True and found["coming_soon_text"] == "Coming soon"
    assert found["early_access"] is True


def test_a_publisher_never_becomes_the_developer(store_catalog):
    values = source_catalog_values("steam", ["2000", "1145360"])
    assert "developer" not in values["2000"]
    assert values["1145360"]["developer"] == "Dev Studio"


def test_dlsite_editions_series_and_translations_stay_evidence(store_catalog):
    found = _observe(("dlsite", "RJ01795246"), ("dlsite", "RJ01900001"))
    original = found[("dlsite", "RJ01795246")]
    assert original["languages"] == ["Japanese", "English"]
    # The store series is its own key; nothing touches the user's series.
    assert original["series"] == ["壁尻"]
    assert original["translation_role"] == "original"
    assert original["translations"] == ["RJ01900001"]
    assert original["creators"] == {"scenario": ["Writer A"], "voice": ["Voice D"]}
    assert original["platforms"] == ["windows"]
    assert [edition["product_id"] for edition in original["editions"]] == [
        "RJ01795246",
        "RJ01795284",
    ]
    assert original["release_date"] == "2026-12-19"
    assert original["listing_updated"] == "2026-12-18"
    assert original["file_date"] == "2026-12-16"
    assert original["file_size"] == 297419373
    translation = found[("dlsite", "RJ01900001")]
    assert translation["translation_role"] == "translation"
    assert translation["translation_of"] == "RJ01795246"
    assert translation["translation_language"] == "English"
    # Each product number keeps its own values; a translation is not the original.
    values = source_catalog_values("dlsite", ["RJ01795246", "RJ01900001"])
    assert values["RJ01795246"]["title"] == "原作"
    assert values["RJ01900001"]["title"] == "Translation"


def test_product_relations_never_change_the_library(store_catalog):
    """Reading store facts installs, buys or links nothing."""
    game_id = database.add_game("Original", "")
    database.replace_game_links(
        game_id,
        "page",
        [
            {
                "site": "dlsite",
                "external_id": "RJ01795246",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01795246.html",
            }
        ],
    )
    before = database.get_game(game_id)
    links = database.get_game_links(game_id)
    _ = _observe(("dlsite", "RJ01795246"), ("dlsite", "RJ01900001"))
    assert database.get_game(game_id) == before
    assert database.get_game_links(game_id) == links
    assert [row["id"] for row in database.get_all_games()] == [game_id]


def test_an_older_snapshot_keeps_its_core_values(store_catalog):
    conn = sqlite3.connect(store_catalog)
    for column in (
        "languages",
        "platforms",
        "review_label",
        "franchises",
        "release_precision",
        "coming_soon",
        "early_access",
        "original_released_at",
        "release_planned",
        "coming_soon_text",
        "review_score",
        "asset_revision",
        "extras_checked_at",
    ):
        conn.execute(f"ALTER TABLE steam_apps DROP COLUMN {column}")
    conn.commit()
    conn.close()
    found = _observe(("steam", "1145360"))[("steam", "1145360")]
    # Only the old columns: publishers, review scale and release date.
    assert set(found) == {
        "publishers",
        "review_percent",
        "review_count",
        "release_date",
        "observed_at",
    }
    values = source_catalog_values("steam", ["1145360"])["1145360"]
    # The header still gives a cover without any extra image.
    assert values["cover_image_path"].endswith("/1145360/header.jpg")


def test_steam_cover_fallback_without_optional_data(store_catalog):
    from core import game_lookup

    assert game_lookup.store_screenshots("steam", "1145360") is None
    assert game_lookup.store_gallery("steam", ["1145360"], ("header",)) == {}
    _ = json  # used by other tests in this module
