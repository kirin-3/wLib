# SPDX-License-Identifier: GPL-3.0-or-later
"""The "For you" order of Discover, worked out from the user's own games.

Pure: the caller gives the library, the catalog and the time. Nothing here
reads a database or a setting, stores a model or sends a request.

1. Interest (0 to 1) says how much a game counts as liked: favorite, own
   rating, playtime and completion.
2. The taste is a blend of two tag profiles: all games, and the liked games by
   interest. A weight per game would not do: a large collection drowns it.
3. A catalog game scores by the angle between its tags and the taste, plus a
   part for a developer that the user knows, times a small rating factor. Rare
   tags count more than common ones.

All numbers that shape the order are the constants below.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, NamedTuple

from core.play_history import moment

# Interest: the part of each signal. Parts combine as 1 - (1-a)(1-b)…
FAVORITE_PART = 0.8
COMPLETED_PART = 0.5
PLAYTIME_PART = 0.8
# An own rating counts from here up to 5.
RATING_NEUTRAL = 3.0
RATING_MAX = 5.0
# This part of the played games has less playtime than the reference hours.
REFERENCE_QUANTILE = 0.75
REFERENCE_HOURS_MIN = 5.0
# Playtime falls to `RECENCY_MIN` over this time since the game was played.
RECENCY_DAYS = 730.0
RECENCY_MIN = 0.5
# Own rating at which a game counts as disliked, and at which an archived game
# still counts.
DISLIKED_RATING = 2.0
ARCHIVED_RATING = 4.0
DISLIKED_WEIGHT = 0.1

# The liked games' share of the taste: L / (L + 3) for the interest sum L.
LIKED_HALF = 3.0
LIKED_SHARE_MAX = 0.85
BOOST_FACTOR = 3.0

# Score of a catalog game.
RATING_FACTOR = 0.3
RATING_MEAN = 3.2
RATING_UNKNOWN = 3.0
DEVELOPER_PART = 0.05
DEVELOPER_INTEREST_PART = 0.15
# A game without tags stands in for the best fitting game of its developer.
STAND_IN = 0.8
# Games of one developer that keep their score; each further one loses more.
DEVELOPER_GAMES = 3
DEVELOPER_REPEAT = 0.8

# Reasons.
LIKED_INTEREST = 0.4
SIMILAR = 0.5
REASON_TAGS = 3
# The squared length of a vector's tags that `_most_similar` leaves for last.
# It changes the speed, not the result.
COMMON_TAGS_LENGTH = 0.1

# With fewer games that have tags, and no boosted tag, the taste is unknown.
GAMES_MIN = 5

ReasonKind = Literal["liked", "played", "developer", "tags"]
Vector = dict[str, float]


@dataclass(frozen=True, slots=True)
class LibraryGame:
    """A library game, or the kept history of a removed one (negative `id`)."""

    id: int
    title: str = ""
    # As the library stores them: comma-separated names, and one name.
    tags: str = ""
    developer: str = ""
    favorite: bool = False
    # Mean of the categories that the user rated, 0 for none.
    rating: float = 0.0
    playtime: int = 0
    last_played: str = ""
    completed: bool = False
    archived: bool = False
    # What identifies the game in the catalog.
    f95_url: str = ""
    lc_url: str = ""
    links: tuple[tuple[str, str], ...] = ()
    # The identity of a removed game's history, "" for a library game.
    removed_uid: str = ""


class KnownGame(NamedTuple):
    """A library game with the catalog's keys of its tags and developers."""

    game: LibraryGame
    tags: Collection[str]
    developers: Collection[str]


# A catalog game as the index gives it: key, sort title, tag keys (`|key|key|`)
# and rating.
CatalogRow = tuple[str, str, str, float | None]


class Reason(NamedTuple):
    kind: ReasonKind
    # The user's game, "" for `tags`.
    title: str = ""
    tags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class LikedGame:
    title: str
    # Playtime is the only sign that the user likes it.
    played_only: bool
    vector: Vector


@dataclass(frozen=True, slots=True)
class KnownDeveloper:
    title: str
    part: float
    stand_in: float
    disliked: bool


@dataclass(frozen=True, slots=True)
class Taste:
    # Weight of each tag the catalog knows; ignored tags are not in it.
    idf: Vector = field(default_factory=dict)
    # How much each tag counts, scaled to length 1.
    profile: Vector = field(default_factory=dict)
    liked: tuple[LikedGame, ...] = ()
    # Tag -> the liked games with it, by index, and its weight in each.
    liked_tags: Mapping[str, Sequence[tuple[int, float]]] = field(
        default_factory=dict[str, Sequence[tuple[int, float]]]
    )
    developers: Mapping[str, KnownDeveloper] = field(
        default_factory=dict[str, KnownDeveloper]
    )
    # Games of the user that have tags.
    games: int = 0
    enough: bool = False


# ── Interest ──


def reference_hours(games: Iterable[LibraryGame]) -> float:
    """What counts as long playtime for this user."""
    hours = sorted(game.playtime / 3600 for game in games if game.playtime > 0)
    if not hours:
        return REFERENCE_HOURS_MIN
    place = REFERENCE_QUANTILE * (len(hours) - 1)
    low = math.floor(place)
    high = min(low + 1, len(hours) - 1)
    value = hours[low] + (hours[high] - hours[low]) * (place - low)
    return max(REFERENCE_HOURS_MIN, value)


def disliked(game: LibraryGame) -> bool:
    if 0 < game.rating <= DISLIKED_RATING:
        return True
    return game.archived and not (game.favorite or game.rating >= ARCHIVED_RATING)


def _recency(last_played: str, now: datetime) -> float:
    at = moment(last_played)
    if at is None:
        return RECENCY_MIN
    age = max(0.0, (now - at).total_seconds() / 86400)
    return 1.0 - (1.0 - RECENCY_MIN) * min(1.0, age / RECENCY_DAYS)


def _playtime_part(game: LibraryGame, reference: float, now: datetime) -> float:
    if game.playtime <= 0:
        return 0.0
    share = math.log1p(game.playtime / 3600) / math.log1p(reference)
    return PLAYTIME_PART * min(1.0, share) * _recency(game.last_played, now)


def _stated_part(game: LibraryGame) -> float:
    """Interest from everything but playtime."""
    rating = (game.rating - RATING_NEUTRAL) / (RATING_MAX - RATING_NEUTRAL)
    return 1.0 - (
        (1.0 - (FAVORITE_PART if game.favorite else 0.0))
        * (1.0 - min(1.0, max(0.0, rating)))
        * (1.0 - (COMPLETED_PART if game.completed else 0.0))
    )


def interest(game: LibraryGame, reference: float, now: datetime) -> float:
    """How much a game counts as liked, 0 to 1. `now` has a time zone."""
    if disliked(game):
        return 0.0
    played = _playtime_part(game, reference, now)
    return 1.0 - (1.0 - _stated_part(game)) * (1.0 - played)


# ── Taste ──


def _unit(vector: Vector) -> Vector:
    length = math.sqrt(sum(weight * weight for weight in vector.values()))
    if length <= 0:
        return {}
    return {tag: weight / length for tag, weight in vector.items() if weight > 0}


def _vector(tags: Iterable[str], idf: Vector) -> Vector:
    return _unit({tag: idf[tag] for tag in tags if tag in idf})


def _dot(a: Vector, b: Vector) -> float:
    return sum(weight * b.get(tag, 0.0) for tag, weight in a.items())


def _mean(vectors: Iterable[tuple[Vector, float]]) -> Vector:
    total: defaultdict[str, float] = defaultdict(float)
    for vector, share in vectors:
        for tag, weight in vector.items():
            total[tag] += weight * share
    return _unit(total)


def _profile(vectors: Sequence[tuple[Vector, float, float]]) -> Vector:
    """The blend of the library's tags and the liked games' tags."""
    library = _mean((vector, weight) for vector, weight, _ in vectors)
    liked = _mean((vector, liking) for vector, _, liking in vectors)
    total = sum(liking for _, _, liking in vectors)
    share = min(LIKED_SHARE_MAX, total / (total + LIKED_HALF))
    return {
        tag: (1 - share) * library.get(tag, 0.0) + share * liked.get(tag, 0.0)
        for tag in library.keys() | liked.keys()
    }


def build_taste(
    games: Sequence[KnownGame],
    tag_counts: Mapping[str, int],
    tagged_games: int,
    *,
    now: datetime,
    boost: Collection[str] = (),
    ignore: Collection[str] = (),
) -> Taste:
    """The taste of a library. `tag_counts` holds the catalog games per tag key
    and `tagged_games` the catalog games that have tags; `boost` and `ignore`
    are tag keys.

    An ignored tag is taken out before the vectors are built. A weight of 0
    would still push down the games that have it.
    """
    idf = {
        tag: math.log(max(tagged_games, count) / count)
        for tag, count in tag_counts.items()
        if count > 0 and tag not in ignore
    }
    reference = reference_hours(known.game for known in games)
    rated = [
        (
            known,
            _vector(known.tags, idf),
            DISLIKED_WEIGHT if disliked(known.game) else 1.0,
            interest(known.game, reference, now),
        )
        for known in games
    ]
    profile = _profile(
        [(vector, weight, liking) for _, vector, weight, liking in rated if vector]
    )
    strongest = max(profile.values(), default=1.0)
    boosted = [tag for tag in boost if tag in idf]
    for tag in boosted:
        profile[tag] = max(BOOST_FACTOR * profile.get(tag, 0.0), strongest)
    profile = _unit(profile)

    liked = tuple(
        LikedGame(known.game.title, _stated_part(known.game) <= 0, vector)
        for known, vector, _, liking in rated
        if liking >= LIKED_INTEREST and vector and known.game.title
    )
    liked_tags: defaultdict[str, list[tuple[int, float]]] = defaultdict(list)
    for index, liked_game in enumerate(liked):
        for tag, weight in liked_game.vector.items():
            liked_tags[tag].append((index, weight))

    with_tags = sum(
        any(tag in tag_counts for tag in known.tags) for known, _, _, _ in rated
    )
    return Taste(
        idf=idf,
        profile=profile,
        liked=liked,
        liked_tags=dict(liked_tags),
        developers=_known_developers(rated, profile),
        games=with_tags,
        enough=with_tags >= GAMES_MIN or bool(boosted),
    )


def _known_developers(
    rated: Sequence[tuple[KnownGame, Vector, float, float]], profile: Vector
) -> dict[str, KnownDeveloper]:
    """What the user's games say about each of their developers.

    A disliked game counts by its low weight here too.
    """
    found: dict[str, KnownDeveloper] = {}
    # The most liked game of a developer gives the reason its title.
    for known, vector, weight, liking in sorted(
        rated, key=lambda item: (-item[3], -item[2], item[0].game.title)
    ):
        part = weight * DEVELOPER_PART + liking * DEVELOPER_INTEREST_PART
        stand_in = weight * STAND_IN * _dot(vector, profile)
        for developer in known.developers:
            best = found.get(developer)
            found[developer] = (
                KnownDeveloper(known.game.title, part, stand_in, weight < 1)
                if best is None
                else KnownDeveloper(
                    best.title,
                    max(best.part, part),
                    max(best.stand_in, stand_in),
                    best.disliked,
                )
            )
    return found


# ── Order ──


def rank(
    taste: Taste,
    catalog: Iterable[CatalogRow],
    developers: Mapping[str, Sequence[str]],
    owned: Collection[str] = (),
) -> list[str]:
    """The keys of the catalog games that fit, the best first.

    `developers` holds the developer keys of each game; those with at most
    `DEVELOPER_GAMES` games that the user does not know may be missing.
    `owned` games keep
    their place, for a game that leaves the library again, but do not count as
    games that the developer already has in the results.
    """
    if not taste.enough:
        return []
    # Plain sums over prepared numbers: this runs for each tagged game. A tag
    # that is ignored or unknown gives 0.
    square = defaultdict[str, float](
        float, {tag: weight * weight for tag, weight in taste.idf.items()}
    ).__getitem__
    product = defaultdict[str, float](
        float,
        {
            tag: weight * taste.idf[tag]
            for tag, weight in taste.profile.items()
            if tag in taste.idf
        },
    ).__getitem__
    known = taste.developers
    scored: list[tuple[float, str, str]] = []
    for key, sort_title, tags, rating in catalog:
        found = tags.split("|")
        length = sum(map(square, found))
        fit = sum(map(product, found)) / math.sqrt(length) if length > 0 else 0.0
        names = developers.get(key)
        if names and (matches := [known[dev] for dev in names if dev in known]):
            if length <= 0:
                fit = max(match.stand_in for match in matches)
            fit += max(match.part for match in matches)
        if fit <= 0:
            continue
        shown = RATING_UNKNOWN if rating is None else rating
        # Rounded, so that equal games do not differ by the order of a sum.
        score = round(fit * (1 + RATING_FACTOR * (shown - RATING_MEAN)), 9)
        if score > 0:
            scored.append((-score, sort_title, key))
    scored.sort()
    return [key for _, _, key in _spread(scored, developers, owned)]


def _spread(
    ordered: list[tuple[float, str, str]],
    developers: Mapping[str, Sequence[str]],
    owned: Collection[str],
) -> list[tuple[float, str, str]]:
    """The order with less of a developer that has many games in it."""
    seen: defaultdict[str, int] = defaultdict(int)
    spread: list[tuple[float, str, str]] = []
    for item in ordered:
        score, sort_title, key = item
        names = developers.get(key)
        if names and key not in owned:
            repeats = max([seen[name] for name in names]) - DEVELOPER_GAMES + 1
            for name in names:
                seen[name] += 1
            if repeats > 0:
                item = (round(score * DEVELOPER_REPEAT**repeats, 9), sort_title, key)
        spread.append(item)
    spread.sort()
    return spread


# ── Reasons ──


def _most_similar(taste: Taste, vector: Vector) -> LikedGame | None:
    """The liked game with the closest tags, if it is close enough.

    A library can have thousands of liked games, and nearly all share the most
    common tags. Those come last and only for the games that can still win:
    they cannot add more than the length of the vector that is left.
    """
    similar = [0.0] * len(taste.liked)
    left = 1.0
    tags = sorted(vector, key=lambda tag: vector[tag])
    while tags and left > COMMON_TAGS_LENGTH:
        tag = tags.pop()
        weight = vector[tag]
        left -= weight * weight
        for index, liked_weight in taste.liked_tags.get(tag, ()):
            similar[index] += weight * liked_weight
    bound = math.sqrt(max(0.0, left))
    needed = max(SIMILAR, max(similar, default=0.0)) - bound
    best, found = SIMILAR, None
    for value, index in sorted(
        ((-value, index) for index, value in enumerate(similar) if value >= needed)
    ):
        if found and -value + bound < best:
            break
        liked = taste.liked[index]
        total = -value + sum(vector[tag] * liked.vector.get(tag, 0.0) for tag in tags)
        if total > best or (found is None and total >= best):
            best, found = total, liked
    return found


def reason(taste: Taste, tags: str, developers: Iterable[str]) -> Reason | None:
    """Why a ranked game is there; None for a game that nothing matches."""
    vector = _vector((tag for tag in tags.split("|") if tag), taste.idf)
    if liked := _most_similar(taste, vector):
        return Reason("played" if liked.played_only else "liked", liked.title)
    matches = [taste.developers[dev] for dev in developers if dev in taste.developers]
    developer = max(matches, key=lambda match: match.part, default=None)
    if developer and not developer.disliked:
        return Reason("developer", developer.title)
    shares = {
        tag: share
        for tag, weight in vector.items()
        if (share := weight * taste.profile.get(tag, 0.0)) > 0
    }
    if shares:
        best = sorted(shares, key=lambda tag: (-shares[tag], tag))[:REASON_TAGS]
        return Reason("tags", tags=tuple(best))
    return Reason("developer", developer.title) if developer else None


def strengths(taste: Taste) -> list[tuple[str, float]]:
    """Each tag of the taste with its strength, 0 to 1, the strongest first."""
    top = max(taste.profile.values(), default=0.0)
    if top <= 0:
        return []
    return sorted(
        ((tag, weight / top) for tag, weight in taste.profile.items()),
        key=lambda item: (-item[1], item[0]),
    )
