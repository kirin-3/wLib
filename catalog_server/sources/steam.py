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

Richer store facts (typed languages, platforms, screenshots and artwork
roles) are read in a second GetItems pass for the kept apps only
(`EXTRAS_REQUEST`). Asking every listed game for them would double the
transfer of each sweep for apps that are thrown away; kept apps are about 8%
of the games, so the second pass costs one request per 200 kept apps (see
docs/catalog.md, "Steam store facts"). Kept IDs wait in `extras_queue` until
a full batch is ready or the sweep or fresh check ends, and every request
counts against the same Steam budget.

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

from core.catalog_format import (
    GALLERY_ART_ROLES,
    GALLERY_ROLE_SCREENSHOT,
    GALLERY_ROLE_SCREENSHOT_MATURE,
    MAX_GALLERY_IMAGES,
    gallery_url_allowed,
)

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
# A screenshot file as GetItems gives it: `steam/apps/<id>/ss_<hash>.jpg?t=<n>`.
_SCREENSHOT_RE = re.compile(
    r"steam/apps/\d{1,12}/(?:[0-9a-f]{8,64}/)?ss_[0-9a-f]{8,64}(?:\.\d+x\d+)?\.(?:jpg|png|webp)(?:\?t=\d{1,12})?"
)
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
# The second pass, for kept apps only.
EXTRAS_REQUEST: dict[str, object] = {
    "include_assets": True,
    "include_platforms": True,
    "include_supported_languages": True,
    "include_screenshots": True,
}
EXTRAS_QUEUE_KEY = "extras_queue"
# Steam's ELanguage numbers (`supported_languages[].elanguage`), as the store
# pages name them. An unknown number names no language.
ELANGUAGES: dict[int, str] = {
    0: "English",
    1: "German",
    2: "French",
    3: "Italian",
    4: "Korean",
    5: "Spanish - Spain",
    6: "Simplified Chinese",
    7: "Traditional Chinese",
    8: "Russian",
    9: "Thai",
    10: "Japanese",
    11: "Portuguese - Portugal",
    12: "Polish",
    13: "Danish",
    14: "Dutch",
    15: "Finnish",
    16: "Norwegian",
    17: "Swedish",
    18: "Hungarian",
    19: "Czech",
    20: "Romanian",
    21: "Turkish",
    22: "Portuguese - Brazil",
    23: "Bulgarian",
    24: "Greek",
    25: "Arabic",
    26: "Ukrainian",
    27: "Spanish - Latin America",
    28: "Vietnamese",
    29: "Indonesian",
}
# `platforms` flags -> platform names wLib uses elsewhere.
_PLATFORM_FLAGS = (("windows", "windows"), ("mac", "mac"), ("steamos_linux", "linux"))
# `release.coming_soon_display` -> how much of the planned date Steam shows.
_RELEASE_PRECISION = {
    "date_full": "day",
    "date_month": "month",
    "date_quarter": "quarter",
    "date_year": "year",
}
_COMING_SOON_TEXT = {"text_comingsoon": "Coming soon", "text_tba": "To be announced"}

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


def items_url(
    app_ids: Sequence[int], data_request: Mapping[str, object] | None = None
) -> str:
    query = {
        "ids": [{"appid": app_id} for app_id in app_ids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": _DATA_REQUEST if data_request is None else data_request,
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


def first_batch(
    app_ids: Sequence[int], data_request: Mapping[str, object] | None = None
) -> list[int]:
    """The first GetItems batch: `ITEMS_BATCH` apps, fewer when the encoded
    URL (with this data request) would be too long. No ID is skipped."""
    length = len(items_url([], data_request))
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


def _day(stamp: int | None) -> str | None:
    if stamp is None or stamp <= 0:
        return None
    try:
        return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return None


def _release_date(release: Mapping[str, object]) -> str | None:
    """The Steam release day. An upcoming app gives one only when Steam shows
    its full date: otherwise its timestamp is a placeholder (often far in the
    future), and no date is published."""
    if release.get("is_coming_soon") is True:
        if release.get("coming_soon_display") != "date_full":
            return None
    return _day(_int(release.get("steam_release_date")))


def release_facts(release: Mapping[str, object]) -> dict[str, object]:
    """Release precision, the planned period of an upcoming app, its message,
    the original release day and early access, without synthetic dates."""
    coming_soon = release.get("is_coming_soon") is True
    display = _text(release.get("coming_soon_display"))
    stamp = _int(release.get("steam_release_date"))
    precision = _RELEASE_PRECISION.get(display) if coming_soon else None
    if not coming_soon and _day(stamp):
        precision = "day"
    planned: str | None = None
    if coming_soon and precision and stamp and _day(stamp):
        when = datetime.fromtimestamp(stamp, UTC)
        planned = {
            "day": when.strftime("%Y-%m-%d"),
            "month": when.strftime("%Y-%m"),
            "quarter": f"{when.year}-Q{(when.month - 1) // 3 + 1}",
            "year": str(when.year),
        }[precision]
    message = _text(release.get("custom_release_date_message")) or (
        _COMING_SOON_TEXT.get(display) if coming_soon else None
    )
    if coming_soon and not message and not precision:
        message = "Coming soon"
    original = _int(release.get("original_release_date")) or _int(
        release.get("original_steam_release_date")
    )
    return {
        "release_precision": precision,
        "release_planned": planned if precision != "day" else None,
        "coming_soon": 1 if coming_soon else 0,
        "coming_soon_text": message,
        "original_released_at": _day(original),
        "early_access": 1 if release.get("is_early_access") is True else 0,
    }


def parse_languages(value: object) -> list[dict[str, object]]:
    """Typed language support: interface (`supported`), full audio and
    subtitles, each as Steam lists it. A language listed only for subtitles
    is never full audio."""
    found: dict[str, dict[str, object]] = {}
    for entry in _dicts(value):
        number = _int(entry.get("elanguage"))
        name = ELANGUAGES.get(number) if number is not None else None
        if name is None:
            continue
        roles = found.setdefault(
            name,
            {"language": name, "interface": False, "audio": False, "subtitles": False},
        )
        roles["interface"] = roles["interface"] or entry.get("supported") is True
        roles["audio"] = roles["audio"] or entry.get("full_audio") is True
        roles["subtitles"] = roles["subtitles"] or entry.get("subtitles") is True
    return [
        roles
        for roles in found.values()
        if any(roles[key] for key in ("interface", "audio", "subtitles"))
    ]


def parse_platforms(value: object) -> list[str]:
    flags = _dict(value)
    return [name for key, name in _PLATFORM_FLAGS if flags.get(key) is True]


def _asset_url(assets: Mapping[str, object], file_name: str) -> str | None:
    pattern = _text(assets.get("asset_url_format"))
    if not _ASSET_NAME_RE.fullmatch(file_name) or "${FILENAME}" not in pattern:
        return None
    url = ASSET_ROOT + pattern.replace("${FILENAME}", file_name)
    return url if gallery_url_allowed(SITE, url) else None


def _screenshot_url(file_name: str) -> str | None:
    url = ASSET_ROOT + file_name
    return (
        url
        if _SCREENSHOT_RE.fullmatch(file_name) and gallery_url_allowed(SITE, url)
        else None
    )


def gallery_assets(item: Mapping[str, object]) -> list[tuple[str, str]]:
    """Artwork roles, then all-ages and mature screenshots in Steam's order,
    each class under its own role."""
    assets = _dict(item.get("assets"))
    app_id = _app_id(item.get("id"))
    if app_id is None:
        return []
    prefix = f"{ASSET_ROOT}steam/apps/{app_id}/"
    found: list[tuple[str, str]] = []
    for role in GALLERY_ART_ROLES:
        if (url := _asset_url(assets, _text(assets.get(role)))) and url.startswith(
            prefix
        ):
            found.append((role, url))
    shots = _dict(item.get("screenshots"))
    ordered: list[tuple[int, str, str]] = []
    for key, role in (
        ("all_ages_screenshots", GALLERY_ROLE_SCREENSHOT),
        ("mature_content_screenshots", GALLERY_ROLE_SCREENSHOT_MATURE),
    ):
        for shot in _dicts(shots.get(key)):
            url = _screenshot_url(_text(shot.get("filename")))
            if url and url.startswith(prefix):
                ordered.append((_int(shot.get("ordinal")) or 0, role, url))
    ordered.sort(key=lambda entry: entry[0])
    seen = {url for _role, url in found}
    mature = {url for _, role, url in ordered if role == GALLERY_ROLE_SCREENSHOT_MATURE}
    for _ordinal, role, url in ordered:
        if len(found) >= MAX_GALLERY_IMAGES:
            break
        if url in mature:
            role = GALLERY_ROLE_SCREENSHOT_MATURE
        if url not in seen:
            seen.add(url)
            found.append((role, url))
    return found


def asset_revision(item: Mapping[str, object]) -> str | None:
    """Steam's asset change time (`assets.last_modified`), binding staged
    artwork to the core row read at the same revision."""
    stamp = _int(_dict(item.get("assets")).get("last_modified"))
    return str(stamp) if stamp and stamp > 0 else None


def parse_extras(item: Mapping[str, object]) -> dict[str, object] | None:
    """The second-pass values of one kept app; None for an unusable item."""
    if _int(item.get("success")) != 1 or item.get("visible") is not True:
        return None
    app_id = _app_id(item.get("id"))
    if app_id is None:
        return None
    extras: dict[str, object] = {"app_id": app_id}
    if isinstance(item.get("supported_languages"), list):
        extras["languages"] = parse_languages(item.get("supported_languages"))
    if isinstance(item.get("platforms"), dict):
        extras["platforms"] = parse_platforms(item.get("platforms"))
    return extras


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
    score = _int(summary.get("review_score"))
    release = _dict(item.get("release"))
    franchises = _names(basic.get("franchises"))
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
        # Steam's own review scale (1-9) and label beside the percent.
        "review_score": score
        if rated and score is not None and 0 < score < 10
        else None,
        "review_label": (_text(summary.get("review_score_label")) or None)
        if rated
        else None,
        # Steam franchises: a store series, never a user series.
        "franchises": franchises,
        "asset_revision": asset_revision(item),
        **release_facts(release),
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
        """Read one GetItems batch; store the adult and named games, queue
        them for the second pass, and return the IDs read."""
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
                # Missing sections in a partial response are not withdrawals.
                # Explicit release updates still replace the entire date group.
                basic = _dict(item.get("basic_info"))
                for source, column in (
                    ("developers", "developers"),
                    ("publishers", "publishers"),
                    ("franchises", "franchises"),
                    ("short_description", "description"),
                ):
                    if source not in basic:
                        _ = row.pop(column, None)
                if not _dict(item.get("release")):
                    for column in ("released_at", *release_facts({})):
                        _ = row.pop(column, None)
                if not _dict(item.get("assets")):
                    for column in ("cover_url", "header_url", "asset_revision"):
                        _ = row.pop(column, None)
                if not _dict(_dict(item.get("reviews")).get("summary_filtered")):
                    for column in (
                        "rating",
                        "review_count",
                        "review_label",
                        "review_score",
                    ):
                        _ = row.pop(column, None)
                kept.append(row)
        groups: dict[tuple[str, ...], list[dict[str, object]]] = {}
        for row in kept:
            groups.setdefault(tuple(row), []).append(row)
        for group in groups.values():
            ctx.upsert("steam_apps", "app_id", group)
        if kept:
            queued = _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, []))
            ctx.state.put(
                SITE,
                EXTRAS_QUEUE_KEY,
                list(
                    dict.fromkeys(
                        [*queued, *(cast(int, row["app_id"]) for row in kept)]
                    )
                ),
            )
        return wanted

    def _read_extras(self, ctx: SourceContext, app_ids: Sequence[int]) -> None:
        """The second pass for kept apps: typed languages and platforms on
        the row, artwork and screenshots staged for the gallery package. An
        item without a value keeps the stored one."""
        response = ctx.pacer.request(
            SITE, items_url(app_ids, EXTRAS_REQUEST), is_rate_limited=is_refused
        )
        items = _dict(_dict(response.json()).get("response")).get("store_items")
        if not isinstance(items, list):
            raise ValueError("Steam GetItems answer has no store_items")
        wanted = set(app_ids)
        now = ctx.now()
        for item in _dicts(cast(object, items)):
            extras = parse_extras(item)
            if extras is None or extras["app_id"] not in wanted:
                continue
            app_id = cast(int, extras["app_id"])
            ctx.rows += ctx.catalog.set_steam_extras(app_id, extras, now)
            revision = asset_revision(item)
            if revision:
                ctx.state.put_provider_gallery(
                    SITE, str(app_id), revision, gallery_assets(item), now
                )
        queued = _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, []))
        rest = [app_id for app_id in queued if app_id not in wanted]
        ctx.state.put(SITE, EXTRAS_QUEUE_KEY, rest or None)

    def _extras_batch(self, ctx: SourceContext, *, full_only: bool) -> bool:
        """Read one second-pass batch; with `full_only`, only a full one.
        Returns whether a request was made."""
        queued = _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, []))
        if not queued:
            return False
        batch = first_batch(queued, EXTRAS_REQUEST)
        if full_only and len(batch) == len(queued) and len(batch) < ITEMS_BATCH:
            return False
        self._read_extras(ctx, batch)
        return True

    def _flush_extras(self, ctx: SourceContext) -> None:
        while self._extras_batch(ctx, full_only=False):
            if _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, [])):
                ctx.checkpoint()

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
            self._flush_extras(ctx)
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
        self._flush_extras(ctx)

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
        # A full second-pass batch goes first; the rest waits for the end.
        if self._extras_batch(ctx, full_only=True):
            ctx.checkpoint()
            return False
        if queue:
            batch = first_batch(queue)
            _ = self._read(ctx, batch, named_app_ids(ctx.catalog))
            rest = queue[len(batch) :]
            ctx.state.put(SITE, "sweep_queue", rest or None)
            if (
                rest
                or phase != _PHASE_DONE
                or _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, []))
            ):
                ctx.checkpoint()
                return False
            return True
        if phase == _PHASE_DONE and self._extras_batch(ctx, full_only=False):
            more = bool(_id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, [])))
            if more:
                ctx.checkpoint()
            return not more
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
            return not tail and not _id_list(ctx.state.get(SITE, EXTRAS_QUEUE_KEY, []))
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        for key in ("sweep_queue", "sweep_phase", "sweep_last_appid"):
            ctx.state.put(SITE, key, None)
        since = ctx.state.get(SITE, "sweep_modified_since")
        if isinstance(since, int) and ctx.state.get(SITE, "modified_since") is None:
            ctx.state.put(SITE, "modified_since", since)
        ctx.state.put(SITE, "sweep_modified_since", None)
