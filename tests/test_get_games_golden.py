# SPDX-License-Identifier: GPL-3.0-or-later
"""get_games() output stays the same while its build gets faster (design D9).

The fixture library has every cover kind (remote, cached, local still, local
animated with card copies, a missing local file), F95, LC and store links,
rating sources (own, group, ignored, turned off, differing), collections
(also one that no longer exists) and launch targets. Set WLIB_UPDATE_GOLDEN=1
to write tests/fixtures/get_games_golden.json again, only for a reviewed,
intended change of the output.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import closing
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.sources.evidence_storage import FieldOrigin
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)

GOLDEN = Path(__file__).parent / "fixtures" / "get_games_golden.json"
# A 1x1 GIF: enough for the animated-cover check (it reads the file header).
GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x00\x00\x00"
    + b"\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"
TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$"
)


def applied_rating(game_id: int, site: str, external_id: str, value: str) -> None:
    """Record that a resolve pass applied `value` from this listing.

    The rating site comes only from this origin, never from equal values.
    """
    database.record_field_origins(
        game_id,
        {
            "rating": FieldOrigin(
                "rating", site, external_id, "catalog", "", "automatic", value
            )
        },
    )


def _name(index: int, extension: str) -> str:
    return f"{index:032x}.{extension}"


def build_fixture_library(data_dir: Path) -> dict[str, int]:
    """Add the fixture games; returns their ids by title."""
    from core.cover_cards import cards_dir
    from core.game_covers import cache_covers_dir, covers_dir

    for folder in (covers_dir(), cache_covers_dir(), cards_dir()):
        folder.mkdir(parents=True, exist_ok=True)
    ids: dict[str, int] = {}

    def set_columns(game_id: int, values: dict[str, object]) -> None:
        # Straight SQL: some columns are not in the update_game allowlist, and
        # the fixture must not depend on its normalizing.
        assignments = ", ".join(f"{key} = ?" for key in values)
        with closing(database.get_connection()) as conn:
            _ = conn.execute(
                f"UPDATE games SET {assignments} WHERE id = ?",
                (*values.values(), game_id),
            )
            conn.commit()

    def add(title: str, **kwargs: object) -> int:
        game_id = database.add_game(
            title, f"/games/{title.lower().replace(' ', '-')}/game", **kwargs
        )  # pyright: ignore[reportArgumentType]
        assert game_id is not None
        ids[title] = game_id
        return game_id

    for collection in ("Favorites", "Backlog"):
        _ = database.create_collection(collection)

    # 1. Local still cover, F95 thread, own F95 rating, collections and targets.
    alpha = add(
        "Alpha Local",
        f95_url="https://f95zone.to/threads/alpha.100/",
        version="1.0",
        tags=["3DCG", "Male protagonist"],
        rating="4.5",
        developer="Dev A",
        engine="Ren'Py",
    )
    (covers_dir() / _name(1, "jpg")).write_bytes(JPG)
    _ = database.set_game_local_cover(alpha, _name(1, "jpg"))
    set_columns(
        alpha,
        {
            "collections": json.dumps(["Favorites", "Gone collection"]),
            "play_status": "Playing",
            "is_favorite": 1,
            "latest_version": "1.1",
            "overview": "Alpha overview",
            "note_links": json.dumps(
                [{"url": "https://example.com/guide", "label": "Guide"}]
            ),
        },
    )
    database.upsert_game_source_state(
        alpha, "f95", "100", "own", field_values={"rating": "4.5"}
    )
    applied_rating(alpha, "f95", "100", "4.5")
    _ = database.add_game_launch_target(alpha, "Part two", "/games/alpha/part2", 1)
    _ = database.add_game_launch_target(alpha, "Config", "/games/alpha/config", 0)

    # 2. Local animated cover with card copies, LC thread, own LC rating.
    beta = add("Beta Animated", rating="3.9")
    set_columns(
        beta,
        {
            "lc_url": "https://lewdcorner.com/threads/beta.200/",
            "lc_mode": "on",
            "collections": json.dumps(["backlog"]),
        },
    )
    (covers_dir() / _name(2, "gif")).write_bytes(GIF)
    _ = database.set_game_local_cover(beta, _name(2, "gif"))
    (cards_dir() / f"{2:032x}.still.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
    (cards_dir() / f"{2:032x}.anim.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBP")
    database.upsert_game_source_state(
        beta, "lc", "200", "own", field_values={"rating": "3.9"}
    )
    applied_rating(beta, "lc", "200", "3.9")

    # 3. Cached remote cover, DLsite link with its own rating, primary source.
    gamma = add("Gamma Cached", rating="4.5/5")
    remote = "https://img.example.com/gamma.jpg"
    set_columns(gamma, {"cover_image_path": remote, "primary_source": "dlsite"})
    (cache_covers_dir() / _name(3, "jpg")).write_bytes(JPG)
    assert database.set_game_cover_cache(gamma, remote, _name(3, "jpg"))
    database.replace_game_links(
        gamma,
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
        gamma,
        "dlsite",
        "RJ01",
        "own",
        field_values={"rating": "4.5/5", "rating_count": 120},
    )
    applied_rating(gamma, "dlsite", "RJ01", "4.5/5")

    # 4. Remote cover only (not cached), store links, a group rating source.
    delta = add("Delta Remote", rating="7.2")
    set_columns(delta, {"cover_image_path": "https://img.example.com/delta.png"})
    database.replace_game_links(
        delta,
        "user",
        [
            {
                "source": "steam",
                "id": "123",
                "url": "https://store.steampowered.com/app/123/",
            },
            {"source": "itch", "id": "dev/delta", "url": "https://dev.itch.io/delta"},
            {
                "source": "other",
                "id": "https://example.com/delta",
                "url": "https://example.com/delta",
            },
        ],
    )
    database.upsert_game_source_state(
        delta, "vndb", "v18", "group", field_values={"rating": "7.2"}
    )
    applied_rating(delta, "vndb", "v18", "7.2")

    # 5. Missing local cover file; an ignored group source; a differing rating.
    epsilon = add(
        "Epsilon Plain", f95_url="https://f95zone.to/threads/epsilon.500/", rating="2.0"
    )
    _ = database.set_game_local_cover(epsilon, _name(5, "png"))
    set_columns(epsilon, {"ignored_sources": json.dumps(["vndb:v19"])})
    database.upsert_game_source_state(
        epsilon, "vndb", "v19", "group", field_values={"rating": "2.0"}
    )
    applied_rating(epsilon, "vndb", "v19", "2.0")
    database.upsert_game_source_state(
        epsilon, "f95", "500", "own", field_values={"rating": "3.0"}
    )

    # 6. Its only rating source is a site turned off in Settings.
    zeta = add("Zeta Off", rating="8.0")
    database.replace_game_links(
        zeta,
        "user",
        [
            {
                "source": "steam",
                "id": "456",
                "url": "https://store.steampowered.com/app/456/",
            }
        ],
    )
    database.upsert_game_source_state(
        zeta, "steam", "456", "own", field_values={"rating": "8.0"}
    )
    applied_rating(zeta, "steam", "456", "8.0")
    database.update_settings({"sources_off": json.dumps(["steam"])})

    # 7. No rating, no cover, both thread kinds, screenshots.
    eta = add("Eta Both", f95_url="https://f95zone.to/threads/eta.700/")
    set_columns(
        eta, {"lc_url": "https://lewdcorner.com/threads/eta.701/", "lc_mode": "on"}
    )
    set_columns(
        eta,
        {
            "screenshots": json.dumps(["https://img.example.com/s1.jpg"]),
            "playtime_seconds": 3600,
        },
    )
    return ids


def normalize(
    games: list[dict[str, object]], data_dir: Path
) -> list[dict[str, object]]:
    """Replace values that change between runs (times, the temporary folder)."""
    text = json.dumps(games, sort_keys=True).replace(str(data_dir), "<data>")
    loaded = json.loads(text)

    def walk(value: object) -> object:
        if isinstance(value, dict):
            return {
                key: "<uid>" if key == "sync_uid" and item else walk(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, str) and TIME_RE.match(value):
            return "<time>"
        return value

    return walk(loaded)  # pyright: ignore[reportReturnType]


@pytest.fixture
def fixture_api(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DB_PATH", str(data_dir / "wlib.db"))
    database.init_db()
    database.update_settings(
        {SOURCES_RESOLVED_ONCE_SETTING: "1", SOURCE_TAGS_MERGED_ONCE_SETTING: "1"}
    )
    ids = build_fixture_library(data_dir)
    api = Api()
    api.library_sync.server_available = True
    return api, ids, data_dir


def test_get_games_matches_the_golden_output(fixture_api):
    api, _ids, data_dir = fixture_api
    games = normalize(api.get_games(), data_dir)
    if os.environ.get("WLIB_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        _ = GOLDEN.write_text(
            json.dumps(games, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert [game["title"] for game in games] == [game["title"] for game in expected]
    for got, want in zip(games, expected, strict=True):
        assert got == want, got["title"]


def test_fixture_covers_every_case(fixture_api):
    api, _ids, _data_dir = fixture_api
    games = {str(game["title"]): game for game in api.get_games()}
    assert "cover_local_url" in games["Alpha Local"]
    assert games["Alpha Local"]["collections"] == ["Favorites"]
    assert len(games["Alpha Local"]["launch_targets"]) == 2  # pyright: ignore[reportArgumentType]
    assert games["Alpha Local"]["rating_site"] == "f95"
    assert "cover_card_anim_url" in games["Beta Animated"]
    assert games["Beta Animated"]["rating_site"] == "lc"
    assert games["Beta Animated"]["collections"] == ["Backlog"]
    assert "cover_cache_url" in games["Gamma Cached"]
    assert games["Gamma Cached"]["rating_site"] == "dlsite"
    assert "cover_local_url" not in games["Delta Remote"]
    assert games["Delta Remote"]["rating_site"] == "vndb"
    assert len(games["Delta Remote"]["links"]) == 3  # pyright: ignore[reportArgumentType]
    assert "cover_local_url" not in games["Epsilon Plain"]
    assert games["Epsilon Plain"]["rating_site"] == ""
    assert games["Zeta Off"]["rating_site"] == ""


def test_get_games_by_ids_equals_get_games(fixture_api):
    api, ids, _data_dir = fixture_api
    full = {int(game["id"]): game for game in api.get_games()}
    result = api.get_games_by_ids(list(ids.values()))
    assert result["success"] is True
    assert result["missing"] == []
    assert len(result["games"]) == len(full)
    for game in result["games"]:
        assert game == full[int(game["id"])], game["title"]
    # One game, an id twice, and an id as a string.
    alpha = ids["Alpha Local"]
    single = api.get_games_by_ids([alpha, alpha, str(ids["Beta Animated"])])
    assert [game["id"] for game in single["games"]] == [alpha, ids["Beta Animated"]]
    assert single["games"][0] == full[alpha]


def test_get_games_by_ids_reports_deleted_games(fixture_api):
    api, ids, _data_dir = fixture_api
    gone = ids["Delta Remote"]
    assert api.delete_game(gone)["success"] is True
    result = api.get_games_by_ids([gone, ids["Eta Both"], 999999])
    assert result["success"] is True
    assert [game["id"] for game in result["games"]] == [ids["Eta Both"]]
    assert result["missing"] == [gone, 999999]
    assert api.get_games_by_ids([]) == {"success": True, "games": [], "missing": []}


@pytest.mark.parametrize(
    "value", [None, 5, "1,2", {"ids": [1]}, [1, None], [True], [-1], ["x"], [1.5]]
)
def test_get_games_by_ids_checks_its_input(fixture_api, value):
    api, _ids, _data_dir = fixture_api
    result = api.get_games_by_ids(value)
    assert result["success"] is False
    assert result["error"]


def test_get_games_by_ids_has_a_limit(fixture_api):
    api, _ids, _data_dir = fixture_api
    assert api.get_games_by_ids(list(range(1, 502)))["success"] is False
    assert api.get_games_by_ids(list(range(1, 501)))["success"] is True


def test_empty_lists_are_independent_between_games_and_fields(fixture_api):
    api, _ids, _data_dir = fixture_api
    games = api.get_games()
    empty = [
        game
        for game in games
        if game["personal_bookmarks"] == game["user_screenshots"] == []
    ]
    assert len(empty) >= 2
    bookmarks = empty[0]["personal_bookmarks"]
    assert isinstance(bookmarks, list)
    bookmarks.append("test")
    assert empty[0]["user_screenshots"] == []
    assert empty[1]["personal_bookmarks"] == []
