# SPDX-License-Identifier: GPL-3.0-or-later
"""itch.io: games in itch.io's NSFW listing and games other entries name (design D13).

- NSFW games: every game of itch.io's own NSFW listing
  (`/games/newest/nsfw.xml?page=N`, newest update first). The user tag
  `nsfw` is not used: creators set it freely.
- Named games: every itch ID (`creator/game`) a current F95 or LC first
  post states, when its `data.json` answers.

The feed gives title, cover, short text, platforms and the update date. A
game's `data.json` (authors, tags, itch ID) is read only when the game is
new or its update date changed. No price is stored.

The weekly sweep reads every feed page, then the named games it has not
seen, `NAMED_STEP` games per background step; a stored cursor lets it go on
after a yield. The fresh lane reads feed pages until it reaches games updated
before its last run, and up to `FRESH_MAX_NAMED` named games that no sweep
read yet; before the first complete sweep it leaves the named games to the
sweep. A game missing from two complete sweeps is marked removed.
"""

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import cast

from ..net import Response
from ..store import CatalogStore
from .base import SourceContext, cap_description, periodic_sweep_due

SITE = "itch"
FEED_URL = "https://itch.io/games/newest/nsfw.xml?page={page}"
SWEEP_INTERVAL = timedelta(days=7)
# The fresh lane never reads more feed pages than this in one check.
FRESH_MAX_PAGES = 30
# Named games (data.json) one sweep step reads; small, so the other sources
# get their turns between steps. Thousands wait for the first sweep.
NAMED_STEP = 20
# Newly named games the fresh lane reads in one check; the rest wait an hour.
FRESH_MAX_NAMED = 20
_LINK_RE = re.compile(r"^https://([a-z0-9-]+)\.itch\.io/([a-z0-9_-]+)/?$", re.I)
_ID_RE = re.compile(r"^([a-z0-9-]+)/([a-z0-9_-]+)$")
_TAG_RE = re.compile(r"<[^>]*>")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_PLATFORMS = ("windows", "linux", "osx", "android", "html")

_NAMED_QUERIES = (
    """
    SELECT json_extract(j.value, '$.id') FROM f95_threads t
    JOIN f95_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok',
    json_each(d.external_ids, '$.itch') j
    WHERE t.removed_at IS NULL
    """,
    """
    SELECT json_extract(j.value, '$.id') FROM lc_threads t
    JOIN lc_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok'
      AND d.origin IS NULL,
    json_each(d.external_ids, '$.itch') j
    WHERE t.removed_at IS NULL
    """,
)


def game_id(value: object) -> str:
    """`creator/game` in lower case from an ID or a game link; empty otherwise."""
    text = str(value or "").strip()
    match = _LINK_RE.match(text)
    if match:
        return f"{match.group(1)}/{match.group(2)}".lower()
    text = text.lower()
    return text if _ID_RE.match(text) else ""


def data_url(identity: str) -> str:
    creator, game = identity.split("/", 1)
    return f"https://{creator}.itch.io/{game}/data.json"


def named_game_ids(catalog: CatalogStore) -> set[str]:
    """Every itch game ID a current F95 or LC first post states (creator pages skipped)."""
    named: set[str] = set()
    for query in _NAMED_QUERIES:
        for (value,) in cast(
            list[tuple[object]], catalog.conn.execute(query).fetchall()
        ):
            if identity := game_id(value):
                named.add(identity)
    return named


def _child_text(item: ET.Element, name: str) -> str:
    found = item.find(name)
    return (found.text or "").strip() if found is not None else ""


def _iso(value: str) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _short_text(raw: str) -> str | None:
    text = html.unescape(_TAG_RE.sub(" ", raw))
    text = " ".join(text.split())
    return cap_description(text) or None


def parse_feed(body: bytes) -> list[dict[str, object]]:
    """The feed rows of one page: games only, without authors and tags."""
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        # An RSS feed has no document type; entities could blow up the parser.
        raise ValueError("itch.io feed has a document type")
    root = ET.fromstring(body)
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ValueError("itch.io answer is not an RSS feed")
    rows: list[dict[str, object]] = []
    for item in channel.findall("item"):
        link = _child_text(item, "link")
        identity = game_id(link)
        title = _child_text(item, "plainTitle")
        if not identity or not title:
            continue
        platforms_node = item.find("platforms")
        platforms = (
            [
                name
                for name in _PLATFORMS
                if (node := platforms_node.find(name)) is not None
                and (node.text or "").strip() == "yes"
            ]
            if platforms_node is not None
            else []
        )
        rows.append(
            {
                "id": identity,
                "title": title,
                "cover_url": _child_text(item, "imageurl") or None,
                "description": _short_text(_child_text(item, "description")),
                "platforms": platforms,
                "updated_at": _iso(_child_text(item, "updateDate")),
                "nsfw": 1,
                "url": f"https://{identity.split('/')[0]}.itch.io/{identity.split('/')[1]}",
            }
        )
    return rows


def parse_data(payload: object) -> dict[str, object] | None:
    """Authors, tags, itch ID, title and cover from a game's `data.json`."""
    if not isinstance(payload, dict):
        return None
    data = cast(dict[str, object], payload)
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    authors_raw = data.get("authors")
    authors = (
        [
            name.strip()
            for author in cast(list[object], authors_raw)
            if isinstance(author, dict)
            and isinstance(name := cast(dict[str, object], author).get("name"), str)
            and name.strip()
        ]
        if isinstance(authors_raw, list)
        else []
    )
    tags_raw = data.get("tags")
    tags = (
        [
            tag.strip().lower()
            for tag in cast(list[object], tags_raw)
            if isinstance(tag, str) and _SLUG_RE.match(tag.strip().lower())
        ]
        if isinstance(tags_raw, list)
        else []
    )
    itch_id = data.get("id")
    cover = data.get("cover_image")
    return {
        "itch_id": itch_id
        if isinstance(itch_id, int) and not isinstance(itch_id, bool)
        else None,
        "title": title.strip(),
        "developers": list(dict.fromkeys(authors)),
        "tag_slugs": list(dict.fromkeys(tags)),
        "cover_url": cover.strip()
        if isinstance(cover, str) and cover.strip()
        else None,
    }


def _stored_updates(catalog: CatalogStore, ids: Sequence[str]) -> dict[str, object]:
    """Stored `updated_at` by game ID, for the given IDs that are stored."""
    found: dict[str, object] = {}
    for offset in range(0, len(ids), 500):
        chunk = list(ids[offset : offset + 500])
        marks = ", ".join("?" for _ in chunk)
        for identity, updated in cast(
            list[tuple[str, object]],
            catalog.conn.execute(
                f"SELECT id, updated_at FROM itch_games WHERE id IN ({marks})", chunk
            ).fetchall(),
        ):
            found[str(identity)] = updated
    return found


class ItchSource:
    name: str = SITE

    def _data(self, ctx: SourceContext, identity: str) -> dict[str, object] | None:
        """A game's `data.json` values; None for a game itch.io does not know."""
        response: Response = ctx.pacer.request(
            SITE, data_url(identity), ok_statuses=frozenset({404})
        )
        if response.status == 404:
            return None
        return parse_data(response.json())

    def _store_page(self, ctx: SourceContext, rows: list[dict[str, object]]) -> None:
        """Store a feed page; read `data.json` for new and changed games."""
        stored = _stored_updates(ctx.catalog, [str(row["id"]) for row in rows])
        unchanged = [
            row
            for row in rows
            if row["id"] in stored and stored[str(row["id"])] == row["updated_at"]
        ]
        ctx.upsert("itch_games", "id", unchanged)
        for row in rows:
            if row in unchanged:
                continue
            data = self._data(ctx, str(row["id"]))
            full: dict[str, object] = {
                **row,
                "itch_id": None,
                "developers": cast(list[str], []),
                "tag_slugs": cast(list[str], []),
            }
            if data is not None:
                full["itch_id"] = data["itch_id"]
                full["developers"] = data["developers"]
                full["tag_slugs"] = data["tag_slugs"]
                full["cover_url"] = row["cover_url"] or data["cover_url"]
            ctx.upsert("itch_games", "id", [full])

    def _read_named(
        self, ctx: SourceContext, ids: Sequence[str], cursor_key: str | None = None
    ) -> None:
        """Read each game's data.json; after each game, store it in `cursor_key`."""
        for index, identity in enumerate(ids):
            data = self._data(ctx, identity)
            if data is not None:
                creator, game = identity.split("/", 1)
                ctx.upsert(
                    "itch_games",
                    "id",
                    [
                        {
                            "id": identity,
                            **data,
                            "url": f"https://{creator}.itch.io/{game}",
                        }
                    ],
                )
            if cursor_key is not None:
                ctx.state.put(SITE, cursor_key, identity)
            if index + 1 < len(ids):
                ctx.checkpoint()

    def _page(self, ctx: SourceContext, page: int) -> list[dict[str, object]]:
        response = ctx.pacer.request(SITE, FEED_URL.format(page=page))
        rows = parse_feed(response.body)
        if page == 1 and not rows:
            listed = cast(
                tuple[int] | None,
                ctx.catalog.conn.execute(
                    "SELECT 1 FROM itch_games WHERE removed_at IS NULL AND nsfw = 1 "
                    + "LIMIT 1"
                ).fetchone(),
            )
            if listed is not None:
                # The listing is never empty on a working site.
                raise ValueError("itch.io sent an empty first feed page")
        return rows

    # --- fresh lane ---

    def _fresh_named(self, ctx: SourceContext) -> None:
        """Read up to `FRESH_MAX_NAMED` named games that no sweep read yet."""
        read_value = ctx.state.get(SITE, "named_read")
        if not isinstance(read_value, list):
            # No complete sweep yet: the sweep reads every named game.
            return
        read = {str(v) for v in cast(list[object], read_value)}
        named = named_game_ids(ctx.catalog)
        stored = set(_stored_updates(ctx.catalog, sorted(named - read)))
        new = sorted(named - read - stored)[:FRESH_MAX_NAMED]
        if not new:
            return
        done: list[str] = []
        try:
            for identity in new:
                self._read_named(ctx, [identity])
                done.append(identity)
        finally:
            # A game itch.io does not know (404) is read again only by the next sweep.
            if done:
                ctx.state.put(SITE, "named_read", sorted(read | set(done)))

    def incremental(self, ctx: SourceContext) -> None:
        self._fresh_named(ctx)
        since = ctx.state.get(SITE, "updated_since")
        if not isinstance(since, str):
            return
        started = ctx.now()
        for page in range(1, FRESH_MAX_PAGES + 1):
            rows = self._page(ctx, page)
            self._store_page(ctx, rows)
            newer = [
                row
                for row in rows
                if isinstance(row["updated_at"], str)
                and str(row["updated_at"]) >= since
            ]
            if not rows or len(newer) < len(rows):
                break
            ctx.checkpoint()
        ctx.state.put(SITE, "updated_since", started)

    # --- weekly sweep ---

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, SITE, SWEEP_INTERVAL)

    def sweep_step(self, ctx: SourceContext) -> bool:
        if ctx.state.get(SITE, "sweep_feed_done") is not True:
            page = ctx.state.get(SITE, "sweep_page", 1)
            page = page if isinstance(page, int) and page > 0 else 1
            if page == 1:
                ctx.state.put(SITE, "sweep_updated_since", ctx.now())
            rows = self._page(ctx, page)
            if rows:
                self._store_page(ctx, rows)
                ctx.state.put(SITE, "sweep_page", page + 1)
                ctx.checkpoint()
                return False
            ctx.state.put(SITE, "sweep_feed_done", True)
        # The feed ended: read the named games this sweep has not seen, a few
        # per step, in ID order after the cursor.
        named = named_game_ids(ctx.catalog)
        after = ctx.state.get(SITE, "sweep_named_after")
        after = after if isinstance(after, str) else ""
        pending = [
            identity
            for identity in sorted(named - self._sweep_seen(ctx))
            if identity > after
        ]
        self._read_named(ctx, pending[:NAMED_STEP], "sweep_named_after")
        if len(pending) > NAMED_STEP:
            return False
        # Every named game was read in this sweep; the fresh lane reads new ones.
        ctx.state.put(SITE, "named_read", sorted(named))
        return True

    def _sweep_seen(self, ctx: SourceContext) -> set[str]:
        """The games this sweep stored so far."""
        started = ctx.state.get(SITE, "sweep_started_at")
        seen: set[str] = set()
        if isinstance(started, str):
            seen = {
                str(identity)
                for (identity,) in cast(
                    list[tuple[object]],
                    ctx.catalog.conn.execute(
                        "SELECT id FROM itch_games WHERE last_seen >= ?", (started,)
                    ).fetchall(),
                )
            }
        return seen

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(SITE, "sweep_page", None)
        ctx.state.put(SITE, "sweep_feed_done", None)
        ctx.state.put(SITE, "sweep_named_after", None)
        since = ctx.state.get(SITE, "sweep_updated_since")
        if isinstance(since, str) and ctx.state.get(SITE, "updated_since") is None:
            ctx.state.put(SITE, "updated_since", since)
        ctx.state.put(SITE, "sweep_updated_since", None)
