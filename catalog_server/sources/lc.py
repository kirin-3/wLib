# SPDX-License-Identifier: GPL-3.0-or-later
"""LewdCorner's login-gated latest-updates feed (90 games per page, about 105 pages).

`cat=Games` returns the Games and AI Games forums (and, for a Plus account,
their Plus forums), sorted strictly by each item's `timestamp`, the time of
its last update. Only items in the game forums are kept; other forums are
skipped and counted in the log. The feed answers only a logged-in account: an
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

from ..net import Pacer, Response
from .base import SourceContext

log = logging.getLogger(__name__)

PER_PAGE = 90
FEED_URL = (
    "https://lewdcorner.com/latest-updates/api"
    + f"?page={{page}}&per_page={PER_PAGE}&cat=Games&sort=date"
)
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
        # A compact item names no forum; `cat=Games` lists only the game forums.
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


class LcSource:
    name: str = "lc"

    def _fetch(
        self, ctx: SourceContext, page: int
    ) -> tuple[list[dict[str, object]], int, int | None, bool]:
        response = ctx.pacer.request(
            self.name, FEED_URL.format(page=page), ok_statuses=_LOGIN_STATUSES
        )
        # A lost login raises LcLoginError: this step stores nothing and ends,
        # and the guest steps still run.
        payload = _payload(response)
        rows, names, count, pages, has_more = parse_page(
            payload, ctx.catalog.lc_prefix_ids_by_name()
        )
        ctx.catalog.upsert_lc_prefix_names(names)
        ctx.upsert("lc_threads", "thread_id", rows)
        return rows, count, pages, has_more

    def incremental(self, ctx: SourceContext) -> None:
        high_water = ctx.state.get(self.name, "hwm_ts")
        if not isinstance(high_water, int):
            return
        newest = high_water
        page = 1
        while True:
            rows, _count, pages, has_more = self._fetch(ctx, page)
            stamps = [row["ts"] for row in rows if isinstance(row["ts"], int)]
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
        ctx.state.put(self.name, "hwm_ts", newest)

    def sweep_due(self, ctx: SourceContext) -> bool:
        del ctx
        return True

    def sweep_step(self, ctx: SourceContext) -> bool:
        page = ctx.state.get(self.name, "sweep_page", 1)
        page = page if isinstance(page, int) and page > 0 else 1
        rows, count, fetched_pages, _has_more = self._fetch(ctx, page)
        if fetched_pages is None:
            # A reply without its total must not end the sweep: every later
            # page would be marked removed. Use the count from earlier pages.
            stored = ctx.state.get(self.name, "sweep_total_pages")
            if not isinstance(stored, int) or stored <= 0 or page == 1:
                raise ValueError(f"LC returned page {page} without a total")
            fetched_pages = stored
        total = fetched_pages
        if page == 1 and ctx.state.get(self.name, "hwm_ts") is None:
            stamps = [row["ts"] for row in rows if isinstance(row["ts"], int)]
            if stamps:
                ctx.state.put(self.name, "hwm_ts", max(stamps))
        ctx.state.put(self.name, "sweep_total_pages", total)
        if not count and page <= total:
            # An empty page inside the feed is a failed request, not the end.
            raise ValueError(f"LC returned an empty page {page} of {total}")
        if page >= total:
            return True
        ctx.state.put(self.name, "sweep_page", page + 1)
        ctx.checkpoint()
        return False

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(self.name, "sweep_page", None)
