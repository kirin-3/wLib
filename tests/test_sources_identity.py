# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import closing

from core import database
from core.sources.base import SourceRef
from core.sources.identity import (
    game_identities,
    game_identities_for,
    has_identity,
    identity_sites,
)


def _keys(refs: list[SourceRef]) -> list[str]:
    return [ref.key for ref in refs]


def test_all_identities_in_provider_order():
    game = {
        "f95_url": "https://f95zone.to/threads/game.100/",
        "lc_url": "https://lewdcorner.com/threads/game.200/",
        "lc_mode": "off",
        "links": [
            {
                "source": "ryuugames",
                "id": "77",
                "url": "https://www.ryuugames.com/?p=77",
            },
            {"source": "patreon", "id": "dev", "url": "https://www.patreon.com/dev"},
            {
                "source": "steam",
                "id": "123",
                "url": "https://store.steampowered.com/app/123/",
            },
            {
                "source": "dlsite",
                "id": "RJ01",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html",
            },
        ],
    }
    refs = game_identities(game)
    # LC mode Off still lists the LC thread; Patreon is no provider.
    assert _keys(refs) == [
        "f95:100",
        "lc:200",
        "dlsite:RJ01",
        "ryuugames:77",
        "steam:123",
    ]
    assert refs[0].url == "https://f95zone.to/threads/game.100/"
    assert identity_sites(game) == ["f95", "lc", "dlsite", "ryuugames", "steam"]
    assert has_identity(game, "lc") and not has_identity(game, "vndb")


def test_duplicate_site_keeps_the_first_and_invalid_urls_are_skipped():
    game = {
        "f95_url": "https://example.com/not-a-thread",
        "lc_url": "   ",
        "links": [
            {"source": "dlsite", "id": "", "url": "https://example.com/nothing"},
            {"source": "dlsite", "id": "RJ02", "url": ""},
            {"source": "dlsite", "id": "RJ03", "url": ""},
            {"source": "f95", "id": "999", "url": "https://f95zone.to/threads/999/"},
            "not a link",
        ],
    }
    refs = game_identities(game)
    assert _keys(refs) == ["dlsite:RJ02"]
    assert refs[0].url.endswith("RJ02.html")


def test_no_identities():
    assert game_identities({}) == []
    assert game_identities({"f95_url": None, "links": None}) == []


def test_identities_for_reads_columns_and_links():
    database.init_db()
    first = database.add_game(
        "One",
        "/one",
        "https://f95zone.to/threads/one.10/",
        lc_url="https://lewdcorner.com/threads/20/",
        lc_mode="off",
    )
    second = database.add_game("Two", "/two")
    assert first is not None and second is not None
    database.replace_game_links(
        second,
        "user",
        [
            {"source": "vndb", "id": "v5", "url": "https://vndb.org/v5"},
            {"source": "patreon", "id": "x", "url": "https://www.patreon.com/x"},
        ],
    )
    with closing(database.get_connection()) as conn:
        result = game_identities_for([first, second, 999], connection=conn)
    assert _keys(result[first]) == ["f95:10", "lc:20"]
    assert _keys(result[second]) == ["vndb:v5"]
    assert result[999] == []
    # No F95 or LC rows were added to the links.
    assert database.get_game_links(first) == []
