# SPDX-License-Identifier: GPL-3.0-or-later
"""itch.io: games in itch.io's NSFW listing and games other entries name (design D13).

- NSFW games: every game of itch.io's own NSFW listing
  (`/games/newest/nsfw.xml?page=N`, newest update first). The user tag
  `nsfw` is not used: creators set it freely.
- Named games: every itch ID (`creator/game`) a current F95 or LC first
  post states, when its `data.json` answers.

The feed gives title, cover, short text, platforms and the creation and
update dates. A game's `data.json` (authors, tags, itch ID, screenshots) is
read only when the game is new or its update date changed. No price is
stored, and no date becomes a version. Screenshot links stay in the
builder's state.sqlite (`itch_gallery`), out of the published catalog.

The weekly sweep has two paths that take turns, one feed page or one batch
of `NAMED_STEP` named games per background step, while both have work: a
long feed does not hold back the named games. The next turn is saved before
any request, and each game's outcome per path (404s included) in
`sweep_outcomes`, so a restart goes on where the step stopped and a replayed
page or batch counts once. A named game that turns up behind the cursor is
read on the next pass over the list. The sweep completes only when the feed
ended and no named game is left. itch.io cuts the feed off (HTTP 404 after
page 200 in December 2026) however many games it lists, so after a cut feed
the sweep also reads the `data.json` of each game it would mark removed, and
keeps those that still answer. The fresh lane reads feed pages until it
reaches games updated before its last run, and up to `FRESH_MAX_NAMED` named
games that no sweep read yet; before the first complete sweep it leaves the
named games to the sweep. A game missing from two complete sweeps is marked
removed, after a cut feed only when its `data.json` is gone too.
"""

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from datetime import UTC, timedelta
from email.utils import parsedate_to_datetime
from typing import cast

from ..net import BudgetExhausted, HttpStatusError, RateLimited, Response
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
# Screenshot links kept from a data.json: itch.io's image host only, at most
# this many, in page order.
MAX_SCREENSHOTS = 20
_IMAGE_RE = re.compile(r"^https://img\.itch\.zone/[A-Za-z0-9%=+/._~-]{1,500}$")

# Sweep paths and the outcomes `sweep_outcomes` keeps for each game.
PATH_FEED = "feed"
PATH_NAMED = "named"
PATH_CHECK = "check"  # after a cut feed: games the sweep would mark removed
# State key: staged galleries were moved to `asset_revision` once.
GALLERY_BACKFILL_KEY = "gallery_revision_backfill"
OUTCOME_LISTED = "listed"  # on a stored feed page; details not read yet
OUTCOME_UNCHANGED = "unchanged"  # same update date: no data.json read
OUTCOME_OK = "ok"  # data.json read and stored
OUTCOME_MISSING = "missing"  # data.json gave 404 or no game
OUTCOME_COVERED = "covered"  # the named path read its data.json in this sweep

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
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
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
                "created_at": _iso(_child_text(item, "createDate")),
                "nsfw": 1,
                "url": f"https://{identity.split('/')[0]}.itch.io/{identity.split('/')[1]}",
            }
        )
    return rows


def _screenshots(value: object, cover: str | None) -> list[str]:
    """Safe screenshot links in page order, without the cover and repeats."""
    if not isinstance(value, list):
        return []
    found: list[str] = []
    for item in cast(list[object], value):
        if not isinstance(item, str):
            continue
        url = item.strip()
        if url == cover or url in found or not _IMAGE_RE.match(url):
            continue
        found.append(url)
        if len(found) >= MAX_SCREENSHOTS:
            break
    return found


def parse_data(payload: object) -> dict[str, object] | None:
    """Authors, tags, itch ID, title, cover and screenshots from a game's `data.json`."""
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
    cover_url = cover.strip() if isinstance(cover, str) and cover.strip() else None
    return {
        "itch_id": itch_id
        if isinstance(itch_id, int) and not isinstance(itch_id, bool)
        else None,
        "title": title.strip(),
        "developers": list(dict.fromkeys(authors)),
        "tag_slugs": list(dict.fromkeys(tags)),
        "cover_url": cover_url,
        "screenshots": _screenshots(data.get("screenshots"), cover_url),
    }


def gallery_revision(urls: Sequence[str]) -> str:
    """A digest of a game's screenshot links: the revision its optional
    gallery is bound to. The same links in the same order give the same value.

    The feed's `updated_at` cannot be the revision: a game that only a forum
    post names is read without the feed and has none."""
    payload = json.dumps(list(urls), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _screenshot_list(data: Mapping[str, object]) -> list[str]:
    shots = data.get("screenshots")
    if not isinstance(shots, list):
        return []
    return [str(url) for url in cast(list[object], shots)]


def _detail_fields(data: Mapping[str, object]) -> dict[str, object]:
    """The `itch_games` columns a data.json read sets. A missing ID or cover,
    empty author and tag lists and a read without screenshots keep what is
    stored."""
    fields: dict[str, object] = {"title": data["title"]}
    for key in ("itch_id", "cover_url"):
        if data.get(key) is not None:
            fields[key] = data[key]
    for key in ("developers", "tag_slugs"):
        if data.get(key):
            fields[key] = data[key]
    if shots := _screenshot_list(data):
        fields["asset_revision"] = gallery_revision(shots)
    return fields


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


# Counts and times of one path in `sweep_stats`; no game IDs or links.
Tally = dict[str, object]


def _bump(tally: Tally | None, key: str) -> None:
    if tally is not None:
        count = tally.get(key)
        tally[key] = (count if isinstance(count, int) else 0) + 1


class ItchSource:
    name: str = SITE

    def _data(
        self, ctx: SourceContext, identity: str, tally: Tally | None = None
    ) -> dict[str, object] | None:
        """A game's `data.json` values; None for a game itch.io does not know."""
        _bump(tally, "attempts")
        try:
            response: Response = ctx.pacer.request(
                SITE, data_url(identity), ok_statuses=frozenset({404})
            )
            if response.status == 404:
                return None
            return parse_data(response.json())
        except (BudgetExhausted, RateLimited):
            raise
        except ConnectionError:
            _bump(tally, "failures")
            # The transport error contains the game URL. Keep it out of
            # both the operator report and the logged traceback.
            raise ConnectionError("itch.io detail request failed") from None
        except Exception:
            _bump(tally, "failures")
            raise

    def _keep_gallery(
        self, ctx: SourceContext, identity: str, data: Mapping[str, object]
    ) -> None:
        """Stage the read's screenshot links under their digest (the core
        row's `asset_revision`); a read without any keeps the old ones."""
        shots = _screenshot_list(data)
        if not shots:
            return
        ctx.state.put_itch_gallery(identity, gallery_revision(shots), shots, ctx.now())

    def _backfill_gallery_revisions(self, ctx: SourceContext) -> None:
        """Once: bind galleries staged under the feed's `updated_at` (before
        `asset_revision` existed) to their digest, when the core row still has
        that `updated_at`. Other staged galleries wait for the next read."""
        if ctx.state.get(SITE, GALLERY_BACKFILL_KEY) == "1":
            return
        staged = ctx.state.itch_gallery()
        rows = cast(
            list[tuple[str, object, object]],
            ctx.catalog.conn.execute(
                "SELECT id, updated_at, asset_revision FROM itch_games "
                + "WHERE removed_at IS NULL"
            ).fetchall(),
        )
        now = ctx.now()
        moved: dict[str, str] = {}
        for identity, updated_at, asset_revision in rows:
            found = staged.get(str(identity))
            if found is None or asset_revision is not None:
                continue
            revision, urls = found
            if not urls:
                continue
            digest = gallery_revision(urls)
            # A rerun after a stop between the two writes finds the digest staged.
            if revision != digest and (
                not isinstance(updated_at, str) or revision != updated_at
            ):
                continue
            if revision != digest:
                ctx.state.put_itch_gallery(str(identity), digest, urls, now)
            moved[str(identity)] = digest
        ctx.catalog.set_itch_asset_revisions(moved)
        ctx.state.put(SITE, GALLERY_BACKFILL_KEY, "1")

    def _store_page(
        self,
        ctx: SourceContext,
        rows: list[dict[str, object]],
        generation: str | None = None,
        tally: Tally | None = None,
    ) -> None:
        """Store a feed page; read `data.json` for new and changed games.

        In a sweep (`generation`), a game the named path already read in this
        sweep is not read again, and each game's outcome is kept once.
        """
        unique = {str(row["id"]): row for row in rows}
        stored = _stored_updates(ctx.catalog, list(unique))
        named: dict[str, str] = {}
        known: dict[str, str] = {}
        if generation is not None:
            named = ctx.state.outcomes(SITE, generation, PATH_NAMED)
            known = ctx.state.outcomes(SITE, generation, PATH_FEED)
        pending: list[dict[str, object]] = []
        for identity, row in unique.items():
            # Omit missing columns from the upsert so a sparse feed never
            # erases the cover from a named read or other confirmed facts.
            fields = {k: v for k, v in row.items() if v is not None and v != []}
            previous = stored.get(identity)
            updated = row["updated_at"]
            if (
                isinstance(previous, str)
                and isinstance(updated, str)
                and updated < previous
            ):
                # A fresh check overtook a suspended page. Keep the newer row.
                ctx.catalog.touch("itch_games", "id", [identity], ctx.now())
                outcome = OUTCOME_UNCHANGED
            elif identity in stored and (updated is None or updated == previous):
                ctx.upsert("itch_games", "id", [fields])
                outcome = OUTCOME_UNCHANGED
            elif named.get(identity) == OUTCOME_OK and known.get(identity) in (
                None,
                OUTCOME_LISTED,
            ):
                ctx.upsert("itch_games", "id", [fields])
                outcome = OUTCOME_COVERED
            else:
                pending.append(fields)
                outcome = OUTCOME_LISTED
            if outcome != OUTCOME_UNCHANGED or known.get(identity) in (
                None,
                OUTCOME_LISTED,
            ):
                self._outcome(ctx, generation, PATH_FEED, identity, outcome)
        for fields in pending:
            identity = str(fields["id"])
            data = self._data(ctx, identity, tally)
            if data is not None:
                fields = {**_detail_fields(data), **fields}
                self._keep_gallery(ctx, identity, data)
            ctx.upsert("itch_games", "id", [fields])
            outcome = OUTCOME_OK if data is not None else OUTCOME_MISSING
            self._outcome(ctx, generation, PATH_FEED, identity, outcome)
            if tally is not None:
                tally["last_progress_at"] = ctx.now()

    def _outcome(
        self,
        ctx: SourceContext,
        generation: str | None,
        path: str,
        identity: str,
        outcome: str,
    ) -> None:
        if generation is not None:
            ctx.state.record_outcome(
                SITE, generation, path, identity, outcome, ctx.now()
            )

    def _read_named(
        self,
        ctx: SourceContext,
        ids: Sequence[str],
        cursor_key: str | None = None,
        generation: str | None = None,
        tally: Tally | None = None,
        path: str = PATH_NAMED,
    ) -> None:
        """Read each game's data.json; after each game, keep its outcome on
        `path` and move `cursor_key` to it. A pause or error leaves the game
        pending."""
        for index, identity in enumerate(ids):
            data = self._data(ctx, identity, tally)
            if data is not None:
                creator, game = identity.split("/", 1)
                ctx.upsert(
                    "itch_games",
                    "id",
                    [
                        {
                            "id": identity,
                            **_detail_fields(data),
                            "url": f"https://{creator}.itch.io/{game}",
                        }
                    ],
                )
                self._keep_gallery(ctx, identity, data)
            outcome = OUTCOME_OK if data is not None else OUTCOME_MISSING
            self._outcome(ctx, generation, path, identity, outcome)
            if tally is not None:
                tally["last_progress_at"] = ctx.now()
                remaining = tally.get("pending")
                if isinstance(remaining, int):
                    tally["pending"] = remaining - 1
            if cursor_key is not None:
                ctx.state.put(SITE, cursor_key, identity)
            if index + 1 < len(ids):
                ctx.checkpoint()

    def _page(self, ctx: SourceContext, page: int) -> list[dict[str, object]] | None:
        """The rows of a feed page; None past the last page itch.io serves.
        A 404 for the first page is an error."""
        response = ctx.pacer.request(
            SITE,
            FEED_URL.format(page=page),
            ok_statuses=frozenset({404}) if page > 1 else frozenset(),
        )
        if response.status == 404:
            return None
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

    def _fresh_named(self, ctx: SourceContext, generation: str | None) -> None:
        """Read up to `FRESH_MAX_NAMED` named games that no sweep read yet."""
        read_value = ctx.state.get(SITE, "named_read")
        if not isinstance(read_value, list):
            # No complete sweep yet: the sweep reads every named game.
            return
        read = {str(v) for v in cast(list[object], read_value)}
        if generation is not None:
            read.update(ctx.state.outcomes(SITE, generation, PATH_NAMED))
        named = named_game_ids(ctx.catalog)
        stored = set(_stored_updates(ctx.catalog, sorted(named - read)))
        new = sorted(named - read - stored)[:FRESH_MAX_NAMED]
        if not new:
            return
        done: list[str] = []
        try:
            for identity in new:
                self._read_named(ctx, [identity], generation=generation)
                done.append(identity)
        finally:
            # A game itch.io does not know (404) is read again only by the next sweep.
            if done:
                ctx.state.put(SITE, "named_read", sorted(read | set(done)))

    def incremental(self, ctx: SourceContext) -> None:
        # Fresh checks can run between two weekly steps. Share successful
        # reads and misses so neither path spends the budget on them again.
        self._backfill_gallery_revisions(ctx)
        started_at = ctx.state.get(SITE, "sweep_started_at")
        generation = started_at if isinstance(started_at, str) else None
        self._fresh_named(ctx, generation)
        since = ctx.state.get(SITE, "updated_since")
        if not isinstance(since, str):
            return
        started = ctx.now()
        for page in range(1, FRESH_MAX_PAGES + 1):
            rows = self._page(ctx, page)
            if rows is None:
                break
            self._store_page(ctx, rows, generation)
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

    def _generation(self, ctx: SourceContext) -> str:
        """The sweep's generation: its `sweep_started_at`."""
        started = ctx.state.get(SITE, "sweep_started_at")
        if not isinstance(started, str):
            started = ctx.now()
            ctx.state.put(SITE, "sweep_started_at", started)
        return started

    def _stats(self, ctx: SourceContext, generation: str) -> dict[str, object]:
        """This sweep's `sweep_stats`; a new sweep starts them, and its outcomes, anew."""
        stats = ctx.state.get(SITE, "sweep_stats")
        if isinstance(stats, dict):
            found = cast(dict[str, object], stats)
            if found.get("generation") == generation:
                return found
        ctx.state.clear_outcomes(SITE, keep=generation)
        return {
            "generation": generation,
            PATH_FEED: {"pages": 0, "attempts": 0},
            PATH_NAMED: {"attempts": 0},
            PATH_CHECK: {"attempts": 0},
        }

    def sweep_step(self, ctx: SourceContext) -> bool:
        self._backfill_gallery_revisions(ctx)
        generation = self._generation(ctx)
        stats = self._stats(ctx, generation)
        feed = cast(Tally, stats[PATH_FEED])
        named = cast(Tally, stats[PATH_NAMED])
        # Absent in a sweep an older builder started.
        check = cast(Tally, stats.setdefault(PATH_CHECK, {"attempts": 0}))
        try:
            # A restart during a cooldown must not consume the saved turn.
            reason = ctx.pacer.paused.get(SITE)
            if reason is not None:
                raise RateLimited(SITE, reason)
            done = self._sweep_turn(ctx, generation, feed, named, check)
            stats["stopped"] = None
            stats["completed"] = done
            return done
        except RateLimited as exc:
            stats["stopped"] = exc.reason
            raise
        except BudgetExhausted:
            stats["stopped"] = "request budget used up"
            raise
        except HttpStatusError as exc:
            stats["stopped"] = f"HTTP {exc.status}"
            raise
        except Exception as exc:
            stats["stopped"] = type(exc).__name__
            raise
        finally:
            counts = ctx.state.outcome_counts(SITE, generation)
            feed["outcomes"] = counts.get(PATH_FEED, {})
            named["outcomes"] = counts.get(PATH_NAMED, {})
            check["outcomes"] = counts.get(PATH_CHECK, {})
            stats["updated_at"] = ctx.now()
            ctx.state.put(SITE, "sweep_stats", stats)

    def _sweep_turn(
        self,
        ctx: SourceContext,
        generation: str,
        feed: Tally,
        named_tally: Tally,
        check_tally: Tally,
    ) -> bool:
        """One feed page or one named batch, then the check of missing games;
        True when the sweep is complete."""
        feed_done = ctx.state.get(SITE, "sweep_feed_done") is True
        named = named_game_ids(ctx.catalog)
        pending = self._named_pending(ctx, generation, named)
        named_tally["pending"] = len(pending)
        if feed_done and not pending:
            return self._check_and_close(ctx, generation, named, check_tally)
        lane = PATH_NAMED
        if not feed_done and (
            not pending or ctx.state.get(SITE, "sweep_turn") != PATH_NAMED
        ):
            lane = PATH_FEED
        if not feed_done and pending:
            # Saved before any request: after a pause or restart the other
            # path has the next turn.
            ctx.state.put(
                SITE, "sweep_turn", PATH_NAMED if lane == PATH_FEED else PATH_FEED
            )
        if lane == PATH_FEED:
            if self._feed_step(ctx, generation, feed):
                return False
            # The feed ended; the named games may use the rest of this step.
            if not pending:
                return self._check_and_close(ctx, generation, named, check_tally)
        after = ctx.state.get(SITE, "sweep_named_after")
        after = after if isinstance(after, str) else ""
        batch = [identity for identity in pending if identity > after][:NAMED_STEP]
        if not batch:
            # This pass reached the end of the list: games that turned up
            # behind the cursor are read on the next pass.
            batch = pending[:NAMED_STEP]
        self._read_named(ctx, batch, "sweep_named_after", generation, named_tally)
        if (
            len(pending) > len(batch)
            or ctx.state.get(SITE, "sweep_feed_done") is not True
        ):
            return False
        return self._check_and_close(ctx, generation, named, check_tally)

    def _feed_step(self, ctx: SourceContext, generation: str, tally: Tally) -> bool:
        """Read and store the next feed page; False when the feed ended."""
        page = ctx.state.get(SITE, "sweep_page", 1)
        page = page if isinstance(page, int) and page > 0 else 1
        # The live listing can shift during a six-hour pause. Resume the
        # exact parsed page, even if only one request per turn succeeds.
        # Keep this private payload out of the source's status keyspace.
        saved = ctx.state.get("itch_feed", "pending_page")
        cache = cast(dict[str, object], saved) if isinstance(saved, dict) else {}
        if cache.get("generation") == generation and cache.get("page") == page:
            rows: list[dict[str, object]] | None = cast(
                list[dict[str, object]], cache["rows"]
            )
        else:
            if page == 1:
                ctx.state.put(SITE, "sweep_updated_since", ctx.now())
            _bump(tally, "attempts")
            try:
                rows = self._page(ctx, page)
            except (BudgetExhausted, RateLimited):
                raise
            except Exception:
                _bump(tally, "failures")
                raise
            if rows:
                ctx.state.put(
                    "itch_feed",
                    "pending_page",
                    {"generation": generation, "page": page, "rows": rows},
                )
        if not rows:
            if rows is None:
                # Cut off, not finished: games past this page may still exist.
                ctx.state.put(SITE, "sweep_feed_cut", True)
                tally["cut"] = True
            ctx.state.put(SITE, "sweep_feed_done", True)
            tally["done"] = True
            return False
        self._store_page(ctx, rows, generation, tally)
        ctx.state.put(SITE, "sweep_page", page + 1)
        ctx.state.put("itch_feed", "pending_page", None)
        _bump(tally, "pages")
        tally["last_progress_at"] = ctx.now()
        ctx.checkpoint()
        return True

    def _named_pending(
        self, ctx: SourceContext, generation: str, named: set[str]
    ) -> list[str]:
        """Named games with no outcome in this sweep, in ID order. A game either
        path stored in this sweep needs no named read."""
        done = ctx.state.outcomes(SITE, generation, PATH_NAMED)
        return sorted(named - self._sweep_seen(ctx) - set(done))

    def _unchecked(
        self, ctx: SourceContext, generation: str, named: set[str]
    ) -> list[str]:
        """After a cut feed: the games closing this sweep would mark removed
        and whose data.json this sweep did not read yet, in ID order."""
        previous = ctx.state.get(SITE, "previous_sweep_started_at")
        if ctx.state.get(SITE, "sweep_feed_cut") is not True or not isinstance(
            previous, str
        ):
            return []
        done = ctx.state.outcomes(SITE, generation, PATH_CHECK)
        # `_close` keeps the named games.
        return sorted(ctx.catalog.missing_keys(SITE, previous) - named - set(done))

    def _check_and_close(
        self, ctx: SourceContext, generation: str, named: set[str], tally: Tally
    ) -> bool:
        """Read one batch of missing games (a game that answers counts as seen);
        close the sweep and return True when none is left."""
        unchecked = self._unchecked(ctx, generation, named)
        if unchecked:
            tally["pending"] = len(unchecked)
            batch = unchecked[:NAMED_STEP]
            self._read_named(ctx, batch, None, generation, tally, PATH_CHECK)
            if len(unchecked) > len(batch):
                return False
        return self._close(ctx, named)

    def _close(self, ctx: SourceContext, named: set[str]) -> bool:
        # Every named game was read in this sweep; the fresh lane reads new ones.
        # A linked game with a missing detail endpoint is still referenced.
        # Protect existing rows only after both passes, so a named miss
        # cannot mask a later feed read or create a placeholder game.
        if named:
            ctx.catalog.touch(
                "itch_games", "id", named - self._sweep_seen(ctx), ctx.now()
            )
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
        ctx.state.put("itch_feed", "pending_page", None)
        ctx.state.put(SITE, "sweep_feed_done", None)
        ctx.state.put(SITE, "sweep_feed_cut", None)
        ctx.state.put(SITE, "sweep_named_after", None)
        ctx.state.put(SITE, "sweep_turn", None)
        # `sweep_stats` stays as the report of the finished sweep.
        ctx.state.clear_outcomes(SITE)
        since = ctx.state.get(SITE, "sweep_updated_since")
        if isinstance(since, str) and ctx.state.get(SITE, "updated_since") is None:
            ctx.state.put(SITE, "updated_since", since)
        ctx.state.put(SITE, "sweep_updated_since", None)
