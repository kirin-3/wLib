# SPDX-License-Identifier: GPL-3.0-or-later
"""Steam: adult games and the games other catalog entries name (design D6).

Two kinds of apps are kept in `steam_apps`:

- Named apps: every Steam app ID a current VNDB release, Ryuugames post or
  F95 or LC first post states. These need no key.
- Adult apps: with the server's Steam Web API key, the weekly sweep pages
  through `IStoreService/GetAppList` (games only) and keeps the apps whose
  `content_descriptorids` hold 3 (Adult Only Sexual Content). The fresh
  lane asks `GetAppList` for the apps changed since the last fresh check.

Store values come from `IStoreBrowseService/GetItems`, which needs no key.
Only `GetAppList` requests carry the key, and errors and logs show URLs
without their query string (`net.loggable_url`).

The sweep reads every listed game, then the named apps and the stored apps
it has not read yet. An app read in neither of two complete sweeps (delisted,
no longer adult and not named) is marked removed.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import cast, override
from urllib.parse import quote, urlencode

from ..net import Response
from ..store import CatalogStore
from .base import SourceContext, cap_description, periodic_sweep_due

SITE = "steam"
GET_APP_LIST_URL = "https://api.steampowered.com/IStoreService/GetAppList/v1/"
GET_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
# Tag names for the tag map report; no key. Read once per sweep.
GET_TAG_LIST_URL = (
    "https://api.steampowered.com/IStoreService/GetTagList/v1/?language=english"
)
ASSET_ROOT = "https://shared.fastly.steamstatic.com/store_item_assets/"
# Apps per GetAppList page (Steam allows 50,000); each page is read in
# GetItems batches before the next page, so the stored queue stays small.
APP_LIST_PAGE = 10_000
# GetItems: the limit is the URL length. 280 apps (8.5 KB) got HTTP 414.
ITEMS_BATCH = 200
MAX_URL_CHARS = 7500
ADULT_DESCRIPTOR = 3
TAG_COUNT = 20
SWEEP_INTERVAL = timedelta(days=7)
# An asset file name: `header.jpg`, or for newer apps a hash folder and the
# name (`fbedd6412dcde3dc204536a601d7145576808888/header.jpg`).
_ASSET_NAME_RE = re.compile(r"(?:[0-9a-f]{8,64}/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*")
# `type` of a store item that is a game.
_GAME_TYPE = 0

_PHASE_LIST = "list"
_PHASE_TAIL = "tail"
_PHASE_DONE = "done"

_DATA_REQUEST: dict[str, object] = {
    "include_basic_info": True,
    "include_assets": True,
    "include_reviews": True,
    "include_tag_count": TAG_COUNT,
    "include_release": True,
}

# Steam app IDs that current catalog entries state.
_NAMED_QUERIES = (
    """
    SELECT j.value FROM ryuu_posts p, json_each(p.steam_ids) j
    WHERE p.removed_at IS NULL
    """,
    """
    SELECT j.value FROM vndb_releases r, json_each(r.steam_ids) j
    WHERE r.removed_at IS NULL
    """,
    """
    SELECT json_extract(j.value, '$.id') FROM f95_threads t
    JOIN f95_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok',
    json_each(d.external_ids, '$.steam') j
    WHERE t.removed_at IS NULL
    """,
    """
    SELECT json_extract(j.value, '$.id') FROM lc_threads t
    JOIN lc_thread_details d ON d.thread_id = t.thread_id AND d.status = 'ok'
      AND d.origin IS NULL,
    json_each(d.external_ids, '$.steam') j
    WHERE t.removed_at IS NULL
    """,
)


def is_refused(response: Response) -> bool:
    """A refused answer (403: a bad key or a blocked server) pauses Steam for
    6 hours like a 429 (the pacer pauses on 429 itself)."""
    return response.status == 403


def _app_id(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip()
    if not text.isdecimal() or text.startswith("0") or len(text) > 12:
        return None
    return int(text)


def named_app_ids(catalog: CatalogStore) -> set[int]:
    """Every Steam app ID a current catalog entry states."""
    named: set[int] = set()
    for query in _NAMED_QUERIES:
        for (value,) in cast(
            list[tuple[object]], catalog.conn.execute(query).fetchall()
        ):
            if (app_id := _app_id(value)) is not None:
                named.add(app_id)
    return named


def items_url(app_ids: Sequence[int]) -> str:
    query = {
        "ids": [{"appid": app_id} for app_id in app_ids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": _DATA_REQUEST,
    }
    return (
        f"{GET_ITEMS_URL}?input_json={quote(json.dumps(query, separators=(',', ':')))}"
    )


def app_list_url(
    key: str,
    *,
    last_appid: int = 0,
    since: int | None = None,
    limit: int = APP_LIST_PAGE,
) -> str:
    params: dict[str, object] = {
        "key": key,
        "include_games": "true",
        "include_dlc": "false",
        "include_software": "false",
        "include_videos": "false",
        "include_hardware": "false",
        "max_results": limit,
    }
    if last_appid:
        params["last_appid"] = last_appid
    if since is not None:
        params["if_modified_since"] = since
    return f"{GET_APP_LIST_URL}?{urlencode(params)}"


def first_batch(app_ids: Sequence[int]) -> list[int]:
    """The first GetItems batch: `ITEMS_BATCH` apps, fewer when the URL would be too long."""
    length = len(items_url([]))
    batch: list[int] = []
    for app_id in app_ids:
        cost = len(quote(f'{{"appid":{app_id}}},'))
        if batch and (len(batch) >= ITEMS_BATCH or length + cost > MAX_URL_CHARS):
            break
        batch.append(app_id)
        length += cost
    return batch


def _dict(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], value)
        if isinstance(item, dict)
    ]


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _ints(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [
        number
        for item in cast(list[object], value)
        if (number := _int(item)) is not None
    ]


def _names(value: object) -> list[str]:
    return list(
        dict.fromkeys(
            name for entry in _dicts(value) if (name := _text(entry.get("name")))
        )
    )


def _asset(assets: Mapping[str, object], name: str) -> str | None:
    file_name = _text(assets.get(name))
    pattern = _text(assets.get("asset_url_format"))
    if not _ASSET_NAME_RE.fullmatch(file_name) or "${FILENAME}" not in pattern:
        return None
    return ASSET_ROOT + pattern.replace("${FILENAME}", file_name)


def _release_date(release: Mapping[str, object]) -> str | None:
    stamp = _int(release.get("steam_release_date"))
    if stamp is None or stamp <= 0:
        return None
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")


def parse_item(item: Mapping[str, object]) -> dict[str, object] | None:
    """A `steam_apps` row for a visible game; None for anything else."""
    if _int(item.get("success")) != 1 or item.get("visible") is not True:
        return None
    if _int(item.get("type")) != _GAME_TYPE:
        return None
    app_id = _app_id(item.get("id"))
    title = _text(item.get("name"))
    if app_id is None or not title:
        return None
    basic = _dict(item.get("basic_info"))
    assets = _dict(item.get("assets"))
    summary = _dict(_dict(item.get("reviews")).get("summary_filtered"))
    percent = _int(summary.get("percent_positive"))
    count = _int(summary.get("review_count"))
    rated = percent is not None and 0 <= percent <= 100 and bool(count)
    return {
        "app_id": app_id,
        "title": title,
        "developers": _names(basic.get("developers")),
        "publishers": _names(basic.get("publishers")),
        "released_at": _release_date(_dict(item.get("release"))),
        "cover_url": _asset(assets, "library_capsule"),
        "header_url": _asset(assets, "header"),
        "description": cap_description(_text(basic.get("short_description"))) or None,
        "rating": float(percent) if rated and percent is not None else None,
        "review_count": count if rated else None,
        "tag_ids": _ints(item.get("tagids")),
        "descriptor_ids": _ints(item.get("content_descriptorids")),
        "url": f"https://store.steampowered.com/app/{app_id}/",
    }


def parse_app_list(payload: object) -> tuple[list[int], bool, int]:
    """The app IDs of a GetAppList page, whether more follow, and the last app ID."""
    response = _dict(_dict(payload).get("response"))
    apps = [
        app_id
        for app in _dicts(response.get("apps"))
        if (app_id := _app_id(app.get("appid"))) is not None
    ]
    more = response.get("have_more_results") is True
    last = _int(response.get("last_appid")) or (apps[-1] if apps else 0)
    if more and not apps:
        raise ValueError("Steam app list says more apps follow but sent none")
    return apps, more, last


def parse_tag_list(payload: object) -> dict[str, str]:
    """Steam tag ID -> English name."""
    response = _dict(_dict(payload).get("response"))
    names: dict[str, str] = {}
    for tag in _dicts(response.get("tags")):
        tag_id = _int(tag.get("tagid"))
        name = _text(tag.get("name"))
        if tag_id is not None and tag_id >= 0 and name:
            names[str(tag_id)] = name
    return names


def _unix(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def _column_ids(
    catalog: CatalogStore, sql: str, params: Sequence[object] = ()
) -> set[int]:
    found = cast(list[tuple[object]], catalog.conn.execute(sql, params).fetchall())
    return {app_id for (value,) in found if (app_id := _app_id(value)) is not None}


def _id_list(value: object) -> list[int]:
    return [app_id for item in _ints(value) if (app_id := _app_id(item)) is not None]


class SteamSource:
    name: str = SITE

    def __init__(self, key: str | None = None) -> None:
        # Kept out of repr: the key is a secret.
        self._key: str | None = key

    @override
    def __repr__(self) -> str:
        return f"SteamSource(key={'set' if self._key else 'none'})"

    # --- reading ---

    def _read(
        self, ctx: SourceContext, app_ids: Sequence[int], named: set[int]
    ) -> set[int]:
        """Read one GetItems batch; store the adult and named games; return the IDs read."""
        response = ctx.pacer.request(
            SITE, items_url(app_ids), is_rate_limited=is_refused
        )
        payload = _dict(response.json())
        items = _dict(payload.get("response")).get("store_items")
        if not isinstance(items, list):
            raise ValueError("Steam GetItems answer has no store_items")
        wanted = set(app_ids)
        kept: list[dict[str, object]] = []
        for item in _dicts(cast(object, items)):
            row = parse_item(item)
            if row is None or row["app_id"] not in wanted:
                continue
            app_id = cast(int, row["app_id"])
            descriptors = cast(list[int], row["descriptor_ids"])
            if ADULT_DESCRIPTOR in descriptors or app_id in named:
                kept.append(row)
        ctx.upsert("steam_apps", "app_id", kept)
        return wanted

    def _read_all(
        self, ctx: SourceContext, app_ids: Iterable[int], named: set[int]
    ) -> None:
        queue = list(dict.fromkeys(app_ids))
        while queue:
            batch = first_batch(queue)
            _ = self._read(ctx, batch, named)
            queue = queue[len(batch) :]
            if queue:
                ctx.checkpoint()

    def _app_list(
        self, ctx: SourceContext, *, last_appid: int, since: int | None
    ) -> tuple[list[int], bool, int]:
        assert self._key is not None
        response = ctx.pacer.request(
            SITE,
            app_list_url(self._key, last_appid=last_appid, since=since),
            is_rate_limited=is_refused,
        )
        return parse_app_list(response.json())

    # --- fresh lane ---

    def incremental(self, ctx: SourceContext) -> None:
        """Read newly named apps, then (with a key) the games changed since the last check."""
        named = named_app_ids(ctx.catalog)
        read = set(_id_list(ctx.state.get(SITE, "named_read", [])))
        stored = _column_ids(ctx.catalog, "SELECT app_id FROM steam_apps")
        new = sorted(named - read - stored)
        if new:
            self._read_all(ctx, new, named)
            ctx.state.put(SITE, "named_read", sorted(read | set(new)))
        since = ctx.state.get(SITE, "modified_since")
        if self._key is None or not isinstance(since, int):
            return
        started = ctx.state.get(SITE, "incremental_started_at")
        if not isinstance(started, int):
            started = _unix(ctx.now())
            ctx.state.put(SITE, "incremental_started_at", started)
        cursor = ctx.state.get(SITE, "incremental_last_appid", 0)
        last = cursor if isinstance(cursor, int) else 0
        while True:
            apps, more, last = self._app_list(ctx, last_appid=last, since=since)
            self._read_all(ctx, apps, named)
            if not more:
                break
            # Only advance after every GetItems batch in this page is stored.
            ctx.state.put(SITE, "incremental_last_appid", last)
            ctx.checkpoint()
        # Clear the cursor before advancing the watermark: a crash can replay
        # work, but must never reuse an old cursor with the new watermark.
        ctx.state.put(SITE, "incremental_last_appid", None)
        ctx.state.put(SITE, "incremental_started_at", None)
        ctx.state.put(SITE, "modified_since", started)

    # --- weekly sweep ---

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, SITE, SWEEP_INTERVAL)

    def _tail(self, ctx: SourceContext) -> list[int]:
        """Named and stored apps this sweep has not read yet."""
        started = ctx.state.get(SITE, "sweep_started_at")
        seen: set[int] = set()
        if isinstance(started, str):
            seen = _column_ids(
                ctx.catalog,
                "SELECT app_id FROM steam_apps WHERE last_seen >= ?",
                (started,),
            )
        stored = _column_ids(
            ctx.catalog,
            "SELECT app_id FROM steam_apps WHERE removed_at IS NULL AND origin IS NULL",
        )
        return sorted((named_app_ids(ctx.catalog) | stored) - seen)

    def sweep_step(self, ctx: SourceContext) -> bool:
        queue = _id_list(ctx.state.get(SITE, "sweep_queue", []))
        phase = ctx.state.get(SITE, "sweep_phase")
        if phase not in (_PHASE_LIST, _PHASE_TAIL, _PHASE_DONE):
            phase = _PHASE_LIST if self._key is not None else _PHASE_TAIL
            ctx.state.put(SITE, "sweep_phase", phase)
            if phase == _PHASE_LIST:
                ctx.state.put(SITE, "sweep_modified_since", _unix(ctx.now()))
            # One tag list per sweep, for the tag map's names.
            names = parse_tag_list(
                ctx.pacer.request(
                    SITE, GET_TAG_LIST_URL, is_rate_limited=is_refused
                ).json()
            )
            ctx.state.replace_steam_tag_names(names, ctx.now())
            ctx.checkpoint()
            return False
        if queue:
            batch = first_batch(queue)
            _ = self._read(ctx, batch, named_app_ids(ctx.catalog))
            rest = queue[len(batch) :]
            ctx.state.put(SITE, "sweep_queue", rest or None)
            if rest or phase != _PHASE_DONE:
                ctx.checkpoint()
                return False
            return True
        if phase == _PHASE_LIST:
            cursor = ctx.state.get(SITE, "sweep_last_appid", 0)
            apps, more, last = self._app_list(
                ctx, last_appid=cursor if isinstance(cursor, int) else 0, since=None
            )
            ctx.state.put(SITE, "sweep_queue", apps or None)
            ctx.state.put(SITE, "sweep_last_appid", last)
            if not more:
                ctx.state.put(SITE, "sweep_phase", _PHASE_TAIL)
            ctx.checkpoint()
            return False
        if phase == _PHASE_TAIL:
            tail = self._tail(ctx)
            ctx.state.put(SITE, "sweep_queue", tail or None)
            ctx.state.put(SITE, "sweep_phase", _PHASE_DONE)
            return not tail
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        for key in ("sweep_queue", "sweep_phase", "sweep_last_appid"):
            ctx.state.put(SITE, key, None)
        since = ctx.state.get(SITE, "sweep_modified_since")
        if isinstance(since, int) and ctx.state.get(SITE, "modified_since") is None:
            ctx.state.put(SITE, "modified_since", since)
        ctx.state.put(SITE, "sweep_modified_since", None)
