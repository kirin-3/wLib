# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Steam store reads during update checks (vndb-steam-providers, design D5).

Asks Steam's public store API (`IStoreBrowseService/GetItems`, what Steam's
own store pages call) for the values of store apps, without a key or a
cookie. Up to 200 apps per request (the limit is the URL length, about 8 KB),
on this module's own throttle: one request at a time, at least 1.5 seconds
apart, at most 100 requests in any 5 minutes. HTTP 429 or 403 stops Steam
reads until the next check. The request carries only Steam app IDs.

Steam gives values only: no versions, no downloads, nothing launches through
Steam. Its rating is the percent of positive reviews divided by 20.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPResponse
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request

from core.network_policy import open_game_request as urlopen

from core.app_version import APP_VERSION
from core.messages import msg
from core.sources.base import SourceValues, format_rating

API_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
ASSET_ROOT = "https://shared.fastly.steamstatic.com/store_item_assets/"
BATCH_SIZE = 200
# A longer URL gets HTTP 414 (measured 10 Dec 2026: 7.7 KB answered, 8.5 KB not).
MAX_URL_CHARS = 7500
PACE_SECONDS = 1.5
WINDOW_SECONDS = 300.0
WINDOW_REQUESTS = 100
TIMEOUT_SECONDS = 10
MAX_ANSWER_BYTES = 16 * 1024 * 1024
TAG_COUNT = 20
USER_AGENT = f"wLib/{APP_VERSION} (+https://github.com/kirin-3/wLib)"
# An asset file name: `header.jpg`, or for newer apps a hash folder and the
# name (`fbedd6412dcde3dc204536a601d7145576808888/header.jpg`).
_ASSET_NAME_RE = re.compile(r"(?:[0-9a-f]{8,64}/)?[A-Za-z0-9_-][A-Za-z0-9_.-]*")
# `type` of a store item that is a game (6 is an application, 4 a DLC).
_GAME_TYPE = 0
_DATA_REQUEST: dict[str, object] = {
    "include_basic_info": True,
    "include_assets": True,
    "include_reviews": True,
    "include_tag_count": TAG_COUNT,
    "include_release": True,
}


class SteamError(Exception):
    """A request failed: timeout, network error, HTTP error or not JSON."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        code: str = "steam_error",
    ) -> None:
        super().__init__(message)
        self.http_status: int | None = http_status
        self.code: str = code


class SteamRefused(SteamError):
    """Steam answered HTTP 429 or 403."""

    def __init__(self, message: str, *, http_status: int | None = None) -> None:
        super().__init__(message, http_status=http_status, code="refused")


@dataclass(frozen=True)
class AppRead:
    """What Steam gave for one app. `values` has no tags: they need the
    installed catalog's Steam map."""

    values: SourceValues
    tag_ids: tuple[str, ...]


@dataclass
class AppReads:
    """`found` per app ID; `failed` holds the IDs whose request failed.

    An app in neither gave nothing (unknown, delisted or not a game). After
    a refused request, `refused` is set and every ID not read yet is in
    `failed`.
    """

    found: dict[str, AppRead] = field(default_factory=dict)
    failed: set[str] = field(default_factory=set)
    refused: bool = False
    http_status: int | None = None
    error_code: str = ""
    cancelled: bool = False


class _Throttle:
    def __init__(self) -> None:
        self.lock: threading.Lock = threading.Lock()
        self.last: float = 0.0
        self.sent: deque[float] = deque()


_throttle = _Throttle()


def _wait_turn(now: Callable[[], float] = time.monotonic) -> None:
    """Sleep until a request may go (call with the throttle lock held)."""
    while True:
        current = now()
        while _throttle.sent and current - _throttle.sent[0] >= WINDOW_SECONDS:
            _ = _throttle.sent.popleft()
        wait = PACE_SECONDS - (current - _throttle.last)
        if len(_throttle.sent) >= WINDOW_REQUESTS:
            wait = max(wait, WINDOW_SECONDS - (current - _throttle.sent[0]))
        if wait <= 0:
            return
        time.sleep(wait)


def request_url(app_ids: Sequence[str]) -> str:
    """The `GetItems` URL for these apps (English, US store)."""
    query = {
        "ids": [{"appid": int(app_id)} for app_id in app_ids],
        "context": {"language": "english", "country_code": "US"},
        "data_request": _DATA_REQUEST,
    }
    return f"{API_URL}?input_json={quote(json.dumps(query, separators=(',', ':')))}"


def _get(url: str) -> object:
    """One paced GET. Raises SteamError or SteamRefused."""
    from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed

    try:
        assert_network_allowed(site="steam", url=url)
    except NetworkPolicyBlockedError as exc:
        raise SteamError(exc.message, code=exc.code) from exc
    request = Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with _throttle.lock:
        _wait_turn()
        try:
            with cast(
                HTTPResponse, urlopen(request, timeout=TIMEOUT_SECONDS)
            ) as answer:
                body = answer.read(MAX_ANSWER_BYTES + 1)
        except HTTPError as exc:
            exc.close()
            if exc.code in (403, 429):
                raise SteamRefused(f"HTTP {exc.code}", http_status=exc.code) from None
            code = "server_error" if 500 <= exc.code <= 599 else "steam_error"
            raise SteamError(
                f"HTTP {exc.code}", http_status=exc.code, code=code
            ) from None
        except (URLError, OSError, ssl.SSLError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or (
                isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
            )
            raise SteamError(
                msg("common.message.network_error"),
                code="timeout" if is_timeout else "network_error",
            ) from exc
        finally:
            _throttle.last = time.monotonic()
            _throttle.sent.append(_throttle.last)
    if len(body) > MAX_ANSWER_BYTES:
        raise SteamError(msg("game.message.answer_too_large"))
    try:
        return cast(object, json.loads(body))
    except ValueError:
        raise SteamError(msg("common.message.not_json_answer")) from None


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


def _asset(assets: Mapping[str, object], name: str) -> str:
    file_name = _text(assets.get(name))
    pattern = _text(assets.get("asset_url_format"))
    if not _ASSET_NAME_RE.fullmatch(file_name) or "${FILENAME}" not in pattern:
        return ""
    return ASSET_ROOT + pattern.replace("${FILENAME}", file_name)


def parse_item(item: Mapping[str, object]) -> AppRead | None:
    """The values of one store item; None for an unknown, hidden or non-game item."""
    if _int(item.get("success")) != 1 or item.get("visible") is not True:
        return None
    if _int(item.get("type")) != _GAME_TYPE:
        return None
    values: dict[str, object] = {}
    if title := _text(item.get("name")):
        values["title"] = title
    basic = _dict(item.get("basic_info"))
    developers = [
        name
        for dev in _dicts(basic.get("developers"))
        if (name := _text(dev.get("name")))
    ]
    if developers:
        values["developer"] = ", ".join(dict.fromkeys(developers))
    assets = _dict(item.get("assets"))
    if cover := (_asset(assets, "library_capsule") or _asset(assets, "header")):
        values["cover_image_path"] = cover
    summary = _dict(_dict(item.get("reviews")).get("summary_filtered"))
    percent = _int(summary.get("percent_positive"))
    count = _int(summary.get("review_count"))
    if percent is not None and 0 < percent <= 100 and count:
        # Round half up in tenths: 97 percent is 4.85, shown as 4.9.
        values["rating"] = format_rating((percent + 1) // 2 / 10, count)
        values["rating_count"] = count
    if overview := _text(basic.get("short_description")):
        values["overview"] = overview
    raw_tags = item.get("tagids")
    tag_ids = [
        str(tag_id)
        for raw in (cast(list[object], raw_tags) if isinstance(raw_tags, list) else [])
        if (tag_id := _int(raw)) is not None
    ]
    return AppRead(
        values=cast(SourceValues, cast(object, values)), tag_ids=tuple(tag_ids)
    )


def _app_id(value: object) -> str:
    text = str(value or "").strip()
    return text if text.isdigit() and not text.startswith("0") else ""


def _batches(ids: list[str]) -> list[list[str]]:
    """`BATCH_SIZE` apps per request, fewer when the URL would be too long."""
    base = len(request_url([]))
    batches: list[list[str]] = []
    batch: list[str] = []
    length = base
    for app_id in ids:
        # Each app adds `{"appid":N}` and a comma, URL-quoted.
        cost = len(quote(f'{{"appid":{int(app_id)}}},'))
        if batch and (len(batch) >= BATCH_SIZE or length + cost > MAX_URL_CHARS):
            batches.append(batch)
            batch, length = [], base
        batch.append(app_id)
        length += cost
    if batch:
        batches.append(batch)
    return batches


def read_apps(
    app_ids: Sequence[str], *, cancelled: Callable[[], bool] | None = None
) -> AppReads:
    """Read each app's values, in batches. Never raises for a Steam problem.

    A failed request puts its IDs in `failed`; a refused one (429, 403) also
    stops the reads (`refused`). A cancel stops before the next request.
    Items are matched by their `id`: an unknown app answers `appid` 0.
    """
    ids = list(dict.fromkeys(aid for aid in (_app_id(a) for a in app_ids) if aid))
    result = AppReads()
    batches = _batches(ids)
    for index, batch in enumerate(batches):
        rest = [app_id for later in batches[index:] for app_id in later]
        if cancelled is not None and cancelled():
            result.cancelled = True
            result.failed.update(rest)
            break
        try:
            answer = _get(request_url(batch))
        except SteamRefused as exc:
            result.refused = True
            result.http_status = exc.http_status
            result.error_code = "refused"
            result.failed.update(rest)
            break
        except SteamError as exc:
            result.failed.update(batch)
            result.http_status = exc.http_status
            result.error_code = exc.code or "steam_error"
            continue
        response = _dict(_dict(answer).get("response"))
        items: object = response.get("store_items")
        if not isinstance(items, list):
            result.failed.update(batch)
            result.error_code = "steam_error"
            continue
        wanted = set(batch)
        for item in _dicts(cast(object, items)):
            app_id = _app_id(item.get("id"))
            if app_id in wanted and (read := parse_item(item)) is not None:
                result.found[app_id] = read
    return result
