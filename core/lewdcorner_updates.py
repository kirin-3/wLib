# SPDX-License-Identifier: GPL-3.0-or-later
"""Read live LewdCorner updates through the browser bridge."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from core import database, extension_bridge, lewdcorner as lc, lewdcorner_plus
from core.versions import actionable_remote_version, normalize_version

logger = logging.getLogger(__name__)
# The cursor of each feed category: the newest item time of its last full read.
FEED_READ_AT = "lc_feed_read_at"
AI_FEED_READ_AT = "lc_feed_read_at_ai"
AI_PLUS_FEED_READ_AT = "lc_feed_read_at_ai_plus"
_FEED_URL = (
    "https://lewdcorner.com/latest-updates/api?page={}&per_page=90&cat={}&sort=date"
)
_FEED_PAGES = 10


@dataclass(frozen=True)
class _Category:
    name: str
    # The category as the feed URL has it: a plain "+" would mean a space.
    query: str
    cursor_key: str


_GAMES = _Category("Games", "Games", FEED_READ_AT)  # i18n-ignore: names of the site
_AI = _Category("AI", "AI", AI_FEED_READ_AT)
_AI_PLUS = _Category("AI+", "AI%2B", AI_PLUS_FEED_READ_AT)


class _CategoryRefused(Exception):
    """An answer for an AI category that is not that category."""


def _fetch(url: str, *, ai_feed: bool = False) -> extension_bridge.BridgeResponse:
    from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed

    try:
        assert_network_allowed(site="lc", url=url)
        if ai_feed:
            return extension_bridge.fetch_lc_ai_feed(url)
        return extension_bridge.fetch(url, site="lc")
    except NetworkPolicyBlockedError as exc:
        raise lc.LcUpdateError(exc.code) from exc
    except extension_bridge.BridgeUnavailable as exc:
        raise lc.LcUpdateError("lc_extension_unavailable") from exc
    except extension_bridge.BridgeFailed as exc:
        raise lc.LcUpdateError("lc_extract_failed") from exc


@dataclass(frozen=True)
class FeedRead:
    items: Mapping[str, lc.LcVersion]
    # The new cursors by setting key; a category whose cursor must not move
    # is not in it.
    cursors: Mapping[str, str] = field(default_factory=lambda: dict[str, str]())


@dataclass(frozen=True)
class _CategoryRead:
    items: dict[str, lc.LcVersion]
    # The new cursor; empty when the read must not move it.
    cursor: str
    total: int | None


def _check_ai_page(category: _Category, page: lc.FeedPage, games_total: int) -> None:
    """Refuse an answer that is not the category's own.

    For a category name LC does not know it sends every thread, without an
    error. The catalog builder has the same rules (`_check_category` there).
    """
    if page.total is None:
        raise _CategoryRefused("the answer has no total")  # i18n-ignore: for the log
    if page.total * 2 >= games_total:
        raise _CategoryRefused(
            f"{page.total} threads next to {games_total} in Games; "  # i18n-ignore: for the log
            + "LewdCorner may no longer know this category"  # i18n-ignore: for the log
        )
    if category is _AI_PLUS and any(not item.premium for item in page.items.values()):
        raise _CategoryRefused(
            "it lists a thread that is not Plus"
        )  # i18n-ignore: for the log
    if not page.total and (page.items or category is not _AI_PLUS):
        # Without Plus, `AI+` is empty; `AI` never is.
        raise _CategoryRefused(
            "the answer has a total of 0"
        )  # i18n-ignore: for the log


def _read_category(
    category: _Category, cancelled: Callable[[], bool], games_total: int | None = None
) -> _CategoryRead | None:
    """Read one category newest first and find its new cursor.

    Returns None when the check was cancelled. `games_total` is the reference
    for the answers of an AI category.
    """
    mark = database.get_setting(category.cursor_key) or ""
    newest = mark
    # Without a cursor the first read is only a baseline.
    reached = not mark
    items: dict[str, lc.LcVersion] = {}
    total: int | None = None
    for number in range(1, _FEED_PAGES + 1):
        if cancelled():
            return None
        response = _fetch(
            _FEED_URL.format(number, category.query), ai_feed=category is not _GAMES
        )
        page = lc.parse_feed_page(response.body)
        if response.status != 200:
            raise lc.LcUpdateError("lc_extract_failed")
        if games_total is not None:
            _check_ai_page(category, page, games_total)
        if number == 1:
            total = page.total
        for thread_id, item in page.items.items():
            _ = items.setdefault(thread_id, item)
        newest = max(newest, page.newest_at)
        # A page reaching behind the cursor already spans all newer items.
        if not page.has_more or (page.oldest_at and page.oldest_at < mark):
            reached = True
            break
    if cancelled():
        return None
    # A read the page limit stopped early keeps the old cursor, so the
    # unread gap is not marked as read.
    return _CategoryRead(items, newest if reached and newest > mark else "", total)


def read_feed(cancelled: Callable[[], bool]) -> FeedRead:
    """Read the feed categories: `Games`, then `AI` and `AI+`.

    A failed `Games` read raises. A failed AI category only leaves out its own
    items and cursor: the catalog covers its games, so it is no error for the
    user.

    The caller saves `cursors` with `save_feed_cursors` only after a check of
    every LC game applied `items`; a cursor saved before that would hide the
    feed items of the games it did not check.
    """
    logger.info("Reading LewdCorner update feed through the browser extension")
    games = _read_category(_GAMES, cancelled)
    if games is None:
        return FeedRead({})
    items = games.items
    cursors = {_GAMES.cursor_key: games.cursor} if games.cursor else {}
    if not extension_bridge.can_fetch_lc_ai_feed():
        logger.info(
            "No connected browser extension can read the LewdCorner AI update feeds; "
            + "AI games use the catalog"
        )
        return FeedRead(items, cursors)
    if not games.total:
        # An AI answer could not be checked without it.
        logger.warning(
            "LewdCorner sent no total for Games; the AI update feeds are not read"
        )
        return FeedRead(items, cursors)
    for category in (_AI, _AI_PLUS):
        try:
            read = _read_category(category, cancelled, games.total)
        except _CategoryRefused as exc:
            logger.warning(
                "LewdCorner update feed %s refused: %s. Its games use the catalog",
                category.name,
                exc,
            )
            continue
        except lc.LcUpdateError as exc:
            # The next category would probably fail too, after another timeout.
            logger.warning(
                "LewdCorner update feed %s failed: %s (%s). The AI games use the catalog",
                category.name,
                exc,
                exc.code,
            )
            break
        if read is None:
            return FeedRead({})
        for thread_id, item in read.items.items():
            _ = items.setdefault(thread_id, item)
        if read.cursor:
            cursors[category.cursor_key] = read.cursor
    return FeedRead(items, cursors)


def save_feed_cursors(cursors: Mapping[str, str]) -> None:
    for key, cursor in cursors.items():
        if cursor:
            database.update_setting(key, cursor)


def matching_catalog_time(version: str, entry: Mapping[str, object]) -> str:
    if normalize_version(version) == normalize_version(entry.get("version")):
        return lc.timestamp_iso(entry.get("ts"))
    return ""


def store_f95_version(
    game_id: int,
    url: str,
    version: str,
    entry: Mapping[str, object],
    *,
    fallback_states: database.ThreadStates | None = None,
    page_read: bool = False,
) -> tuple[dict[str, object], bool] | None:
    """Store an F95 version and the thread states of its catalog entry.

    F95 prefix data decides; without it, `fallback_states` (the LC read of
    the same game) applies only while the game's states are unknown. Returns the stored game and whether it is newly
    abandoned. With `page_read` the states stay as the page read left them.
    """
    released_at = matching_catalog_time(version, entry)
    # A thread page read is newer than the catalog and already stored its states.
    if page_read:
        states, lc_states = None, None
    else:
        states, lc_states = database.thread_states_from(entry), fallback_states
    stored = database.store_thread_update(
        game_id,
        "f95",
        url,
        (version, released_at or database.utc_now_iso()),
        states=states,
        lc_states=lc_states,
        f95_released_at=released_at,
    )
    return (stored[0], stored[2]) if stored is not None else None


@dataclass(frozen=True)
class CheckResult:
    game: dict[str, object] | None = None
    newly_finished: bool = False
    error: lc.LcUpdateError | None = None
    # A failed live read whose catalog fallback still gave a version.
    note: lc.LcUpdateError | None = None
    newly_abandoned: bool = False
    # The On Hold and Abandoned prefixes this read found; None without prefix data.
    states: database.ThreadStates | None = None

    @property
    def version_checked(self) -> bool:
        return self.error is None and bool(
            self.game and self.game.get("lc_latest_version")
        )


def check_thread(
    game_id: int,
    url: str,
    stored_version: object,
    catalog: Mapping[str, object],
    *,
    feed_item: lc.LcVersion | None = None,
    feed_error: lc.LcUpdateError | None = None,
    single: bool = False,
) -> CheckResult:
    """Choose the source and persist one LC observation for an active thread."""
    if not url:
        return CheckResult(error=lc.LcUpdateError("lc_extract_failed"))
    available = extension_bridge.is_available(site="lc")
    catalog_usable = lc.usable_catalog_entry(catalog)
    flags = (
        lc.prefix_details(feed_item.prefixes)[1]
        if feed_item and feed_item.prefixes
        else None
    )
    completed = bool(flags and flags.completed)
    # The catalog's Completed flag is as old as its version.
    catalog_completed = False
    version = ""
    at = ""
    error: lc.LcUpdateError | None = None
    note: lc.LcUpdateError | None = None
    lc_completed_from_feed = False
    page_engine = ""
    if feed_item and feed_item.prefixes:
        page_engine = lc.prefix_details(feed_item.prefixes)[0]
    if feed_item and actionable_remote_version(feed_item.version):
        version, at = feed_item.version, feed_item.at or database.utc_now_iso()
        lc_completed_from_feed = bool(feed_item.at)
    elif (single or not catalog_usable and not stored_version) and available:
        try:
            response = _fetch(url)
            lewdcorner_plus.note_thread_page(
                lc.extract_thread_id(url), response.body, response.status
            )
            premium = bool(feed_item and feed_item.premium) or (
                str(catalog.get("tier") or "").casefold() == "premium"
            )
            page = lc.parse_thread_page(response.body, response.status, premium=premium)
            version = page.version
            if page.prefixes:
                lc_engine, page_flags = lc.prefix_details(page.prefixes)
                if lc_engine:
                    page_engine = lc_engine
                completed = completed or page_flags.completed
                flags = flags or page_flags
            if not actionable_remote_version(version):
                raise lc.LcUpdateError("lc_extract_failed")
            if single:
                # A Premium/unknown first read is an undated baseline.
                at = matching_catalog_time(version, catalog) if catalog_usable else ""
                if not at and (catalog_usable or stored_version):
                    at = database.utc_now_iso()
        except lc.LcUpdateError as exc:
            if catalog_usable:
                note = exc
                version = str(catalog.get("version") or "").strip()
                at = matching_catalog_time(version, catalog)
                catalog_completed = catalog.get("thread_completed") is True
            else:
                version, at, error = "", "", exc
    elif catalog_usable:
        version = str(catalog.get("version") or "").strip()
        at = matching_catalog_time(version, catalog)
        catalog_completed = catalog.get("thread_completed") is True
    elif not available:
        error = lc.LcUpdateError("lc_extension_unavailable")
    elif feed_error:
        error = feed_error

    states = (
        database.ThreadStates(flags.onhold, flags.abandoned)
        if flags is not None
        else database.thread_states_from(catalog)
    )
    observation = (version, at) if actionable_remote_version(version) else None
    if observation is None and error is None and (single or not stored_version):
        error = feed_error
        if error is None and single:
            error = lc.LcUpdateError("lc_extract_failed")
    # Only live prefix data (feed or page) can say the thread is not Completed;
    # the catalog can lag behind the feed.
    lc_completed = True if completed else (False if flags is not None else None)
    saved = database.store_thread_update(
        game_id,
        "lc",
        url,
        observation,
        completed=completed,
        keep_newer=True,
        states=states,
        lc_completed=lc_completed,
        lc_completed_from_feed=lc_completed_from_feed,
        catalog_completed=catalog_completed,
    )
    if saved is None:
        return CheckResult(error=error or lc.LcUpdateError("lc_extract_failed"))
    if page_engine:
        from core.sources.resolve import store_page_values_for_game

        thread_id = lc.extract_thread_id(url)
        if thread_id:
            _ = store_page_values_for_game(
                game_id,
                "lc",
                thread_id,
                {"engine": page_engine},
                read_at=at or database.utc_now_iso(),
            )
    current, newly_finished, newly_abandoned = saved
    return CheckResult(current, newly_finished, error, note, newly_abandoned, states)


def store_feed_item(
    game_id: int, url: str, stored_version: object, item: lc.LcVersion
) -> None:
    """Store a feed item of a game the check leaves out, without a request.

    The feed read already paid for the item; an item without a usable
    version is skipped, because reading the thread page would be a request.
    """
    if actionable_remote_version(item.version):
        _ = check_thread(game_id, url, stored_version, {}, feed_item=item)
