# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Ryuugames reads: post versions and the post download section (design D6, D9).

Ryuugames is a WordPress site. Versions come from the REST API, up to 100
posts per request, on this module's own throttle (one request at a time, at
least 2 seconds apart). The version rule is the catalog builder's
`clean_title()` (`catalog_server/sources/ryuugames.py`), copied because app
code does not import the builder; `tests/fixtures/ryuugames/title_cases.json`
holds the cases both must pass.

Posts hold no mirror links: each mirror is a button that POSTs to
`/processing/`. wLib sends no POST; a button opens the post page. Only the
RyuuCloud link and any bare link are real URLs.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
from dataclasses import dataclass, field
from html import unescape
from http.client import HTTPResponse
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request

from core.network_policy import open_game_request as urlopen

from core import download_links
from core.app_version import APP_VERSION
from core.messages import msg

API_ROOT = "https://www.ryuugames.com/wp-json/wp/v2"
BATCH_SIZE = 100
PACE_SECONDS = 2.0
TIMEOUT_SECONDS = 20
MAX_ANSWER_BYTES = 8 * 1024 * 1024
UNREACHABLE_MESSAGE = msg("updates.message.ryuugames_could_not_reached")
USER_AGENT = f"wLib/{APP_VERSION} (+https://github.com/kirin-3/wLib)"

# --- Copied from catalog_server/sources/ryuugames.py (keep both the same) ---
_HEADING_RE = re.compile(r"^[A-Z][A-Z ]*$|^LINK[^\S\n]+DOWNLOAD\b", re.M)
_VERSION_RE = re.compile(r"\((V[^)]*)\)", re.I)
_LANG_PREFIX_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")
_TITLE_NOISE_RE = re.compile(
    r"\((?:V[^)]*|RJ\d+|VJ\d+|Official|Chapter[^)]*)\)|\bUncensored\b|\bFree Download\b",
    re.I,
)


def clean_title(raw: str) -> tuple[str, str | None]:
    """Split a post title into (game title, first version)."""
    version_match = _VERSION_RE.search(raw)
    title = _TITLE_NOISE_RE.sub("", _LANG_PREFIX_RE.sub("", raw))
    title = re.sub(r"\s{2,}", " ", title).strip(" -")
    return title or raw.strip(), version_match.group(1) if version_match else None


# --- End of the copied rule ---

_TAG_RE = re.compile(r"<[^>]+>")
_H_TAG_RE = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.I | re.S)
_LINK_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
_HREF_RE = re.compile(r"""\bhref\s*=\s*["']([^"']+)["']""", re.I)
_BUTTON_RE = re.compile(
    r"<button\b[^>]*\bdata-link-key=[\"'][^\"']*[\"'][^>]*>(.*?)</button>", re.I | re.S
)
_SERVER_RE = re.compile(r"""class=["']ryuu-sl-split-title["'][^>]*>([^<]*)<""", re.I)
_PASSWORD_RE = re.compile(
    r"""<code\b[^>]*\bid=["']passwordText-[^"']*["'][^>]*>(.*?)</code>""", re.I | re.S
)
_MASKED_HOSTS = ("ouo.io", "ouo.press")
_CLOUD_HOST = "cloud.ryuugames.com"


class RyuugamesError(Exception):
    """A request failed: timeout, HTTP error, a challenge page or not JSON."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        code: str = "ryuugames_unreachable",
    ) -> None:
        super().__init__(message)
        self.http_status: int | None = http_status
        self.code: str = code


@dataclass(frozen=True)
class PostVersion:
    version: str
    modified: str


@dataclass
class PostVersions:
    """`found` per post ID; `failed` holds the IDs of requests that failed.

    A post in neither is missing from the answer (deleted or private).
    """

    found: dict[str, PostVersion] = field(default_factory=dict)
    failed: set[str] = field(default_factory=set)
    http_status: int | None = None
    error_code: str = ""


@dataclass(frozen=True)
class PostMirror:
    url: str
    host: str
    label: str
    in_app: bool


@dataclass(frozen=True)
class PostDownloads:
    version: str
    mirrors: list[PostMirror]
    password: str


class _Pacer:
    def __init__(self) -> None:
        self.lock: threading.Lock = threading.Lock()
        self.last: float = 0.0


_pacer = _Pacer()


def _get_json(url: str) -> object:
    """One paced GET of a JSON answer. Raises RyuugamesError."""
    from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed

    try:
        assert_network_allowed(site="ryuugames", url=url)
    except NetworkPolicyBlockedError as exc:
        raise RyuugamesError(exc.message, code=exc.code) from exc
    request = Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with _pacer.lock:
        wait = PACE_SECONDS - (time.monotonic() - _pacer.last)
        if wait > 0:
            time.sleep(wait)
        try:
            with cast(
                HTTPResponse, urlopen(request, timeout=TIMEOUT_SECONDS)
            ) as answer:
                kind = str(answer.headers.get("Content-Type") or "").lower()
                body = answer.read(MAX_ANSWER_BYTES + 1)
        except HTTPError as exc:
            exc.close()
            if exc.code == 429:
                code = "rate_limited"
            elif 500 <= exc.code <= 599:
                code = "server_error"
            else:
                code = "ryuugames_unreachable"
            raise RyuugamesError(
                f"HTTP {exc.code}", http_status=exc.code, code=code
            ) from None
        except (URLError, OSError, ssl.SSLError) as exc:
            is_timeout = isinstance(exc, TimeoutError) or (
                isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError)
            )
            raise RyuugamesError(
                msg("common.message.network_error"),
                code="timeout" if is_timeout else "ryuugames_unreachable",
            ) from exc
        finally:
            _pacer.last = time.monotonic()
    if "json" not in kind or len(body) > MAX_ANSWER_BYTES:
        # A challenge page or an error page in place of the API answer.
        raise RyuugamesError(msg("common.message.not_json_answer"))
    try:
        return cast(object, json.loads(body))
    except ValueError:
        raise RyuugamesError(msg("common.message.not_json_answer")) from None


def _rendered(value: object) -> str:
    if isinstance(value, dict):
        return str(cast(dict[str, object], value).get("rendered") or "")
    return ""


def _post_id(value: object) -> str:
    text = str(value or "").strip()
    return text if text.isdigit() else ""


def post_versions(post_ids: list[str]) -> PostVersions:
    """The current version of each post, `BATCH_SIZE` posts per request."""
    ids = list(dict.fromkeys(pid for pid in (_post_id(p) for p in post_ids) if pid))
    result = PostVersions()
    for start in range(0, len(ids), BATCH_SIZE):
        batch = ids[start : start + BATCH_SIZE]
        url = (
            f"{API_ROOT}/posts?include={','.join(batch)}&per_page={BATCH_SIZE}"
            + "&_fields=id,link,title,modified_gmt"
        )
        try:
            answer = _get_json(url)
        except RyuugamesError as exc:
            result.failed.update(batch)
            result.http_status = exc.http_status
            result.error_code = exc.code or "ryuugames_unreachable"
            continue
        if not isinstance(answer, list):
            result.failed.update(batch)
            result.error_code = "ryuugames_unreachable"
            continue
        wanted = set(batch)
        for item in cast(list[object], answer):
            if not isinstance(item, dict):
                continue
            post = cast(dict[str, object], item)
            post_id = _post_id(post.get("id"))
            if post_id not in wanted:
                continue
            _title, version = clean_title(unescape(_rendered(post.get("title"))))
            result.found[post_id] = PostVersion(
                version=version or "", modified=str(post.get("modified_gmt") or "")
            )
    return result


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", html))).strip()


def _download_section(html: str) -> str:
    """The post HTML from the "LINK DOWNLOAD" heading up to the next heading."""
    start: int | None = None
    for match in _H_TAG_RE.finditer(html):
        text = _plain(match.group(1))
        if start is None:
            if re.match(r"^LINK\s+DOWNLOAD\b", text):
                start = match.end()
            continue
        if _HEADING_RE.match(text):
            return html[start : match.start()]
    return html[start:] if start is not None else ""


# Button names Ryuugames uses that the shared host words do not know.
_BUTTON_HOSTS = {"meganz": "mega"}


def _host_of_button(name: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "", name.lower())
    return _BUTTON_HOSTS.get(key) or download_links.host_of_label(name)


def _link_mirror(href: str, text: str) -> PostMirror | None:
    url = unescape(href).strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host_name = (parts.hostname or "").lower().removeprefix("www.")
    if parts.scheme not in ("http", "https") or not host_name:
        return None
    if host_name == _CLOUD_HOST:
        return PostMirror(url, "ryuucloud", "RyuuCloud", False)
    if host_name in _MASKED_HOSTS:
        host = _host_of_button(text)
        return PostMirror(
            url, host or "other", text or msg("downloads.message.mirror"), False
        )
    host = download_links.host_of_domain(host_name)
    label = download_links.HOST_DOMAINS[host][0] if host else (text or host_name)
    return PostMirror(url, host or "other", label, host in download_links.IN_APP_HOSTS)


def read_post_section(html: str, page_url: str) -> tuple[list[PostMirror], str]:
    """Mirrors and archive password of a post body.

    Each mirror button opens `page_url` (the post page); a link keeps its URL.
    """
    section = _download_section(html)
    mirrors: list[PostMirror] = []
    for match in _LINK_RE.finditer(section):
        href = _HREF_RE.search(match.group(1))
        if href is None:
            continue
        mirror = _link_mirror(href.group(1), _plain(match.group(2)))
        if mirror is not None:
            mirrors.append(mirror)
    servers = [_plain(name) for name in cast(list[str], _SERVER_RE.findall(section))]
    groups = re.split(r"""class=["']ryuu-sl-split-title["']""", section)
    for index, group in enumerate(groups):
        server = servers[index - 1] if index > 0 and index - 1 < len(servers) else ""
        for button in _BUTTON_RE.finditer(group):
            name = _plain(button.group(1))
            if not name:
                continue
            label = (
                f"{name} ({server.title()})" if server and len(servers) > 1 else name
            )
            host = _host_of_button(name)
            mirrors.append(PostMirror(page_url, host or "other", label, False))
    code = _PASSWORD_RE.search(html)
    password = _plain(code.group(1)) if code else ""
    if not password:
        lines = [_plain(line) for line in re.split(r"<br\s*/?>|</p>|</div>", html)]
        password = download_links.find_archive_password(
            [line for line in lines if line]
        )
    return mirrors, password


def read_post(post_id: str, page_url: str) -> PostDownloads:
    """The download section of one post. Raises RyuugamesError."""
    clean_id = _post_id(post_id)
    if not clean_id:
        raise RyuugamesError(msg("internal.ryuugames.not_post_id"))
    answer = _get_json(
        f"{API_ROOT}/posts/{clean_id}?_fields=id,title,content,modified_gmt"
    )
    if not isinstance(answer, dict):
        raise RyuugamesError(msg("internal.ryuugames.not_post"))
    post = cast(dict[str, object], answer)
    _title, version = clean_title(unescape(_rendered(post.get("title"))))
    mirrors, password = read_post_section(_rendered(post.get("content")), page_url)
    return PostDownloads(version=version or "", mirrors=mirrors, password=password)
