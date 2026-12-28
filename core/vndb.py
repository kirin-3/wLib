# SPDX-License-Identifier: GPL-3.0-or-later
"""Live VNDB reads during update checks (vndb-steam-providers, design D3).

Asks VNDB's public kana API for the values and the development status of
visual novels, at most 100 IDs per request, on this module's own throttle:
one request at a time, at least 1 second apart, at most 150 requests in any
5 minutes (VNDB allows 200). HTTP 429 stops VNDB reads until the next check.
Values follow the catalog builder's rules (`core/vndb_text.py`), so live and
catalog values look the same. The request carries only VNDB IDs.
"""

from __future__ import annotations

import json
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from http.client import HTTPResponse
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.request import Request

from core.network_policy import open_game_request as urlopen

from core.app_version import APP_VERSION
from core.messages import msg
from core.sources.base import DevStatus, SourceValues, format_rating
from core.vndb_text import clean_vndb_description, vndb_tag_ids

API_URL = "https://api.vndb.org/kana/vn"
BATCH_SIZE = 100
PACE_SECONDS = 1.0
WINDOW_SECONDS = 300.0
WINDOW_REQUESTS = 150
TIMEOUT_SECONDS = 10
MAX_ANSWER_BYTES = 8 * 1024 * 1024
USER_AGENT = f"wLib/{APP_VERSION} (+https://github.com/kirin-3/wLib)"
FIELDS = (
    "id,title,alttitle,developers.name,image.url,description,rating,votecount,"
    + "devstatus,tags.id,tags.rating,tags.spoiler,tags.lie,tags.category"
)
# VNDB `devstatus`: 0 finished, 1 in development, 2 cancelled. VNDB has no
# On Hold.
_DEV_STATUS: dict[int, DevStatus] = {0: "completed", 1: "", 2: "abandoned"}


class VndbError(Exception):
    """A request failed: timeout, network error, HTTP error or not JSON."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        code: str = "vndb_error",
    ) -> None:
        super().__init__(message)
        self.http_status: int | None = http_status
        self.code: str = code


class VndbRateLimited(VndbError):
    """VNDB answered HTTP 429."""

    def __init__(self, message: str = "HTTP 429") -> None:
        super().__init__(message, http_status=429, code="rate_limited")


@dataclass(frozen=True)
class VnRead:
    """What VNDB gave for one visual novel.

    `values` has no tags: they need the installed catalog's VNDB map
    (`tag_ids` are filtered by the catalog's rule). `dev_status` is None
    when VNDB gave no usable status.
    """

    values: SourceValues
    tag_ids: tuple[str, ...]
    dev_status: DevStatus | None


@dataclass
class VnReads:
    """`found` per VN ID; `failed` holds the IDs whose request failed.

    A VN in neither is missing from VNDB's answer (deleted). After a 429,
    `rate_limited` is set and every ID not read yet is in `failed`.
    """

    found: dict[str, VnRead] = field(default_factory=dict)
    failed: set[str] = field(default_factory=set)
    rate_limited: bool = False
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


def _post(query: Mapping[str, object]) -> object:
    """One paced POST to `/vn`. Raises VndbError or VndbRateLimited."""
    from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed

    try:
        assert_network_allowed(site="vndb", url=API_URL)
    except NetworkPolicyBlockedError as exc:
        raise VndbError(exc.message, code=exc.code) from exc
    request = Request(
        API_URL,
        data=json.dumps(query).encode("utf-8"),
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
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
            if exc.code == 429:
                raise VndbRateLimited("HTTP 429") from None
            code = "server_error" if 500 <= exc.code <= 599 else "vndb_error"
            raise VndbError(
                f"HTTP {exc.code}", http_status=exc.code, code=code
            ) from None
        except (URLError, OSError, ssl.SSLError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or (
                isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
            )
            raise VndbError(
                msg("common.message.network_error"),
                code="timeout" if is_timeout else "network_error",
            ) from exc
        finally:
            _throttle.last = time.monotonic()
            _throttle.sent.append(_throttle.last)
    if len(body) > MAX_ANSWER_BYTES:
        raise VndbError(msg("game.message.answer_too_large"))
    try:
        return cast(object, json.loads(body))
    except ValueError:
        raise VndbError(msg("common.message.not_json_answer")) from None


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


def dev_status(value: object) -> DevStatus | None:
    """VNDB's `devstatus` as a wLib status, None when unknown."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return _DEV_STATUS.get(value)


def parse_vn(item: Mapping[str, object]) -> VnRead:
    """The values of one `/vn` result, with the catalog builder's rules."""
    values: dict[str, object] = {}
    if title := _text(item.get("title")):
        values["title"] = title
    if original := _text(item.get("alttitle")):
        values["original_title"] = original
    developers = [
        name
        for dev in _dicts(item.get("developers"))
        if (name := _text(dev.get("name")))
    ]
    if developers:
        values["developer"] = ", ".join(developers)
    image = item.get("image")
    if isinstance(image, dict) and (
        cover := _text(cast(dict[str, object], image).get("url"))
    ):
        values["cover_image_path"] = cover
    rating = item.get("rating")
    if isinstance(rating, int | float) and not isinstance(rating, bool):
        normalized = rating / 20
        if 0 < normalized <= 5:
            votes = item.get("votecount")
            count = (
                votes
                if isinstance(votes, int) and not isinstance(votes, bool) and votes > 0
                else None
            )
            values["rating"] = format_rating(normalized, count)
            values["rating_count"] = count
    if overview := clean_vndb_description(item.get("description")):
        values["overview"] = overview
    return VnRead(
        values=cast(SourceValues, cast(object, values)),
        tag_ids=tuple(vndb_tag_ids(_dicts(item.get("tags")))),
        dev_status=dev_status(item.get("devstatus")),
    )


def _vn_id(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text.startswith("v") and text[1:].isdigit() else ""


def read_vns(
    vn_ids: Sequence[str], *, cancelled: Callable[[], bool] | None = None
) -> VnReads:
    """Read each VN's values and status, `BATCH_SIZE` IDs per request.

    Never raises for a VNDB problem: a failed request puts its IDs in
    `failed`; a 429 also stops the reads (`rate_limited`). A cancel stops
    before the next request.
    """
    ids = list(dict.fromkeys(vid for vid in (_vn_id(v) for v in vn_ids) if vid))
    result = VnReads()
    for start in range(0, len(ids), BATCH_SIZE):
        batch = ids[start : start + BATCH_SIZE]
        if cancelled is not None and cancelled():
            result.cancelled = True
            result.failed.update(ids[start:])
            break
        query = {
            "filters": ["or", *(["id", "=", vid] for vid in batch)]
            if len(batch) > 1
            else ["id", "=", batch[0]],
            "fields": FIELDS,
            "results": BATCH_SIZE,
        }
        try:
            answer = _post(query)
        except VndbRateLimited:
            result.rate_limited = True
            result.http_status = 429
            result.error_code = "rate_limited"
            result.failed.update(ids[start:])
            break
        except VndbError as exc:
            result.failed.update(batch)
            result.http_status = exc.http_status
            result.error_code = exc.code or "vndb_error"
            continue
        items = (
            _dicts(cast(dict[str, object], answer).get("results"))
            if isinstance(answer, dict)
            else None
        )
        if items is None:
            result.failed.update(batch)
            result.error_code = "vndb_error"
            continue
        wanted = set(batch)
        for item in items:
            vid = _vn_id(item.get("id"))
            if vid in wanted:
                result.found[vid] = parse_vn(item)
    return result
