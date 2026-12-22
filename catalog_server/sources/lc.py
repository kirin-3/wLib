# SPDX-License-Identifier: GPL-3.0-or-later
"""LewdCorner's login-gated latest-updates feed (90 games per page, about 120 pages).

Three categories are read in order: `Games` (which includes Games+ for a Plus
account), `AI` and `AI+`. Each is sorted strictly by each item's `timestamp`,
the time of its last update, and has its own high-water mark. A sweep is
complete only after the last page of the last category. LC answers a category
name it does not know with every thread of the site and no error, so an answer
for an AI category that looks like that is refused (`_check_category`).

Only items in the game forums are kept; other forums are skipped and counted
in the log. The feed answers only a logged-in account: an
answer without a login stores nothing and ends this step. The guest steps
(`lc_plus`, `lc_threads`) still run; a rate limit or a challenge on any LC
step stops all of them for the pause (`lc_pause`).

Since 2026-12-02 LC sends a compact item format: short keys (`t` for the
title, `ts` for the timestamp, ...), prefixes as `[name, kind, slug, color]`
without their IDs, no forum (`node_id`) and only thumbnail images. Both
formats are read. A compact item gets its prefix IDs from the stored prefix
names, and leaves the stored forum, cover and screenshots as they are: the
app loads only full LC attachments, never the thumbnails. A page whose items
all fail to parse is an error, so a new format never ends a sweep that then
marks every thread removed.
"""

import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import cast
from urllib.parse import quote

from ..net import Pacer, Response
from .base import SourceContext

log = logging.getLogger(__name__)

PER_PAGE = 90
FEED_URL = (
    "https://lewdcorner.com/latest-updates/api"
    + f"?page={{page}}&per_page={PER_PAGE}&cat={{category}}&sort=date"
)
GAMES = "Games"
AI_PLUS = "AI+"
# The feed categories, in sweep order. The state key `sweep_category` is an
# index into this tuple.
CATEGORIES: tuple[str, ...] = (GAMES, "AI", AI_PLUS)
# State key of each category's high-water mark.
HWM_KEYS: dict[str, str] = {
    GAMES: "hwm_ts",
    "AI": "hwm_ts_ai",
    AI_PLUS: "hwm_ts_ai_plus",
}
# State key of the last `Games` total, which the AI totals are checked against.
GAMES_TOTAL_KEY = "games_total"
THREAD_URL = "https://lewdcorner.com/threads/{thread_id}/"
# Games, AI Games, Games+ and AI Games+ (the last two are LC Plus forums).
GAME_NODES = frozenset({6, 212, 119, 213})
# Answers that can mean "not logged in"; checked here instead of failing as HTTP errors.
_LOGIN_STATUSES = (401, 403)
NO_LOGIN = "no LC login; check the cookie with check-lc-login"
# Short keys of the compact item format, as the long key they replace.
_COMPACT_KEYS = {
    "t": "title",
    "d": "developer",
    "v": "version",
    "ts": "timestamp",
    "tg": "tags",
    "pl": "platforms",
    "vw": "view_count",
    "lk": "like_score",
    "r": "rating",
    "p": "is_premium",
}
# Prefix names that LC uses on two IDs, told apart by the compact badge kind.
# The app reads 22 as the "Other" engine and 29 as the "Other" render style;
# 58 is the "AI" render prefix the feed shows beside an engine.
_PREFIX_IDS_BY_KIND = {
    ("other", "engine"): 22,
    ("other", "render"): 29,
    ("ai", "render"): 58,
}
# Row columns only the long format fills; compact rows keep the stored values.
_LONG_ONLY_COLUMNS = ("node_id", "cover_url", "screens")


# Pacer keys of every LC step; a pause on one stops the guest steps.
LC_STEPS = ("lc", "lc_plus", "lc_threads")


class LcLoginError(ValueError):
    """The feed answered without a logged-in session."""


class LcCategoryError(ValueError):
    """The feed answered an AI category with something that is not it."""


def lc_pause(pacer: Pacer) -> str | None:
    """Why LC is paused (a rate limit or a challenge on any LC step), or
    None. A lost feed login does not pause LC."""
    paused = pacer.paused
    for step in LC_STEPS:
        if step in paused:
            return f"{step} is paused: {paused[step]}"
    return None


def _iso(ts: object) -> str | None:
    if not isinstance(ts, int) or isinstance(ts, bool):
        return None
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [
        item for item in cast(list[object], value) if isinstance(item, str) and item
    ]


def _payload(response: Response) -> Mapping[str, object]:
    """The feed's JSON object; raises LcLoginError when LC shows no login."""
    if response.status in _LOGIN_STATUSES:
        raise LcLoginError(f"{NO_LOGIN} (HTTP {response.status})")
    text = response.text().lstrip()
    if text.startswith("<"):
        # A login form or a Cloudflare challenge instead of the JSON feed.
        raise LcLoginError(f"{NO_LOGIN} (HTML answer)")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("LC feed answer is not JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("LC feed answer is not an object")
    body = cast(dict[str, object], payload)
    error = body.get("error")
    if isinstance(error, str) and error:
        # Logged out, LC answers status "ok" with no items and this error.
        raise LcLoginError(f"{NO_LOGIN} ({error})")
    return body


def _long_item(entry: Mapping[str, object]) -> tuple[dict[str, object], bool]:
    """The item with long keys, and whether it came in the compact format."""
    if "title" in entry or "t" not in entry:
        return dict(entry), False
    item = dict(entry)
    for short, long in _COMPACT_KEYS.items():
        if short in entry:
            item[long] = entry[short]
    return item, True


def _compact_prefix_id(
    badge: Sequence[object], prefix_ids: Mapping[str, Sequence[int]]
) -> tuple[str, int | None]:
    """The name of a compact `[name, kind, slug, color]` badge and its prefix
    ID, or None when no single stored ID has that name."""
    name = badge[0] if badge and isinstance(badge[0], str) else ""
    kind = badge[1] if len(badge) > 1 and isinstance(badge[1], str) else ""
    by_kind = _PREFIX_IDS_BY_KIND.get((name.casefold(), kind.casefold()))
    if by_kind is not None:
        return name, by_kind
    ids = prefix_ids.get(name.casefold(), [])
    return name, ids[0] if len(ids) == 1 else None


def parse_page(
    payload: Mapping[str, object],
    prefix_ids: Mapping[str, Sequence[int]] | None = None,
) -> tuple[list[dict[str, object]], dict[int, str], int, int | None, bool]:
    """Rows, prefix names, the item count before filtering, total pages and `hasMore`.

    `prefix_ids` maps casefolded prefix names to their IDs (see
    `lc_prefix_ids_by_name`); compact items need it for their prefixes."""
    if payload.get("status") != "ok" or not isinstance(payload.get("result"), dict):
        raise ValueError(f"LC feed status: {payload.get('status')!r}")
    result = cast(dict[str, object], payload["result"])
    items = result.get("items")
    if not isinstance(items, list):
        raise ValueError("LC feed answer has no items")
    total_items = _int(result.get("total"))
    pages = -(-total_items // PER_PAGE) if total_items else None
    has_more = result.get("hasMore") is True
    rows: list[dict[str, object]] = []
    names: dict[int, str] = {}
    skipped: Counter[object] = Counter()
    unreadable = 0
    compact_rows = False
    unknown_prefixes: Counter[str] = Counter()
    for item in cast(list[object], items):
        if not isinstance(item, dict):
            unreadable += 1
            continue
        entry, compact = _long_item(cast(dict[str, object], item))
        thread_id = _int(entry.get("id"))
        title = entry.get("title")
        if thread_id is None or not isinstance(title, str) or not title.strip():
            unreadable += 1
            continue
        node_id = _int(entry.get("node_id"))
        # A compact item names no forum; the categories list only game forums.
        if not compact and node_id not in GAME_NODES:
            skipped[node_id] += 1
            continue
        prefixes: list[int] = []
        for badge in cast(list[object], entry.get("badges") or entry.get("b") or []):
            badge_id: int | None = None
            badge_name: object = None
            if isinstance(badge, dict):
                badge_id = _int(cast(dict[str, object], badge).get("id"))
                badge_name = cast(dict[str, object], badge).get("name")
                if isinstance(badge_name, str) and badge_name and badge_id is not None:
                    names[badge_id] = badge_name
            elif isinstance(badge, list):
                badge_name, badge_id = _compact_prefix_id(
                    cast(list[object], badge), prefix_ids or {}
                )
                if badge_id is None and badge_name:
                    unknown_prefixes[str(badge_name)] += 1
            if badge_id is not None and badge_id not in prefixes:
                prefixes.append(badge_id)
        cover = entry.get("image") if isinstance(entry.get("image"), str) else None
        ts = _int(entry.get("timestamp"))
        rating = entry.get("rating")
        row: dict[str, object] = {
            "thread_id": thread_id,
            "title": title.strip(),
            "creator": str(entry.get("developer") or "").strip() or None,
            "version": str(entry.get("version") or "").strip() or None,
            "updated_at": _iso(ts),
            "ts": ts,
            "node_id": node_id,
            "tier": "Premium" if entry.get("is_premium") is True else "Free",
            "prefixes": prefixes,
            "tags": _strings(entry.get("tags")),
            "platforms": _strings(entry.get("platforms")),
            "cover_url": cover or None,
            "screens": [
                url
                for url in _strings(entry.get("images"))
                if url != cover and url.startswith("https://")
            ],
            "views": _int(entry.get("view_count")),
            "likes": _int(entry.get("like_score")),
            "rating": rating
            if isinstance(rating, (int, float)) and not isinstance(rating, bool)
            else None,
            "url": THREAD_URL.format(thread_id=thread_id),
        }
        compact_rows = compact_rows or compact
        rows.append(row)
    if compact_rows:
        # One page stores one set of columns; leave the long-only ones as stored.
        for row in rows:
            for column in _LONG_ONLY_COLUMNS:
                _ = row.pop(column, None)
    if skipped:
        log.info(
            "lc: skipped %d items outside the game forums: %s",
            sum(skipped.values()),
            ", ".join(
                f"node {node}: {count}"
                for node, count in sorted(
                    skipped.items(), key=lambda pair: str(pair[0])
                )
            ),
        )
    if unknown_prefixes:
        log.info(
            "lc: dropped prefixes without one stored ID: %s",
            ", ".join(
                f"{name} ({count})" for name, count in sorted(unknown_prefixes.items())
            ),
        )
    if unreadable:
        if not rows and not skipped:
            # Every item failed: LC changed its format. Storing nothing here
            # would let a sweep end and mark every thread removed.
            raise ValueError(
                f"LC feed items have an unknown format ({unreadable} unreadable)"
            )
        log.warning("lc: %d feed items could not be read", unreadable)
    return rows, names, len(cast(list[object], items)), pages, has_more


def feed_url(category: str, page: int) -> str:
    return FEED_URL.format(category=quote(category, safe=""), page=page)


def _feed_total(payload: Mapping[str, object]) -> int | None:
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    return _int(cast(dict[str, object], result).get("total"))


def _check_category(
    category: str, total: int | None, games_total: int | None, tiers: Sequence[object]
) -> None:
    """Raise LcCategoryError when an answer for an AI category is not that
    category. For a name LC does not know it sends every thread, without an
    error; those rows must not be stored, and must not end a sweep."""
    if category == GAMES:
        return
    if total is None:
        raise LcCategoryError(f"LC sent category {category} without a total")
    if games_total is None:
        raise LcCategoryError(
            f"LC category {category} cannot be checked: no {GAMES} total is known"
        )
    if total * 2 >= games_total:
        raise LcCategoryError(
            f"LC sent {total} threads for category {category} ({GAMES} has "
            + f"{games_total}); it may no longer know this category"
        )
    if category == AI_PLUS and any(tier != "Premium" for tier in tiers):
        raise LcCategoryError(f"LC listed a thread that is not Plus in {category}")
    if not total and (tiers or category != AI_PLUS):
        # Without Plus, `AI+` is empty; `AI` never is.
        raise LcCategoryError(f"LC sent category {category} with a total of 0")


def _stamps(rows: Sequence[Mapping[str, object]]) -> list[int]:
    return [ts for row in rows if isinstance(ts := row["ts"], int)]


class LcSource:
    name: str = "lc"

    def _fetch(
        self, ctx: SourceContext, category: str, page: int
    ) -> tuple[list[dict[str, object]], int, int | None, bool]:
        """Fetch and store one page: its rows, the item count, the category's
        page count (0 for an empty `AI+`, None without a total) and `hasMore`."""
        response = ctx.pacer.request(
            self.name, feed_url(category, page), ok_statuses=_LOGIN_STATUSES
        )
        # A lost login raises LcLoginError: this step stores nothing and ends,
        # and the guest steps still run.
        payload = _payload(response)
        rows, names, count, pages, has_more = parse_page(
            payload, ctx.catalog.lc_prefix_ids_by_name()
        )
        total = _feed_total(payload)
        stored = ctx.state.get(self.name, GAMES_TOTAL_KEY)
        # Before anything is stored.
        _check_category(
            category,
            total,
            stored if isinstance(stored, int) else None,
            [row["tier"] for row in rows],
        )
        if category == GAMES and total:
            ctx.state.put(self.name, GAMES_TOTAL_KEY, total)
        if category == AI_PLUS and total == 0:
            pages = 0
        ctx.catalog.upsert_lc_prefix_names(names)
        ctx.upsert("lc_threads", "thread_id", rows)
        return rows, count, pages, has_more

    def incremental(self, ctx: SourceContext) -> None:
        if not isinstance(ctx.state.get(self.name, HWM_KEYS[GAMES]), int):
            # The first sweep has not started; it reads every category.
            return
        for index, category in enumerate(CATEGORIES):
            if index:
                ctx.checkpoint()
            mark = ctx.state.get(self.name, HWM_KEYS[category])
            if isinstance(mark, int):
                self._read_new(ctx, category, mark)
            else:
                self._read_all(ctx, category)

    def _read_new(self, ctx: SourceContext, category: str, high_water: int) -> None:
        """Read the pages with updates newer than the category's mark."""
        newest = high_water
        page = 1
        while True:
            rows, _count, pages, has_more = self._fetch(ctx, category, page)
            stamps = _stamps(rows)
            newest = max([newest, *stamps])
            if (
                not stamps
                or all(ts <= high_water for ts in stamps)
                or not has_more
                or (pages is not None and page >= pages)
            ):
                break
            ctx.checkpoint()
            page += 1
        # Only advance once every page above the old mark was stored.
        ctx.state.put(self.name, HWM_KEYS[category], newest)

    def _read_all(self, ctx: SourceContext, category: str) -> None:
        """Read a category without a mark to its end, then store its mark. A
        read that is cut off stores no mark and starts again at page 1."""
        stamps: list[int] = []
        page = 1
        while True:
            rows, count, pages, _has_more = self._fetch(ctx, category, page)
            total = pages or 0
            if not count and page <= total:
                raise ValueError(
                    f"LC returned an empty page {page} of {total} in {category}"
                )
            stamps += _stamps(rows)
            if page >= total:
                break
            ctx.checkpoint()
            page += 1
        if stamps:
            ctx.state.put(self.name, HWM_KEYS[category], max(stamps))

    def sweep_due(self, ctx: SourceContext) -> bool:
        del ctx
        return True

    def sweep_step(self, ctx: SourceContext) -> bool:
        # A sweep from before the AI categories has only `sweep_page`; it goes
        # on in `Games`.
        index = ctx.state.get(self.name, "sweep_category", 0)
        index = index if isinstance(index, int) and 0 <= index < len(CATEGORIES) else 0
        category = CATEGORIES[index]
        page = ctx.state.get(self.name, "sweep_page", 1)
        page = page if isinstance(page, int) and page > 0 else 1
        rows, count, fetched_pages, _has_more = self._fetch(ctx, category, page)
        if fetched_pages is None:
            # A reply without its total must not end the sweep: every later
            # page would be marked removed. Use the count from earlier pages.
            stored = ctx.state.get(self.name, "sweep_total_pages")
            if not isinstance(stored, int) or stored <= 0 or page == 1:
                raise ValueError(f"LC returned page {page} without a total")
            fetched_pages = stored
        total = fetched_pages
        if (
            category == GAMES
            and page == 1
            and ctx.state.get(self.name, HWM_KEYS[GAMES]) is None
        ):
            stamps = _stamps(rows)
            if stamps:
                ctx.state.put(self.name, HWM_KEYS[GAMES], max(stamps))
        ctx.state.put(self.name, "sweep_total_pages", total)
        if not count and page <= total:
            # An empty page inside the feed is a failed request, not the end.
            raise ValueError(
                f"LC returned an empty page {page} of {total} in {category}"
            )
        if page < total:
            ctx.state.put(self.name, "sweep_page", page + 1)
            ctx.checkpoint()
            return False
        if index + 1 < len(CATEGORIES):
            # The page first: a stop between these writes reads a category
            # again, and never skips the start of the next one.
            ctx.state.put(self.name, "sweep_page", 1)
            ctx.state.put(self.name, "sweep_total_pages", None)
            ctx.state.put(self.name, "sweep_category", index + 1)
            ctx.checkpoint()
            return False
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        for key in ("sweep_page", "sweep_total_pages", "sweep_category"):
            ctx.state.put(self.name, key, None)
