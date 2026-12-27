# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from discover_catalog import (
    FIRST_SEEN,
    FOR_YOU_TAGS,
    LANGUAGES_SQL,
    SHARED_ITCH_LINK_SQL,
    add_tagged_games,
    make_catalog,
)
from core import catalog as catalog_module
from core import catalog_discover, discover_hidden, discover_taste
from core.catalog_discover import (
    INDEX_FORMAT,
    KeptRankings,
    Ranking,
    RankingInputs,
    build_index,
    card_cover_url,
    index_is_current,
    normalize_text,
    rank_for_you,
    tag_key,
    taste_overview,
    weighted_rating,
)
from core.discover_hidden import HiddenList
from core.discover_taste import TasteChoices
from core.recommendations import LibraryGame, Taste
from core.tag_keys import developer_key


def _games(index: Path) -> dict[str, dict[str, object]]:
    with closing(sqlite3.connect(index)) as conn:
        conn.row_factory = sqlite3.Row
        return {
            str(row["key"]): {key: cast(object, row[key]) for key in row.keys()}
            for row in cast(
                list[sqlite3.Row], conn.execute("SELECT * FROM games").fetchall()
            )
        }


@pytest.fixture
def index(tmp_path: Path) -> Path:
    target = tmp_path / "discover-index.db"
    _ = build_index(make_catalog(tmp_path), target, catalog_sha256="abc")
    return target


def test_one_card_per_group_without_appx_or_removed(index: Path) -> None:
    games = _games(index)
    assert sorted(games) == [
        "dlsite:RJ01234567",
        "f95:100",
        "f95:200",
        "lc:400",
        "ryuugames:5",
        "vndb:v88",
    ]
    card = games["f95:100"]
    bits = catalog_discover.SITE_BITS
    assert card["sites"] == bits["f95"] | bits["lc"]
    assert (card["f95_id"], card["lc_id"], card["lc_tier"]) == (100, 300, "Premium")


def test_card_fields_follow_the_site_order(index: Path) -> None:
    games = _games(index)
    assert games["f95:100"]["title"] == "Echo Park"
    assert games["f95:100"]["developer"] == "EchoDev"
    # DLsite English title and circle win over VNDB.
    assert games["dlsite:RJ01234567"]["title"] == "English Title"
    assert games["dlsite:RJ01234567"]["developer"] == "Circle EN"
    # LC thread page developer wins over the feed creator.
    assert games["lc:400"]["developer"] == "LC Studio"


def test_version_is_the_newest_thread_version(index: Path) -> None:
    games = _games(index)
    assert (games["f95:100"]["version"], games["f95:100"]["version_site"]) == (
        "v0.6",
        "lc",
    )
    # A DLsite product code is never a version.
    assert games["ryuugames:5"]["version"] == ""


def test_covers_use_the_preview_host_and_never_lewdcorner(index: Path) -> None:
    games = _games(index)
    assert games["f95:100"]["cover_url"] == "https://preview.f95zone.to/2023/01/a.jpg"
    assert games["lc:400"]["cover_url"] == ""
    assert games["dlsite:RJ01234567"]["cover_url"] == "https://img.dlsite.jp/a.jpg"
    assert games["f95:200"]["cover_url"] == ""


def test_tags_merge_f95_names_and_lc_slugs(index: Path) -> None:
    games = _games(index)
    assert games["f95:100"]["tags"] == "|bigtits|lconlytag|sandbox|"
    assert games["lc:400"]["tags"] == "|bigtits|"
    assert games["dlsite:RJ01234567"]["tags"] == ""
    with closing(sqlite3.connect(index)) as conn:
        tags = cast(
            list[tuple[str, str, int]],
            conn.execute("SELECT key, name, count FROM tags ORDER BY key").fetchall(),
        )
    assert tags == [
        ("bigtits", "big tits", 2),
        ("lconlytag", "lc only tag", 1),
        ("sandbox", "sandbox", 1),
    ]


def test_status_and_engine_come_from_f95_then_lc(index: Path) -> None:
    games = _games(index)
    assert (games["f95:100"]["status"], games["f95:100"]["engine"]) == (
        "completed",
        "Ren'Py",
    )
    assert (games["f95:200"]["status"], games["f95:200"]["engine"]) == (
        "ongoing",
        "Unity",
    )
    assert (games["lc:400"]["status"], games["lc:400"]["engine"]) == (
        "abandoned",
        "RPGM",
    )
    assert games["dlsite:RJ01234567"]["status"] == ""


def test_weighted_rating_and_dates(index: Path) -> None:
    games = _games(index)
    assert games["f95:100"]["rating_count"] == 1200
    assert games["f95:100"]["wrating"] == pytest.approx(4.571428571428571)
    assert games["f95:200"]["wrating"] is None
    assert games["f95:100"]["updated_ts"] == 1710000000
    assert games["lc:400"]["released_at"] == "2022-03-04"
    assert games["dlsite:RJ01234567"]["released_at"] == "2021-05-06"
    assert games["ryuugames:5"]["released_at"] == "2019-02-03"
    # A planned release is no update and no release yet.
    assert (games["vndb:v88"]["updated_ts"], games["vndb:v88"]["released_at"]) == (
        0,
        "",
    )


def test_search_text_holds_titles_aliases_and_developers(index: Path) -> None:
    game = _games(index)["f95:100"]
    text = str(game["search_text"])
    titles = str(game["match_titles"]).splitlines()
    assert "echo park" in titles
    assert "echodev" not in titles
    assert len(titles) == len(set(titles))
    for word in ("echo park", "エコーパーク", "echo town", "echodev", "echo park lc"):
        assert word in text.split("\n")
    dlsite = str(_games(index)["dlsite:RJ01234567"]["search_text"]).split("\n")
    for word in ("english title", "日本語タイトル", "circle en", "サークル", "原題"):
        assert word in dlsite


def test_entry_ids_hold_entries_and_stated_store_ids(index: Path) -> None:
    with closing(sqlite3.connect(index)) as conn:
        rows = set(
            cast(
                list[tuple[str, str, str]],
                conn.execute("SELECT kind, value, key FROM entry_ids").fetchall(),
            )
        )
    assert {
        ("f95", "100", "f95:100"),
        ("lc", "300", "f95:100"),
        ("steam", "943700", "f95:100"),
        ("dlsite", "RJ01234567", "f95:100"),
        ("dlsite", "RJ01234567", "dlsite:RJ01234567"),
        ("vndb", "v77", "dlsite:RJ01234567"),
        ("steam", "111", "ryuugames:5"),
    } <= rows


def test_missing_groups_give_one_card_per_entry(tmp_path: Path) -> None:
    target = tmp_path / "discover-index.db"
    result = build_index(make_catalog(tmp_path, groups=False), target)
    games = _games(target)
    assert result.games == result.entries == 8
    assert "lc:300" in games
    assert games["vndb:v77"]["title"] == "VN Title"


def test_index_meta_and_current_check(index: Path) -> None:
    assert index_is_current(index, "abc")
    assert not index_is_current(index, "other")
    assert not index_is_current(index.with_name("missing.db"), "abc")
    with closing(sqlite3.connect(index)) as conn, conn:
        _ = conn.execute(
            "UPDATE meta SET value = ? WHERE key = 'format'", (str(INDEX_FORMAT + 1),)
        )
    assert not index_is_current(index, "abc")


def test_failed_build_keeps_the_old_index(index: Path, tmp_path: Path) -> None:
    before = index.read_bytes()
    broken = tmp_path / "broken.db"
    _ = broken.write_bytes(b"not a database")
    with pytest.raises(sqlite3.DatabaseError):
        _ = build_index(broken, index, catalog_sha256="new")
    assert index.read_bytes() == before
    assert [path.name for path in tmp_path.glob("discover-index.db*")] == [
        "discover-index.db"
    ]


def test_weighted_rating_matches_the_shared_vector() -> None:
    fixture = Path(__file__).parent / "fixtures" / "weighted_rating_cases.json"
    cases = cast(
        list[list[float | None]],
        cast(dict[str, object], json.loads(fixture.read_text(encoding="utf-8")))[
            "cases"
        ],
    )
    for rating, count, expected in cases:
        score = weighted_rating(rating, int(count) if count is not None else None)
        if expected is None:
            assert score is None, (rating, count)
        else:
            assert score == pytest.approx(expected), (rating, count)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Ren'Py Café!", "renpy cafe"),
        ("  BIG-tits ", "big tits"),
        ("ガールズ・ゲーム", "ガールズ ゲーム"),
        ("Ｆｕｌｌ　Ｗｉｄｔｈ", "full width"),
    ],
)
def test_normalize_text(value: str, expected: str) -> None:
    assert normalize_text(value) == expected


def test_tag_key_and_cover_rules() -> None:
    assert tag_key("big tits") == tag_key("big-tits") == "bigtits"
    assert card_cover_url("lc", "https://cdn.lewdcorner.com/a.jpg") == ""
    assert card_cover_url("f95", "javascript:alert(1)") == ""
    assert (
        card_cover_url("f95", "https://preview.f95zone.to/x.jpg")
        == "https://preview.f95zone.to/x.jpg"
    )


def test_index_lifecycle_builds_only_when_stale(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    _ = (data / "discover-index.db.tmp-123").write_bytes(b"partial")
    enabled = [True]
    manager = catalog_discover.DiscoverIndex(str(data), enabled=lambda: enabled[0])
    assert not (data / "discover-index.db.tmp-123").exists()
    assert not manager.ready()
    assert manager.ensure(catalog, "sha-1") is True
    assert manager.ready() and index_is_current(manager.path, "sha-1")
    # The same catalog: no second build.
    assert manager.ensure(catalog, "sha-1") is False
    # A new catalog snapshot: built again.
    assert manager.ensure(catalog, "sha-2") is True
    assert index_is_current(manager.path, "sha-2")
    # No installed catalog: the index goes.
    assert manager.ensure(catalog, "") is False
    assert not manager.path.exists()


def test_index_lifecycle_with_the_catalog_turned_off(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    enabled = [True]
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: enabled[0])
    assert manager.ensure(catalog, "sha") is True
    manager.remove()
    assert not manager.path.exists()
    enabled[0] = False
    assert manager.ensure(catalog, "sha") is False
    assert not manager.path.exists()


def test_index_turned_off_during_a_build_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = make_catalog(tmp_path)
    enabled = [True]
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: enabled[0])
    real = catalog_discover.build_index

    def build_then_turn_off(
        *args: object, **kwargs: str
    ) -> catalog_discover.BuildResult:
        result = real(*args, **kwargs)  # pyright: ignore[reportArgumentType]
        enabled[0] = False
        return result

    monkeypatch.setattr(catalog_discover, "build_index", build_then_turn_off)
    assert manager.ensure(catalog, "sha") is False
    assert not manager.path.exists()


def test_failed_build_reports_an_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.db"
    _ = broken.write_bytes(b"not a database")
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: True)
    assert manager.ensure(broken, "sha") is False
    assert manager.error and not manager.ready()


def test_index_rebuild_and_removal_wait_for_an_open_reader(tmp_path: Path) -> None:
    """Real file locks: Windows refuses both while the reader is open."""
    catalog = make_catalog(tmp_path)
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: True)
    assert manager.ensure(catalog, "sha-1") is True

    def hold() -> threading.Timer:
        conn = sqlite3.connect(manager.path, check_same_thread=False)
        _ = conn.execute("SELECT key FROM games").fetchone()
        timer = threading.Timer(0.5, conn.close)
        timer.start()
        return timer

    reader = hold()
    assert manager.ensure(catalog, "sha-2") is True
    reader.join()
    assert index_is_current(manager.path, "sha-2")
    reader = hold()
    manager.remove()
    reader.join()
    assert not manager.path.exists()


def test_index_retries_a_refused_replace_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = make_catalog(tmp_path)
    enabled = [True]
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: enabled[0])
    assert manager.ensure(catalog, "sha-1") is True
    refusals = [2]
    real_replace, real_remove = os.replace, os.remove

    def refuse(target: object) -> None:
        if str(target) == str(manager.path) and refusals[0]:
            refusals[0] -= 1
            raise PermissionError(13, "The file is in use by another process")

    def replace(source: str, target: str) -> None:
        refuse(target)
        real_replace(source, target)

    def remove(path: str) -> None:
        refuse(path)
        real_remove(path)

    monkeypatch.setattr(catalog_module, "_ON_WINDOWS", True)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "remove", remove)
    assert manager.ensure(catalog, "sha-2") is True
    assert refusals == [0] and index_is_current(manager.path, "sha-2")
    refusals[0] = 2
    enabled[0] = False
    assert manager.ensure(catalog, "sha-2") is False
    assert refusals == [0] and not manager.path.exists()


def test_a_reader_that_stays_open_keeps_the_old_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = make_catalog(tmp_path)
    manager = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: True)
    assert manager.ensure(catalog, "sha-1") is True

    def replace(_source: str, _target: str) -> None:
        raise PermissionError(13, "The file is in use by another process")

    monkeypatch.setattr(catalog_module, "_ON_WINDOWS", True)
    monkeypatch.setattr(catalog_module, "REPLACE_RETRY_SECONDS", 0.2)
    monkeypatch.setattr(os, "replace", replace)
    assert manager.ensure(catalog, "sha-2") is False
    assert manager.error and index_is_current(manager.path, "sha-1")
    assert list(tmp_path.glob("discover-index.db.tmp-*")) == []


def test_removal_stops_index_readers_before_the_delete(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    present: list[bool] = []
    manager = catalog_discover.DiscoverIndex(
        str(tmp_path),
        enabled=lambda: True,
        on_stale=lambda: present.append(manager.path.exists()),
    )
    assert manager.ensure(catalog, "sha") is True
    present.clear()
    manager.remove()
    assert present == [True] and not manager.path.exists()


def _keys(result: dict[str, object]) -> list[str]:
    return [str(game["key"]) for game in cast(list[dict[str, object]], result["games"])]


def _search(index: Path, **params: object) -> dict[str, object]:
    return catalog_discover.search(index, catalog_discover.parse_query(params))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("エコーパーク", ["f95:100"]),  # original title, card title is English
        ("echodev", ["f95:100"]),  # developer
        ("circle en", ["dlsite:RJ01234567"]),  # DLsite English circle
        ("echo town", ["f95:100"]),  # alias
        ("ECHO   park!", ["f95:100"]),  # case and punctuation
        ("echo missing", []),  # every word is needed
    ],
)
def test_search_words(index: Path, text: str, expected: list[str]) -> None:
    assert _keys(_search(index, search=text)) == expected


def test_plain_rating_stands_in_while_the_review_count_is_unknown(
    tmp_path: Path,
) -> None:
    catalog = make_catalog(tmp_path)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.execute("UPDATE f95_threads SET rating = 4.2 WHERE thread_id = 200")
    target = tmp_path / "index.db"
    _ = build_index(catalog, target)
    games = _games(target)
    assert games["f95:200"]["wrating"] is None
    assert games["f95:200"]["score"] == pytest.approx(4.2)
    assert games["f95:100"]["score"] == games["f95:100"]["wrating"]
    assert _keys(_search(target, min_rating=4.0)) == ["f95:100", "f95:200"]
    assert _keys(_search(target, min_rating=4.5)) == ["f95:100"]
    assert _keys(_search(target, sort="rating"))[:2] == ["f95:100", "f95:200"]
    cards = cast(list[dict[str, object]], _search(target)["games"])
    card = next(c for c in cards if c["key"] == "f95:200")
    assert (card["score"], card["wrating"]) == (pytest.approx(4.2), None)


def test_search_ignores_accents(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.execute(
            "UPDATE f95_threads SET title = 'Café Night' WHERE thread_id = 200"
        )
    target = tmp_path / "index.db"
    _ = build_index(catalog, target)
    assert _keys(_search(target, search="cafe")) == ["f95:200"]


def test_source_include_and_exclude(index: Path) -> None:
    assert sorted(_keys(_search(index, include_sites=["f95"]))) == [
        "f95:100",
        "f95:200",
    ]
    # Excluding VNDB hides a VNDB-only game and keeps one also on DLsite.
    excluded = _keys(_search(index, exclude_sites=["vndb"]))
    assert "vndb:v88" not in excluded and "dlsite:RJ01234567" in excluded
    assert len(excluded) == 5


def test_tag_filters(index: Path) -> None:
    # The LC slug and the F95 name are one tag; DLsite-only games have no tags.
    assert sorted(_keys(_search(index, include_tags=["big tits"]))) == [
        "f95:100",
        "lc:400",
    ]
    assert _keys(_search(index, include_tags=["big tits", "sandbox"])) == ["f95:100"]
    assert _keys(
        _search(index, include_tags=["big tits", "sandbox"], tag_match="all")
    ) == ["f95:100"]
    assert sorted(
        _keys(_search(index, include_tags=["big tits", "sandbox"], tag_match="any"))
    ) == ["f95:100", "lc:400"]
    # "any" still respects excluded tags.
    assert _keys(
        _search(
            index,
            include_tags=["big tits", "sandbox"],
            exclude_tags=["sandbox"],
            tag_match="any",
        )
    ) == ["lc:400"]
    # Bad tag_match values fall back to "all".
    assert catalog_discover.parse_query({"tag_match": "any"}).tag_match == "any"
    assert catalog_discover.parse_query({"tag_match": "all"}).tag_match == "all"
    for bad in ("some", "", 1, None, ["any"]):
        assert catalog_discover.parse_query({"tag_match": bad}).tag_match == "all"
    without = _keys(_search(index, exclude_tags=["big-tits"]))
    assert "f95:100" not in without and "dlsite:RJ01234567" in without


def test_status_engine_and_rating_filters(index: Path) -> None:
    assert _keys(_search(index, statuses=["completed"])) == ["f95:100"]
    assert sorted(_keys(_search(index, statuses=["ongoing", "abandoned"]))) == [
        "f95:200",
        "lc:400",
    ]
    assert _keys(_search(index, engines=["RPGM"])) == ["lc:400"]
    assert _keys(_search(index, min_rating=4.5)) == ["f95:100"]
    assert _keys(_search(index, min_rating=4.0)) == ["f95:100"]
    # Only the rating steps count.
    assert catalog_discover.parse_query({"min_rating": 1.0}).min_rating is None


def test_sorts_with_title_tiebreak(index: Path) -> None:
    assert _keys(_search(index)) == [
        "f95:100",  # 2024-03-09 (LC thread)
        "lc:400",  # 2022-04-29
        "dlsite:RJ01234567",  # 2021-05-06 (DLsite release)
        "f95:200",  # 2020-09-13
        "ryuugames:5",  # 2019-02-03 (post date)
        "vndb:v88",  # no past date
    ]
    assert _keys(_search(index, sort="rating"))[0] == "f95:100"
    # Games without a rating are ordered by title.
    assert _keys(_search(index, sort="rating"))[1:] == [
        "dlsite:RJ01234567",
        "lc:400",
        "vndb:v88",
        "ryuugames:5",
        "f95:200",
    ]
    assert _keys(_search(index, sort="released")) == [
        "lc:400",
        "dlsite:RJ01234567",
        "ryuugames:5",
        "f95:100",
        "vndb:v88",
        "f95:200",
    ]
    assert _keys(_search(index, sort="title")) == [
        "f95:100",
        "dlsite:RJ01234567",
        "lc:400",
        "vndb:v88",
        "ryuugames:5",
        "f95:200",
    ]


def test_paging(index: Path) -> None:
    first = _search(index, limit=4)
    assert first["total"] == 6 and first["next_offset"] == 4
    second = _search(index, limit=4, offset=4)
    assert len(_keys(second)) == 2 and second["next_offset"] is None
    assert catalog_discover.parse_query({"limit": 5000}).limit == 120


def test_parse_query_drops_unknown_values() -> None:
    query = catalog_discover.parse_query(
        {
            "include_sites": ["f95", "nope", 3],
            "statuses": ["completed", "done"],
            "sort": "random",
            "offset": -5,
            "hide_library": "yes",
        }
    )
    assert query.include_sites == ["f95"]
    assert query.statuses == ["completed"]
    assert (query.sort, query.offset, query.hide_library) == ("updated", 0, False)
    assert catalog_discover.parse_query("junk") == catalog_discover.DiscoverQuery()


def _library(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "library.db")
    _ = conn.executescript(
        """
        CREATE TABLE games (id INTEGER PRIMARY KEY, title TEXT, f95_url TEXT,
          lc_url TEXT, exe_path TEXT NOT NULL);
        CREATE TABLE game_links (game_id INTEGER, source TEXT, external_id TEXT);
        INSERT INTO games VALUES
          (1, 'Wish', 'https://f95zone.to/threads/echo-park.100/', NULL, ''),
          (2, 'Store game', NULL, NULL, '/games/a/game.exe'),
          (3, 'LC game', NULL, 'https://lewdcorner.com/threads/only.400/', '/x.exe');
        INSERT INTO game_links VALUES (2, 'dlsite', 'RJ01234567'), (2, 'other', 'x');
        """
    )
    return conn


def test_library_markers_and_hide_my_games(index: Path, tmp_path: Path) -> None:
    with closing(_library(tmp_path)) as library:
        identities = catalog_discover.library_identities(library)
    result = catalog_discover.search(
        index, catalog_discover.parse_query({}), identities
    )
    marks = {
        str(game["key"]): game["library"]
        for game in cast(list[dict[str, object]], result["games"])
    }
    # The F95 thread is wishlisted, but the group also states RJ01234567,
    # which an installed game links: the installed game wins.
    assert marks["f95:100"] == {"game_id": 2, "state": "installed"}
    assert marks["dlsite:RJ01234567"] == {"game_id": 2, "state": "installed"}
    assert marks["lc:400"] == {"game_id": 3, "state": "installed"}
    assert marks["f95:200"] is None
    hidden = catalog_discover.search(
        index, catalog_discover.parse_query({"hide_library": True}), identities
    )
    assert sorted(_keys(hidden)) == ["f95:200", "ryuugames:5", "vndb:v88"]
    assert hidden["total"] == 3


def test_library_markers_skip_store_matches_with_conflicting_threads(
    tmp_path: Path,
) -> None:
    catalog = make_catalog(tmp_path)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.executescript(
            SHARED_ITCH_LINK_SQL
            + """
            DELETE FROM game_groups WHERE src = 'vndb' AND id = 'v77';
            UPDATE lc_thread_details SET external_ids = '{"steam": [{"id": "943700"}]}'
            WHERE thread_id = 400;
            """
        )
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index)
    identities = [
        ("f95", "100", 1, True),
        ("lc", "300", 1, True),
        ("itch", "dev/game-a", 1, True),
        ("dlsite", "RJ01234567", 1, True),
        ("steam", "943700", 1, True),
    ]
    result = catalog_discover.search(
        index, catalog_discover.parse_query({}), identities
    )
    marks = {
        game["key"]: game["library"]
        for game in cast(list[dict[str, object]], result["games"])
    }
    assert marks["f95:200"] is None
    assert marks["lc:400"] is None
    assert (
        marks["f95:100"]
        == marks["dlsite:RJ01234567"]
        == {
            "game_id": 1,
            "state": "installed",
        }
    )
    for key in ("f95:200", "lc:400"):
        card = catalog_discover.game_card(index, key, identities[2:])
        assert card is not None and card["library"] == marks["f95:100"]
    hidden = catalog_discover.search(
        index, catalog_discover.parse_query({"hide_library": True}), identities
    )
    assert {"f95:200", "lc:400"} <= set(_keys(hidden))


def test_wishlisted_marker_from_an_f95_thread(index: Path) -> None:
    identities = [("f95", "100", 7, False)]
    card = catalog_discover.game_card(index, "f95:100", identities)
    assert card is not None
    assert card["library"] == {"game_id": 7, "state": "wishlisted"}
    assert card["sites"] == ["f95", "lc"]
    assert card["tags"] == ["big tits", "lc only tag", "sandbox"]
    assert {"kind": "steam", "value": "943700"} in cast(
        list[dict[str, str]], card["entry_ids"]
    )
    assert catalog_discover.game_card(index, "f95:999") is None


def test_filters_list_tags_engines_and_statuses(index: Path) -> None:
    result = catalog_discover.filters(index)
    assert cast(list[dict[str, object]], result["tags"])[0] == {
        "key": "bigtits",
        "name": "big tits",
        "count": 2,
    }
    assert result["engines"] == [
        {"name": "Ren'Py", "count": 1},
        {"name": "RPGM", "count": 1},
        {"name": "Unity", "count": 1},
    ]
    assert result["statuses"] == [
        {"key": "ongoing", "count": 1},
        {"key": "completed", "count": 1},
        {"key": "onhold", "count": 0},
        {"key": "abandoned", "count": 1},
    ]


# --- Steam, itch.io and Anime-Sharing cards (vndb-steam-providers, D9) ---

NOW = "2026-12-01T00:00:00Z"


@pytest.fixture
def new_sites_index(tmp_path: Path) -> Path:
    """A catalog built by the builder with the new sites, and its index."""
    from catalog_server.groups import rebuild_groups
    from catalog_server.links import rebuild_links
    from catalog_server.store import CatalogStore

    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [
            {
                "thread_id": 7,
                "title": "F95 Title",
                "url": "https://f95zone.to/threads/7/",
                "cover_url": "https://attachments.f95zone.to/2026/01/c.jpg",
                "ts": 1,
            }
        ],
        NOW,
    )
    _ = catalog.upsert_f95_details(
        7,
        1,
        NOW,
        {"status": "ok", "external_ids": {"steam": [{"id": "339800", "url": "s"}]}},
    )
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": "RJ01748604",
                "title": "DLsite Title",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01748604.html",
                "site": "maniax",
                "cover_url": "https://img.dlsite.jp/c.jpg",
            }
        ],
        NOW,
    )
    catalog.upsert(
        "vndb_vns",
        "vn_id",
        [
            {"vn_id": "v2", "title": "Cancelled Novel", "url": "https://vndb.org/v2"},
            {"vn_id": "v3", "title": "Finished Novel", "url": "https://vndb.org/v3"},
        ],
        NOW,
    )
    with catalog.conn:
        _ = catalog.conn.execute("UPDATE vndb_vns SET devstatus = 2 WHERE vn_id = 'v2'")
        _ = catalog.conn.execute("UPDATE vndb_vns SET devstatus = 0 WHERE vn_id = 'v3'")
    catalog.upsert(
        "steam_apps",
        "app_id",
        [
            {
                "app_id": app_id,
                "title": title,
                "developers": ["HuniePot"],
                "cover_url": f"https://cdn.steam/{app_id}.jpg",
                "url": f"https://store.steampowered.com/app/{app_id}/",
            }
            for app_id, title in ((339800, "Steam Name"), (1, "HuniePop"))
        ],
        NOW,
    )
    catalog.upsert(
        "itch_games",
        "id",
        [
            {
                "id": "studio/game",
                "title": "Itch Game",
                "developers": ["Studio"],
                "cover_url": "https://img.itch.zone/c.png",
                "url": "https://studio.itch.io/game",
            }
        ],
        NOW,
    )
    catalog.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": 100,
                "raw_title": "[261209][OKKSG] Thread [RJ01748604]",
                "title": "Thread Title",
                "maker": "OKKSG",
                "dlsite_codes": ["RJ01748604"],
                "fanza_codes": [],
                "url": "https://www.anime-sharing.com/threads/100/",
            },
            {
                # An older English thread for the same work: an alternative.
                "thread_id": 50,
                "raw_title": "[261001][OKKSG] Thread English [RJ01748604]",
                "title": "Thread English",
                "maker": "OKKSG",
                "language": "English",
                "dlsite_codes": ["RJ01748604"],
                "fanza_codes": [],
                "url": "https://www.anime-sharing.com/threads/50/",
            },
            {
                "thread_id": 200,
                "raw_title": "[261127][完堕ワイフ] 妊活リフレ [d 849347]",
                "title": "妊活リフレ",
                "maker": "完堕ワイフ",
                "dlsite_codes": [],
                "fanza_codes": ["d_849347"],
                "url": "https://www.anime-sharing.com/threads/200/",
            },
        ],
        NOW,
    )
    _ = rebuild_links(catalog)
    _ = rebuild_groups(catalog)
    catalog.close()
    target = tmp_path / "discover-index.db"
    _ = build_index(tmp_path / "catalog.sqlite", target)
    return target


def test_new_site_only_cards(new_sites_index: Path) -> None:
    games = _games(new_sites_index)
    bits = catalog_discover.SITE_BITS
    steam = games["steam:1"]
    assert (steam["title"], steam["developer"], steam["version"]) == (
        "HuniePop",
        "HuniePot",
        "",
    )
    assert steam["sites"] == bits["steam"] and steam["steam_id"] == 1
    assert steam["cover_url"] == "https://cdn.steam/1.jpg"
    itch = games["itch:studio/game"]
    assert (itch["title"], itch["itch_id"], itch["sites"]) == (
        "Itch Game",
        "studio/game",
        bits["itch"],
    )
    thread = games["animesharing:200"]
    assert (thread["title"], thread["developer"], thread["cover_url"]) == (
        "妊活リフレ",
        "完堕ワイフ",
        "",
    )
    assert thread["sites"] == bits["animesharing"] and thread["animesharing_id"] == 200


def test_older_sites_keep_title_and_cover_in_a_group(new_sites_index: Path) -> None:
    games = _games(new_sites_index)
    bits = catalog_discover.SITE_BITS
    f95 = games["f95:7"]
    assert f95["title"] == "F95 Title" and f95["steam_id"] == 339800
    assert f95["cover_url"] == "https://preview.f95zone.to/2026/01/c.jpg"
    assert f95["sites"] == bits["f95"] | bits["steam"]
    work = games["dlsite:RJ01748604"]
    assert work["title"] == "DLsite Title"
    assert work["cover_url"] == "https://img.dlsite.jp/c.jpg"
    assert work["sites"] == bits["dlsite"] | bits["animesharing"]
    assert "steam:339800" not in games and "animesharing:100" not in games


def test_an_alternative_listing_adds_no_discover_card(
    new_sites_index: Path,
) -> None:
    games = _games(new_sites_index)
    with closing(sqlite3.connect(new_sites_index.parent / "catalog.sqlite")) as conn:
        relations = conn.execute(
            "SELECT src, id, alt_src, alt_id, relation FROM listing_relations"
        ).fetchall()
    assert relations == [("dlsite", "RJ01748604", "animesharing", "50", "alternative")]
    assert "animesharing:50" not in games
    holding = [
        key
        for key, game in games.items()
        if cast(int, game["sites"]) & catalog_discover.SITE_BITS["animesharing"]
        and key != "animesharing:200"
    ]
    assert holding == ["dlsite:RJ01748604"]


@pytest.mark.parametrize(
    ("site", "included", "kept_when_excluded"),
    [
        ("steam", ["f95:7", "steam:1"], "f95:7"),
        ("itch", ["itch:studio/game"], None),
        (
            "animesharing",
            ["animesharing:200", "dlsite:RJ01748604"],
            "dlsite:RJ01748604",
        ),
    ],
)
def test_pills_include_and_exclude_the_new_sites(
    new_sites_index: Path,
    site: str,
    included: list[str],
    kept_when_excluded: str | None,
) -> None:
    assert sorted(_keys(_search(new_sites_index, include_sites=[site]))) == included
    excluded = _keys(_search(new_sites_index, exclude_sites=[site]))
    only_there = [key for key in included if key != kept_when_excluded]
    assert not set(only_there) & set(excluded)
    if kept_when_excluded:
        assert kept_when_excluded in excluded


def test_vndb_status_when_no_thread_gives_one(new_sites_index: Path) -> None:
    games = _games(new_sites_index)
    assert games["vndb:v2"]["status"] == "abandoned"
    assert games["vndb:v3"]["status"] == "completed"
    assert _keys(_search(new_sites_index, statuses=["abandoned"])) == ["vndb:v2"]


def test_preview_rows_for_the_new_sites(new_sites_index: Path, tmp_path: Path) -> None:
    games = _games(new_sites_index)
    catalog = tmp_path / "catalog.sqlite"
    rows = {}
    for key in ("steam:1", "itch:studio/game", "dlsite:RJ01748604"):
        details = catalog_discover.entry_details(catalog, games[key])
        for entry in cast(list[dict[str, object]], details["entries"]):
            rows[entry["site"]] = (entry["name"], entry["url"])
    assert rows["steam"] == ("Steam", "https://store.steampowered.com/app/1/")
    assert rows["itch"] == ("itch.io", "https://studio.itch.io/game")
    assert rows["animesharing"] == (
        "Anime-Sharing",
        "https://www.anime-sharing.com/threads/100/",
    )


def test_discover_marks_owned_without_path_as_in_library_and_hides_it(
    index: Path, tmp_path: Path
) -> None:
    conn = sqlite3.connect(tmp_path / "owned_pathless.db")
    with closing(conn):
        conn.execute(
            "CREATE TABLE games (id INTEGER, f95_url TEXT, lc_url TEXT, exe_path TEXT, ownership TEXT)"
        )
        conn.execute(
            "CREATE TABLE game_links (game_id INTEGER, source TEXT, external_id TEXT)"
        )
        # Owned without a local path -> in_library (not wishlisted).
        conn.execute(
            "INSERT INTO games VALUES (10, 'https://f95zone.to/threads/a.100/', '', '', 'owned')"
        )
        # Wishlist with an installed path -> wishlisted.
        conn.execute(
            "INSERT INTO games VALUES (11, '', 'https://lewdcorner.com/threads/400/', '/games/wish.exe', 'wishlist')"
        )
        # Owned with a missing/disconnected path -> installed (in library).
        conn.execute(
            "INSERT INTO games VALUES (12, '', '', '/disconnected/missing.exe', 'owned')"
        )
        conn.execute("INSERT INTO game_links VALUES (12, 'dlsite', 'RJ01234567')")
        conn.commit()
        identities = catalog_discover.library_identities(conn)

    result = catalog_discover.search(
        index, catalog_discover.parse_query({}), identities
    )
    marks = {
        str(game["key"]): game["library"]
        for game in cast(list[dict[str, object]], result["games"])
    }
    assert marks["f95:100"] == {"game_id": 12, "state": "installed"}
    assert marks["lc:400"] == {"game_id": 11, "state": "wishlisted"}

    # When only the pathless Owned game matches f95:100, it marks in_library and Hide my games hides it.
    pathless_only = [ident for ident in identities if ident[2] == 10]
    card = catalog_discover.game_card(index, "f95:100", pathless_only)
    assert card is not None and card["library"] == {
        "game_id": 10,
        "state": "in_library",
    }
    visible = catalog_discover.search(
        index, catalog_discover.parse_query({"hide_library": True}), pathless_only
    )["games"]
    assert "f95:100" not in {
        str(game["key"]) for game in cast(list[dict[str, object]], visible)
    }


# --- Effective site selection (respect-source-and-network-preferences 3.1) ---


def _ids(index: Path, table: str, key: str) -> set[tuple[str, str]]:
    with closing(sqlite3.connect(index)) as conn:
        return set(
            cast(
                list[tuple[str, str]],
                conn.execute(
                    f"SELECT kind, value FROM {table} WHERE key = ?", (key,)
                ).fetchall(),
            )
        )


def _search_keys(index: Path, text: str) -> list[str]:
    found = catalog_discover.search(
        index, catalog_discover.parse_query({"search": text})
    )
    return [str(game["key"]) for game in cast(list[dict[str, object]], found["games"])]


def test_mixed_group_uses_only_enabled_entries(tmp_path: Path) -> None:
    index = tmp_path / "discover-index.db"
    _ = build_index(
        make_catalog(tmp_path), index, catalog_sha256="abc", sites_off=["f95"]
    )
    games = _games(index)
    # The F95-only group has no card; the F95 + LC group shows its LC entry.
    assert "f95:200" not in games
    card = games["f95:100"]
    assert card["sites"] == catalog_discover.SITE_BITS["lc"]
    assert card["f95_id"] is None and card["lc_id"] == 300
    assert card["title"] == "Echo Park LC"
    assert card["rating"] is None and card["rating_count"] is None
    assert "attachments.f95zone.to" not in str(card["cover_url"])
    # F95 tags give neither filter options nor matches.
    assert card["tags"] == "|bigtits|lconlytag|"
    with closing(sqlite3.connect(index)) as conn:
        tags = {str(row[0]) for row in conn.execute("SELECT key FROM tags").fetchall()}
    assert "sandbox" not in tags
    # Links and actions come only from enabled entries; the F95 identities
    # (its own thread and the store IDs its post states) stay for markers.
    assert _ids(index, "entry_ids", "f95:100") == {("lc", "300")}
    assert _ids(index, "hidden_ids", "f95:100") >= {
        ("f95", "100"),
        ("steam", "943700"),
        ("dlsite", "RJ01234567"),
    }
    with closing(sqlite3.connect(index)) as conn:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    assert meta[catalog_discover.META_SITES_OFF] == "f95"


def test_disabled_only_aliases_are_not_searchable(tmp_path: Path) -> None:
    index = tmp_path / "discover-index.db"
    catalog = make_catalog(tmp_path)
    _ = build_index(catalog, index, catalog_sha256="abc")
    assert _search_keys(index, "echo town") == ["f95:100"]
    assert _search_keys(index, "solo f95") == ["f95:200"]
    _ = build_index(catalog, index, catalog_sha256="abc", sites_off=["f95"])
    assert _search_keys(index, "echo town") == []
    assert _search_keys(index, "solo f95") == []
    # The group stays findable by its enabled entry.
    assert _search_keys(index, "echo park lc") == ["f95:100"]


def test_library_marker_survives_a_turned_off_site(tmp_path: Path) -> None:
    index = tmp_path / "discover-index.db"
    _ = build_index(
        make_catalog(tmp_path), index, catalog_sha256="abc", sites_off=["f95"]
    )
    found = catalog_discover.search(
        index,
        catalog_discover.parse_query({"search": "echo park"}),
        [("f95", "100", 7, 1)],
    )
    games = cast(list[dict[str, object]], found["games"])
    assert [game["key"] for game in games] == ["f95:100"]
    assert games[0]["library"] == {"game_id": 7, "state": "in_library"}
    card = catalog_discover.game_card(index, "f95:100", [("f95", "100", 7, 1)])
    assert card is not None
    assert card["entry_ids"] == [{"kind": "lc", "value": "300"}]


def test_index_is_current_only_for_its_site_selection(tmp_path: Path) -> None:
    index = tmp_path / "discover-index.db"
    catalog = make_catalog(tmp_path)
    _ = build_index(catalog, index, catalog_sha256="abc", sites_off=["vndb", "f95"])
    assert index_is_current(index, "abc", ["f95", "vndb"])
    assert index_is_current(index, "abc", ["vndb", "f95", "unknown"])
    assert not index_is_current(index, "abc")
    assert not index_is_current(index, "abc", ["f95"])


def test_late_site_save_during_a_build_builds_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = make_catalog(tmp_path)
    off: list[str] = []
    calls: list[list[str]] = []
    real_build = catalog_discover.build_index

    def build(*args: object, **kwargs: object) -> object:
        sites = sorted(cast(list[str], kwargs.get("sites_off") or []))
        calls.append([site for site in sites if site])
        result = real_build(*args, **kwargs)  # pyright: ignore[reportArgumentType]
        if len(calls) == 1:
            # The user turns F95 off while the first build runs.
            off.append("f95")
        return result

    monkeypatch.setattr(catalog_discover, "build_index", build)
    manager = catalog_discover.DiscoverIndex(
        str(tmp_path), enabled=lambda: True, sites_off=lambda: list(off)
    )
    assert manager.ensure(catalog, "sha") is True
    assert calls == [[], ["f95"]]
    assert manager.is_current("sha")
    assert "f95:200" not in _games(manager.path)
    assert manager.ensure(catalog, "sha") is False
    off.clear()
    assert not manager.is_current("sha")
    assert manager.ensure(catalog, "sha") is True
    assert "f95:200" in _games(manager.path)


def test_secondary_developer_is_searchable_but_not_a_match(index: Path) -> None:
    from core.game_match import match_name

    # Japanese and English circle names are both in Discover search.
    decision, _ = match_name(index, folder="サークル")
    assert decision.status == "none"
    alternate, _ = match_name(index, folder="日本語タイトル")
    assert alternate.status == "sure"


def test_discover_index_never_reads_the_optional_gallery(tmp_path):
    """The gallery package sits beside the core; Discover indexes the core alone."""
    from catalog_server.packages import GalleryListing, build_gallery_package

    catalog = make_catalog(tmp_path)
    package = build_gallery_package(
        [
            GalleryListing(
                "itch",
                "creator/game",
                "2026-12-01T00:00:00Z",
                ("https://img.itch.zone/s/indexed.png",),
            )
        ],
        str(tmp_path / "pkg"),
    )
    assert package is not None
    packages = Path(catalog).parent / "catalog-packages"
    packages.mkdir()
    import lzma

    (packages / "gallery.db").write_bytes(
        lzma.decompress(Path(package.path).read_bytes())
    )
    target = tmp_path / "index.sqlite"
    with_package = build_index(catalog, target, catalog_sha256="abc")
    data = target.read_bytes()
    assert b"img.itch.zone" not in data and b"gallery" not in data
    (packages / "gallery.db").unlink()
    without = build_index(catalog, tmp_path / "index2.sqlite", catalog_sha256="abc")
    assert with_package.entries == without.entries


# configure-metadata-preferences: global field orders reach Discover cards.


def test_card_fields_follow_global_field_orders(tmp_path: Path) -> None:
    target = tmp_path / "ordered-index.db"
    orders = {"title": ["vndb"]}
    _ = build_index(
        make_catalog(tmp_path), target, catalog_sha256="abc", field_orders=orders
    )
    card = _games(target)["dlsite:RJ01234567"]
    # The title order prefers VNDB; the developer keeps the automatic order.
    assert (card["title"], card["developer"]) == ("VN Title", "Circle EN")
    assert index_is_current(target, "abc", (), orders)
    assert not index_is_current(target, "abc")
    assert not index_is_current(target, "abc", (), {"title": ["dlsite"]})
    # Orders of fields a card does not show never make the index stale.
    assert index_is_current(target, "abc", (), {**orders, "overview": ["vndb"]})


def test_index_without_order_meta_is_current_for_automatic_orders(
    index: Path,
) -> None:
    with closing(sqlite3.connect(index)) as conn, conn:
        _ = conn.execute("DELETE FROM meta WHERE key = 'field_orders'")
    assert index_is_current(index, "abc")
    assert not index_is_current(index, "abc", (), {"title": ["vndb"]})


def test_index_lifecycle_rebuilds_when_an_order_changes(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    orders: dict[str, list[str]] = {}
    manager = catalog_discover.DiscoverIndex(
        str(data), enabled=lambda: True, field_orders=lambda: orders
    )
    assert manager.ensure(catalog, "sha-1") is True
    assert manager.ensure(catalog, "sha-1") is False
    orders["title"] = ["vndb"]
    assert not manager.is_current("sha-1")
    assert manager.ensure(catalog, "sha-1") is True
    assert _games(manager.path)["dlsite:RJ01234567"]["title"] == "VN Title"


def test_cards_and_library_choose_alike_and_keep_library_exceptions() -> None:
    from core.sources.base import SourceRef
    from core.sources.resolve import choose

    entries = [
        catalog_discover.Entry(
            site="dlsite", id="RJ01", title="DL", developer="Circle"
        ),
        catalog_discover.Entry(site="vndb", id="v1", title="VN", developer="VN Dev"),
    ]
    refs = [SourceRef("dlsite", "RJ01", ""), SourceRef("vndb", "v1", "")]
    values = {
        "dlsite": {"title": "DL", "developer": "Circle"},
        "vndb": {"title": "VN", "developer": "VN Dev"},
    }
    for orders in ({}, {"title": ["vndb"]}, {"developer": ["vndb", "dlsite"]}):
        card = catalog_discover.card_fields(entries, orders)
        library = choose({}, refs, values, orders=orders)
        assert (card["title"], card["developer"]) == (
            library["title"],
            library["developer"],
        )
    # A library game's own choice is its exception; the card keeps the order.
    orders = {"title": ["vndb"]}
    exception = {"metadata_field_choices": {"title": "dlsite"}}
    assert choose(exception, refs, values, orders=orders)["title"] == "DL"
    assert catalog_discover.card_fields(entries, orders)["title"] == "VN"


def test_add_game_draft_follows_the_global_order() -> None:
    from core.game_lookup import combined_thread_entry

    f95 = {"thread_id": 1, "title": "F95 Name", "developer": "F95 Dev"}
    lc = {"thread_id": 2, "title": "LC Name", "developer": "LC Dev", "tier": "Free"}
    assert combined_thread_entry(dict(f95), dict(lc), field_orders={})["title"] == (
        "F95 Name"
    )
    draft = combined_thread_entry(dict(f95), dict(lc), field_orders={"title": ["lc"]})
    assert (draft["title"], draft["developer"]) == ("LC Name", "F95 Dev")


# redesign-game-source-management: a preferred provider turned off on this
# device stays hidden; the card shows the fallback and keeps no value of it.


def test_a_preferred_provider_turned_off_gives_the_fallback_only(
    tmp_path: Path,
) -> None:
    target = tmp_path / "off-index.db"
    orders = {"title": ["vndb"]}
    catalog = make_catalog(tmp_path)
    _ = build_index(
        catalog,
        target,
        catalog_sha256="abc",
        sites_off=("vndb",),
        field_orders=orders,
    )
    automatic = tmp_path / "automatic-index.db"
    _ = build_index(catalog, automatic, catalog_sha256="abc", sites_off=("vndb",))
    card = _games(target)["dlsite:RJ01234567"]
    # The fallback is the automatic choice; nothing of VNDB is stored.
    assert card["title"] != "VN Title"
    assert card["title"] == _games(automatic)["dlsite:RJ01234567"]["title"]
    assert card["developer"] == "Circle EN"
    assert b"VN Title" not in target.read_bytes()
    # The saved order is kept: turning VNDB on again uses it.
    assert index_is_current(target, "abc", ("vndb",), orders)


# --- Hidden list ---------------------------------------------------------------

# Two more groups with developer names in several spellings, and a game that
# only states the DLsite work of another group.
HIDDEN_SQL = """
    INSERT INTO f95_threads (thread_id, title, creator, version, ts, prefixes, tags,
      url, first_seen, last_seen) VALUES
      (500, 'Bundle', 'Norn/Miel/Cybele', '1', 1500000000, '[]', '[11]', 'https://f95zone.to/threads/500/', '', ''),
      (501, 'Miel Game', 'Miel', '1', 1500000001, '[]', '[]', 'https://f95zone.to/threads/501/', '', ''),
      (502, 'Miel Two', 'MIEL', '1', 1500000002, '[]', '[]', 'https://f95zone.to/threads/502/', '', ''),
      (503, 'Miel Three', 'Miel', '1', 1500000003, '[]', '[]', 'https://f95zone.to/threads/503/', '', '');
    INSERT INTO steam_apps (app_id, title, developers, url, first_seen, last_seen) VALUES
      (900, 'Steam Pair', '["Left Dev", "Right Dev"]', 'https://store.steampowered.com/app/900/', '', '');
    INSERT INTO game_groups (src, id, group_key) VALUES
      ('f95', '500', 'f95:500'), ('f95', '501', 'f95:501'), ('f95', '502', 'f95:502'),
      ('f95', '503', 'f95:503'), ('steam', '900', 'steam:900');
"""


def _hidden_index(
    tmp_path: Path, sql: str = HIDDEN_SQL, sites_off: tuple[str, ...] = ()
) -> Path:
    catalog = make_catalog(tmp_path)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.executescript(sql)
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index, catalog_sha256="abc", sites_off=sites_off)
    return index


def _hidden(
    *games: str, developers: tuple[str, ...] = (), tags: tuple[str, ...] = ()
) -> HiddenList:
    return discover_hidden.normalize(
        {
            "games": [{"title": f"Hidden {i}", "ids": [i]} for i in games],
            "developers": list(developers),
            "tags": list(tags),
        }
    )


def _search_hidden(
    index: Path, hidden: HiddenList, **params: object
) -> dict[str, object]:
    return catalog_discover.search(
        index, catalog_discover.parse_query(params), hidden=hidden
    )


def _hidden_by(index: Path, hidden: HiddenList) -> set[str]:
    """The keys a list hides; the shown page and the counts must agree."""
    shown = _search_hidden(index, hidden)
    everything = _search_hidden(index, hidden, show_hidden=True)
    keys = set(_keys(everything)) - set(_keys(shown))
    games = cast(list[dict[str, object]], everything["games"])
    assert {str(game["key"]) for game in games if game.get("hidden")} == keys
    assert not any("hidden" in game for game in cast(list[dict], shown["games"]))
    assert everything["hidden_total"] == shown["hidden_total"] == len(keys)
    assert everything["total"] == len(games)
    assert shown["total"] == len(games) - len(keys)
    assert catalog_discover.hidden_match_count(index, hidden) == len(keys)
    return keys


def _developers(index: Path) -> dict[str, tuple[str, int]]:
    with closing(sqlite3.connect(index)) as conn:
        return {
            str(dev): (str(name), int(count))
            for dev, name, count in conn.execute(
                "SELECT dev, name, count FROM developer_names"
            ).fetchall()
        }


def test_developer_tables_hold_the_names_of_every_listing(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    names = _developers(index)
    # Two DLsite names and one VNDB name of one group.
    assert {"circle en", "サークル", "vn dev"} <= set(names)
    # The most frequent spelling, and one count per game.
    assert names["miel"] == ("Miel", 3)
    # F95 and LC threads of one group name it once each: one game.
    assert names["echodev"] == ("EchoDev", 1)
    # Both names of the LC listing: the thread page's and the feed's.
    assert {"lc studio", "lcdev"} <= set(names)
    # A Steam entry shows its developers as one text; each is a name too.
    assert {"left dev", "right dev", "left dev right dev"} <= set(names)
    # Hiding the shown developer always matches the card itself.
    with closing(sqlite3.connect(index)) as conn:
        rows = conn.execute("SELECT key, developer FROM games").fetchall()
        pairs = set(conn.execute("SELECT key, dev FROM developers").fetchall())
    assert all((key, developer_key(name)) in pairs for key, name in rows if name)


def test_developer_tables_leave_out_a_turned_off_site(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path, sites_off=("vndb", "lc"))
    names = _developers(index)
    assert "vn dev" not in names and "lcdev" not in names
    assert "circle en" in names


def test_an_index_of_the_layout_before_is_not_current(tmp_path: Path) -> None:
    index = tmp_path / "discover-index.db"
    lifecycle = catalog_discover.DiscoverIndex(str(tmp_path), enabled=lambda: True)
    catalog = make_catalog(tmp_path)
    _ = build_index(catalog, index, catalog_sha256="abc")
    with closing(sqlite3.connect(index)) as conn, conn:
        _ = conn.execute("UPDATE meta SET value = '10' WHERE key = 'format'")
    assert not index_is_current(index, "abc")
    # Until the rebuild, Discover is loading instead of failing on the file.
    assert not lifecycle.ready()
    assert lifecycle.ensure(catalog, "abc") is True
    assert lifecycle.ready() and index_is_current(index, "abc")


def test_a_hidden_game_matches_its_own_listings_only(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path, HIDDEN_SQL + SHARED_ITCH_LINK_SQL)
    # Any own listing matches the card, in any letter case.
    assert _hidden_by(index, _hidden("lc:300")) == {"f95:100"}
    assert _hidden_by(index, _hidden("vndb:V77")) == {"dlsite:RJ01234567"}
    # F95 thread 100 and the Ryuugames post only state this work.
    assert _hidden_by(index, _hidden("dlsite:rj01234567")) == {"dlsite:RJ01234567"}
    # Threads 100 and 200 only mention these store pages.
    assert _hidden_by(index, _hidden("itch:dev/game-a", "steam:943700")) == set()
    assert _hidden_by(index, _hidden("f95:999999", "other:1")) == set()


def test_a_hidden_game_stays_hidden_when_its_group_changes(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path, "")
    hidden = _hidden("dlsite:RJ01234567")
    assert _hidden_by(index, hidden) == {"dlsite:RJ01234567"}
    later = tmp_path / "later"
    later.mkdir()
    index = _hidden_index(
        later,
        "UPDATE game_groups SET group_key = 'f95:200' "
        "WHERE group_key = 'dlsite:RJ01234567'",
    )
    assert _hidden_by(index, hidden) == {"f95:200"}


def test_a_hidden_developer_matches_whole_names(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    assert _hidden_by(index, _hidden(developers=("Miel",))) == {
        "f95:501",
        "f95:502",
        "f95:503",
    }
    # A name the card does not show, from its VNDB listing.
    assert _hidden_by(index, _hidden(developers=("vn dev",))) == {"dlsite:RJ01234567"}
    assert _hidden_by(index, _hidden(developers=("Left Dev, Right Dev",))) == {
        "steam:900"
    }


def test_a_hidden_tag_matches_both_forum_spellings(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    for spelling in ("big tits", "big-tits"):
        assert _hidden_by(index, _hidden(tags=(spelling,))) == {"f95:100", "lc:400"}
    assert _hidden_by(index, _hidden(tags=("tits", "unknown tag"))) == set()


def test_hidden_reasons_name_each_entry(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    hidden = _hidden("lc:300", developers=("ECHODEV",), tags=("Sandbox", "big-tits"))
    found = _search_hidden(index, hidden, search="echo park", show_hidden=True)
    reasons = cast(list[dict[str, object]], found["games"])[0]["hidden"]
    assert reasons == [
        {"kind": "game", "value": "lc:300", "label": "Hidden lc:300"},
        {"kind": "developer", "value": "ECHODEV", "label": "ECHODEV"},
        {"kind": "tag", "value": "Sandbox", "label": "Sandbox"},
        {"kind": "tag", "value": "big-tits", "label": "big-tits"},
    ]
    card = catalog_discover.game_card(index, "f95:100", hidden=hidden)
    assert card is not None and card["hidden"] == reasons
    card = catalog_discover.game_card(index, "f95:200", hidden=hidden)
    assert card is not None and "hidden" not in card


def test_hidden_games_and_filters_and_paging(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    hidden = _hidden("f95:501", tags=("big tits",))
    shown = _search_hidden(index, hidden, limit=3, sort="title")
    total = cast(int, shown["total"])
    assert (total, shown["hidden_total"], shown["next_offset"]) == (8, 3, 3)
    keys: list[str] = []
    offset: object = 0
    while offset is not None:
        page = _search_hidden(index, hidden, limit=3, sort="title", offset=offset)
        keys += _keys(page)
        offset = page["next_offset"]
    assert len(keys) == len(set(keys)) == total
    # The counts follow the filters of the query.
    found = _search_hidden(index, hidden, include_tags=["big tits"])
    assert (found["total"], found["hidden_total"], found["games"]) == (0, 2, [])
    found = _search_hidden(index, hidden, search="miel game", show_hidden=True)
    assert (found["total"], found["hidden_total"]) == (1, 1)
    # Without a list, nothing is hidden and the marker is off.
    found = _search_hidden(index, _hidden(), show_hidden=True)
    assert (found["total"], found["hidden_total"]) == (11, 0)


def test_a_full_hidden_list_works(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    hidden = _hidden(
        *(f"f95:{i}" for i in range(500, 500 + discover_hidden.GAMES_MAX)),
        developers=tuple(f"Dev {i}" for i in range(discover_hidden.DEVELOPERS_MAX)),
        tags=tuple(f"tag {i}" for i in range(discover_hidden.TAGS_MAX)),
    )
    assert len(hidden["games"]) == 5000
    assert _hidden_by(index, hidden) == {"f95:500", "f95:501", "f95:502", "f95:503"}


def test_search_developers(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    assert catalog_discover.search_developers(index, "MIEL") == [
        {"name": "Miel", "count": 3},
        {"name": "Norn/Miel/Cybele", "count": 1},
    ]
    names = [
        str(found["name"]) for found in catalog_discover.search_developers(index, "dev")
    ]
    assert "EchoDev" in names and "VN Dev" in names
    assert catalog_discover.search_developers(index, "  ") == []
    assert catalog_discover.search_developers(index, "%") == []


# --- Developer filter ------------------------------------------------------------


def _by(index: Path, *developers: object, **params: object) -> set[str]:
    return set(_keys(_search(index, developers=list(developers), **params)))


def test_developer_filter_matches_whole_names(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    miel = {"f95:501", "f95:502", "f95:503"}
    # Any spelling; "Norn/Miel/Cybele" is another, longer name.
    for spelling in ("Miel", "MIEL", " miel! ", "Mi\u00e9l"):
        assert _by(index, spelling) == miel
    assert _by(index, "Norn-Miel-Cybele") == {"f95:500"}
    assert _by(index, "Mie") == set()
    # Two names match either one.
    assert _by(index, "Miel", "Right Dev") == miel | {"steam:900"}


def test_developer_filter_does_not_read_titles(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    assert _by(index, "Bundle") == set()
    assert set(_search_keys(index, "bundle")) == {"f95:500"}


def test_developer_filter_reads_every_enabled_listing(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    # The card shows "Circle EN"; the VNDB listing names "VN Dev".
    assert _by(index, "vn dev") == _by(index, "Circle EN") == {"dlsite:RJ01234567"}
    # The shown text of a Steam card with two developers is a name too.
    assert _by(index, "Left Dev, Right Dev") == {"steam:900"}
    off = tmp_path / "off"
    off.mkdir()
    index = _hidden_index(off, sites_off=("vndb",))
    assert _by(index, "vn dev") == set()
    assert _by(index, "Circle EN") == {"dlsite:RJ01234567"}


def test_developer_filter_combines_with_search_filters_and_hidden_list(
    tmp_path: Path,
) -> None:
    index = _hidden_index(tmp_path)
    assert _by(index, "Miel", search="two") == {"f95:502"}
    assert _by(index, "Miel", include_sites=["dlsite"]) == set()
    found = _search_hidden(index, _hidden("f95:501"), developers=["Miel"])
    assert (found["total"], found["hidden_total"]) == (2, 1)
    assert set(_keys(found)) == {"f95:502", "f95:503"}
    found = _search_hidden(index, _hidden(developers=("Miel",)), developers=["MIEL"])
    assert (found["total"], found["hidden_total"]) == (0, 3)


@pytest.mark.parametrize("bad", ["Miel", 3, None, {"a": 1}, [None, 3, " ", ["Miel"]]])
def test_developer_filter_drops_wrong_types(index: Path, bad: object) -> None:
    assert catalog_discover.parse_query({"developers": bad}).developers == []
    assert _search(index, developers=bad)["total"] == _search(index)["total"]


# --- For you (add-for-you-sort) --------------------------------------------------

NOW = datetime(2026, 12, 25, tzinfo=UTC)


def _tagged_index(tmp_path: Path, untagged: int = 0) -> Path:
    catalog = make_catalog(tmp_path)
    add_tagged_games(catalog, untagged=untagged)
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index)
    return index


def _mine(id: int, thread: int = 0, **fields: object) -> LibraryGame:
    url = f"https://f95zone.to/threads/{thread}/" if thread else ""
    game = LibraryGame(id, f"Mine {id}", f95_url=url)
    return replace(game, **cast(dict, fields))


# Six role-playing games of the catalog, without tags of their own.
MINE = [_mine(number + 1, 1000 + number) for number in range(6)]


def _for_you(
    index: Path,
    games: list[LibraryGame] = MINE,
    hidden: HiddenList | None = None,
    choices: TasteChoices | None = None,
    **params: object,
) -> dict[str, object]:
    ranking = rank_for_you(index, games, choices or discover_taste.empty(), NOW)
    return catalog_discover.search(
        index,
        catalog_discover.parse_query({"sort": "for_you", **params}),
        catalog_discover.signal_identities(games),
        hidden=hidden,
        ranking=ranking,
    )


def _cards(result: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], result["games"])


def _reason(card: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], card["reason"])


def test_for_you_puts_fitting_games_first_and_leaves_out_owned_ones(
    tmp_path: Path,
) -> None:
    index = _tagged_index(tmp_path)
    result = _for_you(index)
    keys = _keys(result)
    # The user's games are matched by thread and leave the results.
    mine = {f"f95:{1000 + number}" for number in range(6)}
    assert not mine & set(keys)
    assert result["total"] == 200 + 6 - len(mine)
    assert all(key.startswith("f95:10") for key in keys[:94])
    first = _cards(result)[0]
    assert _reason(first)["kind"] == "tags"
    assert set(cast(list[str], _reason(first)["tags"])) <= set(FOR_YOU_TAGS["rpg"])
    assert first["library"] is None and "place" not in first and "tags" not in first
    # The query itself keeps the choice of the other sorts.
    query = catalog_discover.parse_query({"sort": "for_you"})
    _ = catalog_discover.search(index, query)
    assert query.hide_library is False


def test_for_you_uses_the_librarys_tags_first(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    corrected = [
        replace(game, tags="Dating Sim, romance, my own tag, School") for game in MINE
    ]
    keys = _keys(_for_you(index, corrected))
    assert all(key.startswith("f95:20") for key in keys[:90])
    # Tags that the catalog does not know leave the tags of the matched card.
    custom = [replace(game, tags="my own tag") for game in MINE]
    assert _keys(_for_you(index, custom)) == _keys(_for_you(index))


def test_for_you_takes_a_missing_developer_from_the_card(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    games = [
        *(_mine(number, tags="sandbox") for number in range(1, 6)),
        _mine(6, 501, favorite=True, tags="sandbox"),
    ]
    result = _for_you(index, games)
    cards = {str(card["key"]): card for card in _cards(result)}
    # Miel Two and Three have no tags; "MIEL" is the same developer.
    for key in ("f95:502", "f95:503"):
        assert _reason(cards[key]) == {
            "kind": "developer",
            "title": "Mine 6",
            "tags": [],
        }
    assert "reason" not in cards["f95:200"]


def test_for_you_with_search_filters_and_the_hidden_list(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    plain = _keys(_for_you(index))
    sims = _for_you(index, search="sim")
    assert sims["total"] == 100
    assert all(key.startswith("f95:20") for key in _keys(sims))
    animated = _for_you(index, include_tags=["animated"])
    assert animated["total"] == 100 - 3
    assert (
        _keys(animated)[:20]
        == [key for key in plain if int(key.split(":")[1]) % 2 == 1][:20]
    )
    hidden = _hidden(tags=("fantasy",))
    shown = _for_you(index, hidden=hidden)
    # 75 role-playing games have it, and the user has 5 of them.
    assert shown["hidden_total"] == 75 - 5
    left = [key for key in plain if key in set(_keys(shown))]
    assert left == [key for key in _keys(shown) if key in set(plain)]
    everything = _for_you(index, hidden=hidden, show_hidden=True)
    assert _keys(everything) == plain
    marked = [card for card in _cards(everything) if "hidden" in card]
    assert marked and all("reason" in card for card in marked)


def test_for_you_pages_have_no_overlap_or_gap(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path, untagged=30)
    ranking = rank_for_you(index, MINE, discover_taste.empty(), NOW)
    identities = catalog_discover.signal_identities(MINE)
    everything = [
        card
        for offset in range(0, 300, 35)
        for card in _cards(
            catalog_discover.search(
                index,
                catalog_discover.parse_query(
                    {"sort": "for_you", "limit": 35, "offset": offset}
                ),
                identities,
                ranking=ranking,
            )
        )
    ]
    keys = [str(card["key"]) for card in everything]
    assert len(keys) == len(set(keys)) == 200 + 30 + 6 - 6
    ranked = [key for key in ranking.keys if key in set(keys)]
    assert 0 < len(ranked) < len(keys)
    assert keys[: len(ranked)] == ranked
    assert all("reason" in card for card in everything[: len(ranked)])
    # The end of the list: no reason, the highest rated first.
    rest = everything[len(ranked) :]
    assert not any("reason" in card for card in rest)
    scores = [cast(float | None, card["score"]) or 0 for card in rest]
    assert scores == sorted(scores, reverse=True)


def test_for_you_with_too_little_data_shows_the_highest_rated(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    ranking = rank_for_you(index, [], discover_taste.empty(), NOW)
    assert ranking.keys == () and not ranking.taste.enough
    result = _for_you(index, [])
    assert _keys(result) == _keys(_search(index, sort="rating"))
    assert not any("reason" in card for card in _cards(result))
    boosted = _for_you(index, [], choices={"boost": ["Romance"], "ignore": []})
    assert _reason(_cards(boosted)[0]) == {
        "kind": "tags",
        "title": "",
        "tags": ["romance"],
    }


def test_for_you_with_an_index_without_tags(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index, sites_off=("f95", "lc"))
    games = [_mine(number, tags="rpg") for number in range(1, 9)]
    result = _for_you(index, games)
    assert _keys(result) == _keys(_search(index, sort="rating"))
    choices: TasteChoices = {"boost": ["rpg"], "ignore": ["sandbox"]}
    assert _for_you(index, games, choices=choices)["games"] == result["games"]


def test_other_sorts_have_no_reason(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    ranking = rank_for_you(index, MINE, discover_taste.empty(), NOW)
    for sort in catalog_discover.SORTS:
        if sort == "for_you":
            continue
        query = catalog_discover.parse_query({"sort": sort})
        result = catalog_discover.search(
            index, query, catalog_discover.signal_identities(MINE), ranking=ranking
        )
        assert not any("reason" in card for card in _cards(result))
        assert result["total"] == 206


def test_for_you_leaves_out_what_hide_library_games_hides(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    games = [
        _mine(1, 100),
        _mine(2, links=(("dlsite", "rj01234567"), ("other", "x"))),
        _mine(3, lc_url="https://lewdcorner.com/threads/only.400/"),
        # Removed games go too.
        _mine(-1, 1003, removed_uid="a"),
    ]
    keys = {
        str(card["key"])
        for offset in (0, 120)
        for card in _cards(_for_you(index, games, offset=offset))
    }
    same = {
        str(card["key"])
        for offset in (0, 120)
        for card in _cards(
            catalog_discover.search(
                index,
                catalog_discover.parse_query({"hide_library": True, "offset": offset}),
                catalog_discover.signal_identities(games),
            )
        )
    }
    assert keys == same
    assert not {"f95:100", "dlsite:RJ01234567", "lc:400", "f95:1003"} & keys


def test_taste_overview(tmp_path: Path) -> None:
    index = _tagged_index(tmp_path)
    choices: TasteChoices = {"boost": ["Harem", "future tag"], "ignore": ["fantasy"]}
    overview = taste_overview(
        index, MINE, choices, _hidden(tags=("Turn-based combat",)), NOW
    )
    tags = cast(list[dict[str, object]], overview["tags"])
    names = [tag["name"] for tag in tags]
    assert (overview["games"], overview["enough"]) == (6, True)
    assert "turn based combat" not in names
    # The changed tags are always there; one that does not count is last.
    assert {"harem", "future tag", "fantasy"} <= set(names)
    strengths = [cast(float, tag["strength"]) for tag in tags]
    assert strengths == sorted(strengths, reverse=True)
    assert strengths[-2:] == [0, 0]
    assert all(0 <= strength <= 1 for strength in strengths)
    assert {tag["key"] for tag in tags} >= {"rpg", "monsters", "harem", "futuretag"}


def test_taste_overview_shows_at_most_the_strongest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = _tagged_index(tmp_path)
    monkeypatch.setattr(catalog_discover, "TASTE_TAGS", 2)
    empty = _hidden()
    overview = taste_overview(index, MINE, discover_taste.empty(), empty, NOW)
    strongest = cast(list[dict[str, object]], overview["tags"])
    assert len(strongest) == 2 and strongest[0]["strength"] == 1
    overview = taste_overview(
        index, MINE, {"boost": [], "ignore": ["school"]}, empty, NOW
    )
    assert [tag["name"] for tag in cast(list[dict[str, object]], overview["tags"])] == [
        *(tag["name"] for tag in strongest),
        "school",
    ]


def test_kept_rankings() -> None:
    def inputs(
        *games: LibraryGame, index: int = 1, day: str = "2026-12-25", boost: str = ""
    ) -> RankingInputs:
        choices: TasteChoices = {"boost": [boost] if boost else [], "ignore": []}
        return RankingInputs((index, 1), list(games), choices, day)

    kept = KeptRankings()
    a, b, c = (Ranking((key,), Taste()) for key in "abc")
    gone = _mine(-1, removed_uid="u")
    library = [_mine(1), _mine(2)]
    first = kept.add(inputs(*library), a)
    second = kept.add(inputs(*library, gone), b)
    # A token keeps its order when the library changes.
    now = inputs(_mine(3), gone)
    assert kept.find(first, now) == (first, a)
    assert kept.find(second, now) == (second, b)
    for unknown in (None, "", "x", 5, [first], {"a": 1}):
        assert kept.find(unknown, now) is None
        # The same inputs do not need a new order.
        assert kept.find(unknown, inputs(*library, gone)) == (second, b)
    for other in (
        inputs(*library, gone, day="2026-12-26"),
        inputs(*library, gone, boost="rpg"),
    ):
        assert kept.find(None, other) is None
    # Stats turned off, or the game forgotten: that history is gone.
    assert kept.find(second, inputs(*library)) == (first, a)
    assert kept.find(second, now) is None
    # Two are kept, and none of another index.
    tokens = [kept.add(inputs(_mine(n)), c) for n in (8, 9)]
    assert kept.find(first, now) is None
    assert [kept.find(token, now) for token in tokens] == [(t, c) for t in tokens]
    assert kept.find(tokens[0], inputs(index=2)) is None
    assert kept.find(tokens[0], inputs()) is None


# --- Added dates -----------------------------------------------------------

DAY_2, DAY_3, DAY_4 = (f"2026-01-0{day}T06:00:22Z" for day in (2, 3, 4))
# Two entries of f95:100 and of dlsite:RJ01234567, and one of f95:200, lc:400,
# vndb:v88 and ryuugames:5.
ADDED_SQL = f"""
    UPDATE lc_threads SET first_seen = '{DAY_4}' WHERE thread_id = 300;
    UPDATE f95_threads SET first_seen = '{DAY_3}' WHERE thread_id = 200;
    UPDATE lc_threads SET first_seen = '{DAY_2}' WHERE thread_id = 400;
    UPDATE vndb_vns SET first_seen = '{DAY_4}' WHERE vn_id = 'v88';
"""


def _added_index(
    tmp_path: Path, sql: str = ADDED_SQL, sites_off: tuple[str, ...] = ()
) -> Path:
    return _hidden_index(tmp_path, sql, sites_off)


def _new(
    index: Path,
    after: str = FIRST_SEEN,
    hidden: HiddenList | None = None,
    identities: list[catalog_discover.LibraryIdentity] | None = None,
    **params: object,
) -> dict[str, object]:
    query = replace(catalog_discover.parse_query(params), added_after=after)
    return catalog_discover.search(index, query, identities or [], hidden=hidden)


def _added(index: Path) -> dict[str, object]:
    return {key: game["added_at"] for key, game in _games(index).items()}


def test_a_game_is_as_old_as_its_oldest_listing(tmp_path: Path) -> None:
    index = _added_index(tmp_path)
    assert _added(index) == {
        # The LC thread came later.
        "f95:100": FIRST_SEEN,
        "f95:200": DAY_3,
        "lc:400": DAY_2,
        "vndb:v88": DAY_4,
        "dlsite:RJ01234567": FIRST_SEEN,
        "ryuugames:5": FIRST_SEEN,
    }
    assert catalog_discover.added_until(index) == DAY_4


def test_only_enabled_listings_give_the_added_date(tmp_path: Path) -> None:
    index = _added_index(tmp_path, sites_off=("f95", "vndb"))
    assert _added(index)["f95:100"] == DAY_4
    # "Everything is seen" also covers the sites that are turned off.
    sql = ADDED_SQL.replace(DAY_4, DAY_2)
    (tmp_path / "off").mkdir()
    index = _added_index(tmp_path / "off", sql, ("f95", "vndb"))
    assert max(cast(list[str], list(_added(index).values()))) == DAY_2
    assert catalog_discover.added_until(index) == DAY_3


def test_a_removed_listing_gives_no_added_date(tmp_path: Path) -> None:
    index = _added_index(
        tmp_path,
        ADDED_SQL + "UPDATE f95_threads SET removed_at = 'x' WHERE thread_id = 100;",
    )
    assert _added(index)["f95:100"] == DAY_4


def test_a_table_without_dates(tmp_path: Path) -> None:
    index = _added_index(
        tmp_path, ADDED_SQL + "ALTER TABLE vndb_vns DROP COLUMN first_seen;"
    )
    added = _added(index)
    assert added["vndb:v88"] == ""
    assert added["dlsite:RJ01234567"] == FIRST_SEEN
    # A game without a date is never new.
    assert set(_keys(_new(index))) == {"f95:200", "lc:400"}


@pytest.mark.parametrize("value", ["''", "'2026-01-01'", "'soon'"])
def test_a_catalog_without_any_date(tmp_path: Path, value: str) -> None:
    tables = ("f95_threads", "lc_threads", "dlsite_works", "vndb_vns", "ryuu_posts")
    index = _added_index(
        tmp_path,
        "".join(f"UPDATE {table} SET first_seen = {value};" for table in tables),
    )
    assert set(_added(index).values()) == {""}
    assert catalog_discover.added_until(index) == ""
    assert catalog_discover.added_until(tmp_path / "missing.db") == ""


def test_the_added_sort(tmp_path: Path) -> None:
    index = _added_index(tmp_path)
    result = _search(index, sort="added")
    assert _keys(result) == [
        "vndb:v88",
        "f95:200",
        "lc:400",
        # The same time: by title.
        "f95:100",
        "dlsite:RJ01234567",
        "ryuugames:5",
    ]
    assert [card["added_at"] for card in _cards(result)][:2] == [DAY_4, DAY_3]


def test_new_games_and_the_seen_date(tmp_path: Path) -> None:
    index = _added_index(tmp_path)
    result = _new(index)
    assert set(_keys(result)) == {"vndb:v88", "f95:200", "lc:400"}
    assert (result["total"], result["next_offset"]) == (3, None)
    # A game added exactly at the seen date is seen.
    assert _keys(_new(index, DAY_2, sort="added")) == ["vndb:v88", "f95:200"]
    assert _keys(_new(index, DAY_4)) == []
    assert _new(index, DAY_4)["total"] == 0
    # The page cannot send a date.
    assert catalog_discover.parse_query({"added_after": DAY_2}).added_after == ""


def test_new_games_with_search_filters_and_sorts(tmp_path: Path) -> None:
    index = _added_index(tmp_path)
    assert _keys(_new(index, search="solo")) == ["f95:200"]
    assert _keys(_new(index, search="echo")) == []
    assert _keys(_new(index, include_sites=["lc"])) == ["lc:400"]
    assert _keys(_new(index, statuses=["ongoing"])) == ["f95:200"]
    orders = {
        "updated": ["lc:400", "f95:200", "vndb:v88"],
        "rating": ["lc:400", "vndb:v88", "f95:200"],
        "released": ["lc:400", "vndb:v88", "f95:200"],
        "title": ["lc:400", "vndb:v88", "f95:200"],
        "added": ["vndb:v88", "f95:200", "lc:400"],
        "for_you": ["lc:400", "vndb:v88", "f95:200"],
    }
    assert set(orders) == set(catalog_discover.SORTS)
    for sort, keys in orders.items():
        assert _keys(_new(index, sort=sort)) == keys, sort
    first = _new(index, sort="added", limit=2)
    assert (first["total"], first["next_offset"]) == (3, 2)
    second = _new(index, sort="added", limit=2, offset=2)
    assert _keys(first) + _keys(second) == orders["added"]
    assert second["next_offset"] is None


def test_new_games_with_the_hidden_list_and_the_library(tmp_path: Path) -> None:
    index = _added_index(tmp_path)
    hidden = _hidden("f95:200", "f95:100")
    result = _new(index, hidden=hidden, sort="title")
    # The hidden game that is not new does not count.
    assert (result["total"], result["hidden_total"]) == (2, 1)
    assert _keys(result) == ["lc:400", "vndb:v88"]
    shown = _new(index, hidden=hidden, sort="title", show_hidden=True)
    assert shown["total"] == 3 and _keys(shown)[-1] == "f95:200"
    mine: list[catalog_discover.LibraryIdentity] = [("lc", "400", 1, 2)]
    result = _new(index, identities=mine, hide_library=True, sort="title")
    assert _keys(result) == ["vndb:v88", "f95:200"]
    assert result["total"] == 2

    empty = discover_hidden.empty()
    count = catalog_discover.new_game_count
    assert count(index, FIRST_SEEN, DAY_4, empty) == 3
    assert count(index, FIRST_SEEN, DAY_4, hidden) == 2
    assert count(index, FIRST_SEEN, DAY_3, empty) == 2
    assert count(index, DAY_3, DAY_3, empty) == 0


def test_new_games_for_you(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    add_tagged_games(catalog)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        # New: 20 role-playing games, 10 dating sims and a game without tags.
        _ = conn.execute(
            "UPDATE f95_threads SET first_seen = ? WHERE thread_id BETWEEN 1020 "
            + "AND 1039 OR thread_id BETWEEN 2000 AND 2009 OR thread_id = 200",
            (DAY_2,),
        )
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index)
    ranking = rank_for_you(index, MINE, discover_taste.empty(), NOW)

    def page(offset: int, limit: int) -> dict[str, object]:
        params = {"sort": "for_you", "offset": offset, "limit": limit}
        return catalog_discover.search(
            index,
            replace(catalog_discover.parse_query(params), added_after=FIRST_SEEN),
            catalog_discover.signal_identities(MINE),
            ranking=ranking,
        )

    everything = page(0, 120)
    keys = _keys(everything)
    assert everything["total"] == len(keys) == 31
    order = [key for key in _keys(_for_you(index)) if key in set(keys)]
    assert keys[: len(order)] == order
    assert all(key.startswith("f95:10") for key in keys[:20])
    assert keys[-1] == "f95:200"
    assert _keys(page(0, 25)) + _keys(page(25, 25)) == keys


# --- Marks on forum pages ----------------------------------------------------

THREADS = [
    ("f95", "100"),
    ("lc", "300"),
    ("f95", "200"),
    ("lc", "400"),
    ("f95", "501"),
    ("f95", "999999"),
]


def _marks(
    index: Path,
    hidden: HiddenList | None = None,
    identities: list[catalog_discover.LibraryIdentity] | None = None,
) -> dict[str, catalog_discover.ThreadMark]:
    found = catalog_discover.thread_marks(
        index, THREADS, identities or [], hidden or _hidden()
    )
    return {":".join(thread): mark for thread, mark in found.items()}


def _reasons(index: Path, hidden: HiddenList) -> dict[str, list[str]]:
    return {
        thread: [f"{reason['kind']}:{reason['label']}" for reason in mark.hidden]
        for thread, mark in _marks(index, hidden).items()
    }


def test_thread_marks_name_the_hidden_reasons(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    # Both threads of a group are one game.
    assert _reasons(index, _hidden("lc:300")) == {
        "f95:100": ["game:Hidden lc:300"],
        "lc:300": ["game:Hidden lc:300"],
    }
    assert _reasons(index, _hidden(developers=("miel",))) == {
        "f95:501": ["developer:miel"]
    }
    # "sandbox" is an F95 tag, "lc-only-tag" one of LC only.
    for tag in ("sandbox", "lc-only-tag"):
        assert _reasons(index, _hidden(tags=(tag,))) == {
            "f95:100": [f"tag:{tag}"],
            "lc:300": [f"tag:{tag}"],
        }
    assert _reasons(index, _hidden(tags=("big tits",))).keys() == {
        "f95:100",
        "lc:300",
        "lc:400",
    }


def test_thread_marks_name_every_reason_once(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    hidden = _hidden(
        "f95:100", "f95:200", developers=("EchoDev",), tags=("sandbox", "big-tits")
    )
    assert _reasons(index, hidden)["f95:100"] == [
        "game:Hidden f95:100",
        "developer:EchoDev",
        "tag:sandbox",
        "tag:big-tits",
    ]
    assert set(_marks(index, hidden)["f95:100"].hidden[0]) == {"kind", "label"}


def test_thread_marks_need_the_cards_own_thread(tmp_path: Path) -> None:
    # The LC post of thread 400 states F95 thread 200.
    index = _hidden_index(
        tmp_path,
        HIDDEN_SQL
        + """
        UPDATE lc_thread_details SET external_ids = '{"f95": [{"id": "200"}]}'
        WHERE thread_id = 400;
        """,
    )
    with closing(sqlite3.connect(index)) as conn, conn:
        _ = conn.execute(
            "INSERT OR IGNORE INTO entry_ids VALUES ('f95', '200', 'lc:400')"
        )
    assert _reasons(index, _hidden("lc:400")) == {"lc:400": ["game:Hidden lc:400"]}


def test_thread_marks_find_a_library_game_by_its_partner_thread(
    tmp_path: Path,
) -> None:
    index = _hidden_index(tmp_path)
    marks = _marks(index, identities=[("lc", "300", 7, 2), ("f95", "999999", 8, 2)])
    assert {thread: mark.game_id for thread, mark in marks.items()} == {
        "f95:100": 7,
        "lc:300": 7,
    }
    # The same rank rule as Discover's cards.
    marks = _marks(index, identities=[("lc", "300", 7, 0), ("f95", "100", 9, 1)])
    assert marks["lc:300"].game_id == 9


def test_thread_marks_with_a_turned_off_site(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path, sites_off=("lc",))
    # The library has the LC thread only; the F95 card still finds it.
    marks = _marks(index, _hidden(tags=("sandbox",)), [("lc", "300", 7, 2)])
    assert marks == {
        "f95:100": catalog_discover.ThreadMark(7, [{"kind": "tag", "label": "sandbox"}])
    }


def test_thread_marks_without_matches(tmp_path: Path) -> None:
    index = _hidden_index(tmp_path)
    assert _marks(index) == {}
    assert catalog_discover.thread_marks(index, [], [], _hidden("f95:100")) == {}


# --- Languages (filter-discover-by-language) ---------------------------------


def _languages_index(
    tmp_path: Path, extra: str = "", sites_off: tuple[str, ...] = ()
) -> Path:
    return _hidden_index(tmp_path, LANGUAGES_SQL + extra, sites_off)


def _languages(index: Path) -> dict[str, object]:
    return {key: game["languages"] for key, game in _games(index).items()}


def _language_keys(index: Path, *names: str, **params: object) -> set[str]:
    return set(_keys(_search(index, languages=list(names), **params)))


def test_a_game_has_the_languages_of_all_its_listings(tmp_path: Path) -> None:
    assert _languages(_languages_index(tmp_path)) == {
        # F95: Japanese is only the voice. LewdCorner adds German.
        "f95:100": "|English|German|",
        # DLsite and VNDB.
        "dlsite:RJ01234567": "|Chinese|English|Japanese|",
        "f95:200": "",
        "lc:400": "",
        "vndb:v88": "|Korean|",
        "ryuugames:5": "|English|Japanese|",
        # Not Japanese, which has only audio.
        "steam:900": "|English|Spanish|",
        "itch:dev/pack": "",
        "animesharing:700": "|English|Korean|",
        "animesharing:701": "|Japanese|",
    }


def test_a_turned_off_site_gives_no_language(tmp_path: Path) -> None:
    index = _languages_index(tmp_path, sites_off=("lc", "vndb"))
    languages = _languages(index)
    assert languages["f95:100"] == "|English|"
    assert languages["dlsite:RJ01234567"] == "|Chinese|Japanese|"
    names = cast(list[dict[str, object]], catalog_discover.filters(index)["languages"])
    assert {str(item["name"]) for item in names}.isdisjoint({"German"})


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ('\'["ja", "en"]\'', "|English|Japanese|"),
        # Not read yet, none given, and unreadable: the original language.
        ("NULL", "|Japanese|"),
        ("'[]'", "|Japanese|"),
        ("'{'", "|Japanese|"),
    ],
)
def test_vndb_falls_back_to_the_original_language(
    tmp_path: Path, stored: str, expected: str
) -> None:
    index = _languages_index(
        tmp_path,
        f"UPDATE vndb_vns SET olang = 'ja', languages = {stored} WHERE vn_id = 'v88';",
    )
    assert _languages(index)["vndb:v88"] == expected


def test_a_catalog_without_the_language_columns(tmp_path: Path) -> None:
    columns = {
        "f95_thread_details": ("languages", "language"),
        "lc_thread_details": ("languages", "language"),
        "dlsite_works": ("languages",),
        "vndb_vns": ("languages", "olang"),
        "ryuu_posts": ("language",),
        "steam_apps": ("languages",),
        "animesharing_threads": ("language", "title_languages"),
    }
    index = _languages_index(
        tmp_path,
        "".join(
            f"ALTER TABLE {table} DROP COLUMN {name};"
            for table, names in columns.items()
            for name in names
        ),
    )
    assert set(_languages(index).values()) == {""}
    filters = catalog_discover.filters(index)
    assert filters["languages"] == [] and filters["unknown_language_count"] == 10


def test_a_catalog_from_before_vndbs_available_languages(tmp_path: Path) -> None:
    index = _languages_index(tmp_path, "ALTER TABLE vndb_vns DROP COLUMN languages;")
    assert _languages(index)["vndb:v88"] == "|Korean|"
    assert _languages(index)["dlsite:RJ01234567"] == "|Chinese|Japanese|"


def test_language_filter(tmp_path: Path) -> None:
    index = _languages_index(tmp_path)
    english = {
        "f95:100",
        "dlsite:RJ01234567",
        "ryuugames:5",
        "steam:900",
        "animesharing:700",
    }
    assert _language_keys(index, "English") == english
    # Any of the picked languages.
    assert _language_keys(index, "English", "Korean") == {*english, "vndb:v88"}
    assert _language_keys(index, "Hungarian") == set()
    # The total counts every page.
    first = _search(index, languages=["English"], limit=3)
    assert first["total"] == 5 and first["next_offset"] == 3
    second = _search(index, languages=["English"], limit=3, offset=3)
    assert second["next_offset"] is None
    assert {*_keys(first), *_keys(second)} == english


def test_unknown_languages(tmp_path: Path) -> None:
    index = _languages_index(tmp_path)
    unknown = {"f95:200", "lc:400", "itch:dev/pack"}
    assert _language_keys(index, "German", unknown_language=True) == {
        "f95:100",
        *unknown,
    }
    # Without a language the choice does nothing.
    everything = set(_keys(_search(index)))
    assert _language_keys(index, unknown_language=True) == everything
    assert len(everything) == 10


def test_language_filter_with_other_filters(tmp_path: Path) -> None:
    index = _languages_index(tmp_path)
    assert _language_keys(index, "English", search="echo") == {"f95:100"}
    assert _language_keys(index, "English", statuses=["completed"]) == {"f95:100"}
    assert _language_keys(index, "English", exclude_tags=["sandbox"]) == {
        "dlsite:RJ01234567",
        "ryuugames:5",
        "steam:900",
        "animesharing:700",
    }
    # The "or unknown" stays inside the language filter.
    assert _language_keys(
        index, "English", unknown_language=True, include_sites=["lc"]
    ) == {"f95:100", "lc:400"}
    assert _language_keys(
        index, "English", unknown_language=True, engines=["Unity"]
    ) == {"f95:200"}


@pytest.mark.parametrize("sort", list(catalog_discover.SORTS))
def test_language_filter_with_every_sort(tmp_path: Path, sort: str) -> None:
    index = _languages_index(tmp_path)
    everything = _keys(_search(index, sort=sort))
    picked = _keys(_search(index, sort=sort, languages=["Japanese"]))
    wanted = {"dlsite:RJ01234567", "ryuugames:5", "animesharing:701"}
    assert picked == [key for key in everything if key in wanted]


def test_language_filter_with_the_hidden_list(tmp_path: Path) -> None:
    index = _languages_index(tmp_path)
    hidden = _hidden("steam:900", "f95:200")
    result = _search_hidden(index, hidden, languages=["English"])
    assert "steam:900" not in _keys(result)
    assert (result["total"], result["hidden_total"]) == (4, 1)
    result = _search_hidden(index, hidden, languages=["English"], show_hidden=True)
    assert "steam:900" in _keys(result) and result["total"] == 5


def test_language_filter_for_you(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path)
    add_tagged_games(catalog)
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.execute(
            "INSERT INTO f95_thread_details (thread_id, fetched_at, status, languages) "
            + "SELECT thread_id, '', 'ok', CASE thread_id % 3 WHEN 0 THEN "
            + "'[\"English\"]' WHEN 1 THEN '[\"Russian\"]' ELSE '[]' END "
            + "FROM f95_threads WHERE thread_id >= 1000"
        )
    index = tmp_path / "discover-index.db"
    _ = build_index(catalog, index)
    everything = _keys(_for_you(index, limit=120))
    english = _for_you(index, languages=["English"], limit=120)
    assert (
        _keys(english)[:20]
        == [key for key in everything if int(key.partition(":")[2]) % 3 == 0][:20]
    )
    assert _reason(_cards(english)[0])
    # 1000 to 1099 and 2000 to 2099, without the two owned ones of 1000 to 1005.
    assert english["total"] == 33 + 33 - 2
    unknown = _for_you(index, languages=["English"], unknown_language=True)
    # Two more owned ones, and the six games of the base catalog.
    assert unknown["total"] == 64 + 33 + 34 - 2 + 6


def test_parse_query_reads_languages() -> None:
    parse = catalog_discover.parse_query
    query = parse(
        {
            "languages": ["English", " Korean ", "English", "english", "Klingon", 3],
            "unknown_language": True,
        }
    )
    assert query.languages == ["English", "Korean"] and query.unknown_language
    for bad in ("English", {"English": 1}, None, 3):
        query = parse({"languages": bad, "unknown_language": "true"})
        assert query.languages == [] and query.unknown_language is False


def test_only_unknown_names_filter_nothing(tmp_path: Path) -> None:
    index = _languages_index(tmp_path)
    assert _search(index, languages=["Klingon", "%"])["total"] == 10


def test_filters_list_the_most_common_languages_first(tmp_path: Path) -> None:
    filters = catalog_discover.filters(_languages_index(tmp_path))
    assert filters["languages"] == [
        {"name": "English", "count": 5},
        {"name": "Japanese", "count": 3},
        {"name": "Korean", "count": 2},
        {"name": "Chinese", "count": 1},
        {"name": "German", "count": 1},
        {"name": "Spanish", "count": 1},
    ]
    assert filters["unknown_language_count"] == 3
