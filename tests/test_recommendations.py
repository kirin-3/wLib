# SPDX-License-Identifier: GPL-3.0-or-later
"""The "For you" scoring, with made-up libraries and catalogs."""

import math
import random
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

import pytest

from core import recommendations
from core.recommendations import (
    KnownGame,
    LibraryGame,
    Taste,
    build_taste,
    disliked,
    interest,
    rank,
    reason,
    reference_hours,
    strengths,
)

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)
TODAY = NOW.isoformat()
HOUR = 3600


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


# ── Interest ──


@pytest.mark.parametrize(
    ("game", "expected"),
    [
        (LibraryGame(1), 0.0),
        (LibraryGame(1, favorite=True), 0.8),
        (LibraryGame(1, completed=True), 0.5),
        (LibraryGame(1, rating=2.5), 0.0),
        (LibraryGame(1, rating=3), 0.0),
        (LibraryGame(1, rating=4), 0.5),
        (LibraryGame(1, rating=5), 1.0),
        # The reference is 5 hours: as much play as it, or more, is the most.
        (LibraryGame(1, playtime=5 * HOUR, last_played=TODAY), 0.8),
        (LibraryGame(1, playtime=500 * HOUR, last_played=TODAY), 0.8),
        (
            LibraryGame(1, playtime=HOUR, last_played=TODAY),
            0.8 * math.log(2) / math.log(6),
        ),
        # Two years or longer ago counts half, one year in between.
        (LibraryGame(1, playtime=5 * HOUR, last_played=_ago(365)), 0.6),
        (LibraryGame(1, playtime=5 * HOUR, last_played=_ago(730)), 0.4),
        (LibraryGame(1, playtime=5 * HOUR, last_played=_ago(5000)), 0.4),
        # An unknown or unreadable time counts half, a future one like today.
        (LibraryGame(1, playtime=5 * HOUR), 0.4),
        (LibraryGame(1, playtime=5 * HOUR, last_played="soon"), 0.4),
        (LibraryGame(1, playtime=5 * HOUR, last_played=_ago(-30)), 0.8),
        (LibraryGame(1, playtime=-5, last_played=TODAY), 0.0),
        # Signals add up and never pass 1.
        (LibraryGame(1, favorite=True, completed=True), 0.9),
        (
            LibraryGame(
                1, favorite=True, completed=True, playtime=HOUR * 9, last_played=TODAY
            ),
            0.98,
        ),
        # Disliked, whatever else is there.
        (LibraryGame(1, rating=2, playtime=40 * HOUR, last_played=TODAY), 0.0),
        (LibraryGame(1, rating=1, favorite=True), 0.0),
        (LibraryGame(1, archived=True, completed=True), 0.0),
        (LibraryGame(1, archived=True, rating=3.9), 0.0),
        # An archived game that the user likes.
        (LibraryGame(1, archived=True, favorite=True), 0.8),
        (LibraryGame(1, archived=True, rating=4), 0.5),
    ],
)
def test_interest(game: LibraryGame, expected: float) -> None:
    assert interest(game, 5.0, NOW) == pytest.approx(expected)


def test_a_time_without_an_offset_is_local_time() -> None:
    game = LibraryGame(1, playtime=5 * HOUR, last_played="2026-12-25 11:00:00")
    assert interest(game, 5.0, NOW) == pytest.approx(0.8, abs=0.001)


def test_disliked_games() -> None:
    assert disliked(LibraryGame(1, rating=2))
    assert disliked(LibraryGame(1, rating=1, archived=True, favorite=True))
    assert disliked(LibraryGame(1, archived=True))
    assert not disliked(LibraryGame(1))
    assert not disliked(LibraryGame(1, rating=2.25))
    assert not disliked(LibraryGame(1, archived=True, favorite=True))
    assert not disliked(LibraryGame(1, archived=True, rating=4))


def test_reference_hours_follow_the_users_play() -> None:
    def hours(*played: float) -> float:
        return reference_hours(
            LibraryGame(1, playtime=int(value * HOUR)) for value in played
        )

    assert hours() == 5
    assert hours(0, 0, 1) == 5
    assert hours(10, 20, 30, 40, 50) == 40
    # One endless game does not move it.
    assert hours(10, 10, 10, 10, 10, 300) == 10


# ── Made-up worlds ──

COMMON = ["male protagonist", "2dcg", "animated"]
GENRES = {
    "dating": ["dating sim", "romance", "school", "slice of life", "harem", "drama"],
    "rpg": ["rpg", "turn based", "fantasy", "monsters", "adventure", "loot"],
    "puzzle": ["puzzle", "match three", "logic", "timer", "cards", "minimal"],
    "sandbox": ["sandbox", "management", "city", "trading", "building", "farming"],
}


def _key(tag: str) -> str:
    return tag.replace(" ", "")


def _tags(rng: random.Random, genre: str) -> list[str]:
    """4 tags of the genre, 2 common ones and one of any other genre."""
    other = rng.choice([name for name in GENRES if name != genre])
    return [
        _key(tag)
        for tag in (
            *rng.sample(GENRES[genre], 4),
            *rng.sample(COMMON, 2),
            rng.choice(GENRES[other]),
        )
    ]


class CatalogGame(NamedTuple):
    key: str
    sort_title: str
    tags: str
    rating: float | None


class World:
    """A catalog of 4 kinds of games, and the user's games."""

    def __init__(self, per_genre: int = 300) -> None:
        self.rng = random.Random(7)
        self.catalog: list[CatalogGame] = []
        self.developers: dict[str, list[str]] = {}
        self.games: list[KnownGame] = []
        for genre in GENRES:
            for number in range(per_genre):
                self.add(f"{genre}:{number}", _tags(self.rng, genre))

    def add(
        self,
        key: str,
        tags: Iterable[str],
        developers: Sequence[str] = (),
        rating: float | None = 3.2,
    ) -> None:
        text = "".join(f"|{tag}" for tag in tags)
        self.catalog.append(CatalogGame(key, key, text and text + "|", rating))
        self.developers[key] = list(developers or [f"dev of {key}"])

    def own(
        self,
        genre: str | list[str],
        game: LibraryGame | None = None,
        developer: str = "",
    ) -> None:
        tags = _tags(self.rng, genre) if isinstance(genre, str) else genre
        game = game or LibraryGame(0)
        number = len(self.games) + 1
        title = game.title or f"Mine {number}"
        self.games.append(
            KnownGame(
                replace(game, id=number, title=title),
                tags,
                [developer] if developer else [],
            )
        )

    def taste(self, boost: Collection[str] = (), ignore: Collection[str] = ()) -> Taste:
        counts: Counter[str] = Counter()
        for game in self.catalog:
            counts.update(tag for tag in game.tags.split("|") if tag)
        return build_taste(
            self.games,
            counts,
            sum(bool(game.tags) for game in self.catalog),
            now=NOW,
            boost=boost,
            ignore=ignore,
        )

    def order(self, **choices: Collection[str]) -> list[str]:
        return rank(self.taste(**choices), self.catalog, self.developers)


def _share(keys: Sequence[str], genre: str) -> float:
    return sum(key.startswith(f"{genre}:") for key in keys) / len(keys)


def _strength(taste: Taste) -> Mapping[str, float]:
    return dict(strengths(taste))


PLAYED = LibraryGame(0, playtime=10 * HOUR, last_played=TODAY)
FAVORITE = LibraryGame(0, favorite=True)


# ── Behavior, one test per scenario of the spec ──


def test_a_rare_tag_counts_more_than_a_common_one() -> None:
    world = World(0)
    for number in range(100):
        tags = ["common"] if number < 66 else []
        world.add(f"filler:{number}", [*tags, f"other{number % 9}"])
    world.add("rare", ["rare", "other1"])
    world.add("common", ["common", "other1"])
    for _ in range(6):
        world.own(["common", "rare"])
    order = world.order()
    assert order[0] == "rare"
    assert order.index("rare") < order.index("common")


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_liked_games_lead_over_collected_ones(seed: int) -> None:
    world = World()
    world.rng.seed(seed)
    for _ in range(300):
        world.own("dating")
    for _ in range(8):
        world.own("rpg", replace(PLAYED, favorite=True))
    assert _share(world.order()[:120], "rpg") > 0.5


def test_without_signals_the_whole_library_counts() -> None:
    world = World()
    for _ in range(30):
        world.own("dating")
    for _ in range(5):
        world.own("rpg")
    top = world.order()[:100]
    assert _share(top, "dating") > 0.8
    # Every game counts the same: no order of the library is special.
    world.games.reverse()
    assert world.order()[:100] == top


def test_one_liked_game_counts_most_but_not_alone() -> None:
    world = World()
    for _ in range(99):
        world.own("dating")
    before = _strength(world.taste())
    world.own("puzzle", FAVORITE)
    after = _strength(world.taste())
    # The same game without the mark moves the taste far less.
    world.games[-1] = world.games[-1]._replace(game=LibraryGame(100, "Plain"))
    plain = _strength(world.taste())
    liked = [tag for tag in map(_key, GENRES["puzzle"]) if tag in world.games[-1].tags]
    assert len(liked) == 4
    assert all(after[tag] > 2 * plain[tag] for tag in liked)
    assert all(plain[tag] >= before.get(tag, 0) * 0.9 for tag in liked)
    # The rest of the library still decides.
    world.games[-1] = world.games[-1]._replace(game=replace(FAVORITE, id=100))
    assert _share(world.order()[:100], "dating") > 0.5


def test_one_endless_game_does_not_outweigh_several_liked_ones() -> None:
    world = World()
    world.own("sandbox", replace(PLAYED, playtime=300 * HOUR))
    for _ in range(5):
        world.own("puzzle", replace(PLAYED, favorite=True))
    order = world.order()
    assert _share(order[:100], "puzzle") > 0.9


def test_old_play_counts_less() -> None:
    world = World()
    for _ in range(3):
        world.own("puzzle", PLAYED)
        world.own("sandbox", replace(PLAYED, last_played=_ago(3 * 365)))
    top = world.order()[:100]
    assert _share(top, "puzzle") > _share(top, "sandbox")


def test_a_game_with_a_low_rating_does_not_lead() -> None:
    world = World()
    for _ in range(10):
        world.own("dating")

    def first() -> int:
        """Where the best 10 sandbox games are, on average."""
        places = [i for i, key in enumerate(world.order()) if key[:7] == "sandbox"]
        return sum(places[:10]) // 10

    before = first()
    world.own("sandbox", replace(PLAYED, playtime=40 * HOUR, rating=1))
    rated_low = first()
    world.games[-1] = world.games[-1]._replace(
        game=replace(PLAYED, playtime=40 * HOUR, id=11)
    )
    not_rated = first()
    assert not_rated < before
    # The low rating takes away most of what the play would do.
    assert before - rated_low < (before - not_rated) / 2


def test_a_known_developer_ranks_a_game_higher() -> None:
    world = World()
    tags = [game.tags for game in world.catalog if game.key == "rpg:5"][0]
    twin = [tag for tag in tags.split("|") if tag]
    world.add("a stranger", twin, ["nobody"])
    world.add("b collected", twin, ["known"])
    world.add("c liked", twin, ["loved"])
    for _ in range(6):
        world.own("rpg")
    world.own("rpg", developer="known")
    world.own("rpg", FAVORITE, developer="loved")
    order = world.order()
    places = [order.index(key) for key in ("c liked", "b collected", "a stranger")]
    assert places == sorted(places)


def test_a_known_developer_without_tags() -> None:
    world = World()
    world.add("untagged by a friend", [], ["loved"])
    world.add("untagged by nobody", [], ["nobody"])
    for _ in range(6):
        world.own("rpg")
    world.own("rpg", replace(FAVORITE, title="Loved"), developer="loved")
    order = world.order()
    assert order.index("untagged by a friend") < 200
    assert "untagged by nobody" not in order
    found = reason(world.taste(), "", ["loved"])
    assert found is not None and (found.kind, found.title) == ("developer", "Loved")


def test_a_developer_with_many_games_does_not_fill_the_start() -> None:
    world = World()
    for number in range(40):
        world.add(f"loved:{number}", _tags(world.rng, "rpg"), ["loved"], 4.8)
    for _ in range(6):
        world.own("rpg", FAVORITE, developer="loved")
    top = world.order()[:20]
    assert 3 <= sum(key.startswith("loved:") for key in top) <= 12
    # Games the user has do not use up the places of the developer.
    owned = [f"loved:{number}" for number in range(10)]
    order = rank(world.taste(), world.catalog, world.developers, owned)
    left = [key for key in order if key not in owned][:20]
    assert 3 <= sum(key.startswith("loved:") for key in left) <= 12


def test_an_ignored_tag_counts_neither_way() -> None:
    world = World(100)
    world.add("with", ["sandbox", "turnbased", "fantasy"])
    world.add("without", ["turnbased", "fantasy"])
    world.add("only ignored", ["sandbox"])
    for _ in range(6):
        world.own(["sandbox", "turnbased", "fantasy", "monsters"], FAVORITE)
    taste = world.taste(ignore=["sandbox"])
    order = rank(taste, world.catalog, world.developers)
    # Same score, so the title decides.
    assert order.index("without") - order.index("with") == 1
    assert "only ignored" not in order
    assert "sandbox" not in _strength(taste)
    for game in world.catalog:
        found = reason(taste, game.tags, world.developers[game.key])
        assert found is None or "sandbox" not in found.tags


def test_a_boosted_tag_counts_like_the_strongest() -> None:
    world = World()
    for _ in range(10):
        world.own("dating")
    plain = world.taste()
    boosted = world.taste(boost=["puzzle"])
    # As strong as the strongest one, also when no game of the user has it.
    assert _strength(boosted)["puzzle"] == 1
    weak = [tag for tag, strength in strengths(plain) if strength > 0][-1]
    assert _strength(world.taste(boost=[weak]))[weak] == 1

    def places(order: list[str]) -> int:
        with_tag = {g.key for g in world.catalog if "|puzzle|" in g.tags}
        return sum(key in with_tag for key in order[:100])

    order = world.order(boost=["puzzle"])
    assert places(order) > places(world.order())


def test_a_boosted_tag_that_the_catalog_does_not_know() -> None:
    world = World(20)
    taste = world.taste(boost=["from the future"])
    assert not taste.enough and strengths(taste) == []


# ── Too little data ──


def test_too_little_data_ranks_nothing() -> None:
    world = World(50)
    for _ in range(4):
        world.own("rpg", FAVORITE)
    # A game without a tag that the catalog knows does not help.
    world.own(["my own tag"], FAVORITE)
    taste = world.taste()
    assert (taste.games, taste.enough) == (4, False)
    assert world.order() == []
    world.own("rpg")
    assert (world.taste().games, world.taste().enough) == (5, True)
    assert _share(world.order()[:20], "rpg") > 0.9


def test_an_empty_library_with_boosted_tags() -> None:
    world = World(50)
    assert world.order() == []
    taste = world.taste(boost=["puzzle", "logic"])
    assert taste.enough and _strength(taste) == {"puzzle": 1, "logic": 1}
    tags = {game.key: game.tags for game in world.catalog}
    order = rank(taste, world.catalog, world.developers)
    assert all("|puzzle|" in tags[key] or "|logic|" in tags[key] for key in order)
    assert all("|puzzle|" in tags[key] and "|logic|" in tags[key] for key in order[:10])


def test_an_empty_catalog() -> None:
    taste = build_taste([], {}, 0, now=NOW)
    assert (taste.games, taste.enough) == (0, False)
    assert rank(taste, [], {}) == []


# ── Score ──


def test_a_better_rating_ranks_higher_on_equal_tags() -> None:
    world = World(20)
    for key, rating in (("a bad", 1.0), ("b unknown", None), ("c good", 4.5)):
        world.add(key, ["rpg", "loot"], rating=rating)
    for _ in range(6):
        world.own(["rpg", "loot"])
    order = world.order()
    places = [order.index(key) for key in ("c good", "b unknown", "a bad")]
    assert places == sorted(places)


def test_equal_scores_are_ordered_by_title() -> None:
    world = World(0)
    for title in ("c", "a", "b"):
        world.add(title, ["rpg", "x"])
    world.add("other", ["puzzle"])
    for _ in range(6):
        world.own(["rpg"])
    assert world.order() == ["a", "b", "c"]


# ── Reasons ──


def _reasons_world() -> World:
    world = World()
    for _ in range(6):
        world.own("dating")
    world.own(
        ["puzzle", "logic", "timer", "cards"], replace(FAVORITE, title="Liked"), "loved"
    )
    world.own(
        ["sandbox", "city", "trading", "farming"], replace(PLAYED, title="Played")
    )
    return world


def test_reason_like_a_liked_game() -> None:
    found = reason(_reasons_world().taste(), "|puzzle|logic|timer|", ["loved"])
    assert found == recommendations.Reason("liked", "Liked")


def test_reason_like_a_played_game() -> None:
    world = _reasons_world()
    assert reason(world.taste(), "|sandbox|city|trading|", []) == (
        "played",
        "Played",
        (),
    )
    # Any other sign than playtime makes it a liked game.
    world.games[-1] = world.games[-1]._replace(
        game=replace(PLAYED, title="Played", completed=True)
    )
    assert reason(world.taste(), "|sandbox|city|trading|", []) == (
        "liked",
        "Played",
        (),
    )


def test_reason_developer() -> None:
    found = reason(_reasons_world().taste(), "|rpg|loot|fantasy|", ["x", "loved"])
    assert found == ("developer", "Liked", ())


def test_reason_tags() -> None:
    taste = _reasons_world().taste()
    found = reason(taste, "|romance|school|drama|harem|rpg|", ["nobody"])
    assert found is not None and found.kind == "tags"
    assert len(found.tags) == 3 and "rpg" not in found.tags
    # The one that counts most is first.
    products = [taste.profile[tag] * taste.idf[tag] for tag in found.tags]
    assert products == sorted(products, reverse=True)
    one = reason(taste, "|romance|loot|", [])
    assert one is not None and one.tags == ("romance",)


def test_no_reason_for_a_game_that_nothing_matches() -> None:
    taste = _reasons_world().taste()
    assert reason(taste, "", ["nobody"]) is None
    assert reason(taste, "|unknown|", []) is None


def test_a_disliked_game_is_no_reason() -> None:
    world = _reasons_world()
    world.own(["rpg", "loot"], LibraryGame(0, title="Bad", rating=1), "bad dev")
    taste = world.taste()
    found = reason(taste, "|romance|school|drama|", ["bad dev"])
    assert found is not None and found.kind == "tags"
    assert reason(taste, "|rpg|loot|", []) == ("tags", "", ("loot", "rpg")) or (
        reason(taste, "|rpg|loot|", []) == ("tags", "", ("rpg", "loot"))
    )


def test_every_ranked_game_has_a_reason() -> None:
    world = _reasons_world()
    world.add("untagged", [], ["loved"])
    taste = world.taste()
    for key in world.order():
        tags = next(game.tags for game in world.catalog if game.key == key)
        assert reason(taste, tags, world.developers[key]) is not None
