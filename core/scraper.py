# SPDX-License-Identifier: GPL-3.0-or-later
import json
import logging
import os
import re
import ssl
import threading
import time
from contextlib import contextmanager
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException, HTTPResponse
from typing import Protocol, cast, override
from urllib.error import HTTPError, URLError
from urllib.request import Request

from core.network_policy import open_game_request as urlopen

from core import extension_bridge, lewdcorner
from core.messages import msg
from core.network_policy import NetworkPolicyBlockedError, assert_network_allowed
from core.store_links import StoreLink, parse_store_link
from .f95_rating import attribute as _attribute
from .f95_rating import blocks as _blocks
from .f95_rating import extract_f95_rating
from .f95_rating import text as _text
from .f95zone import (
    NON_ENGINE_PREFIXES,
    bare_title_version,
    extract_thread_id,
    normalize_prefix_label,
    thread_prefix_flags,
)

type ScraperResultValue = bool | float | str | list[str] | list[StoreLink]
type ScraperResult = Mapping[str, ScraperResultValue]
type ScraperResultDict = dict[str, ScraperResultValue]
type ThreadMetadata = dict[str, str | list[str]]


class BatchResultCallback(Protocol):
    def __call__(self, url: str, result: ScraperResult) -> bool: ...


class _F95RequestError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


_BRACKETED_VERSION_RE = re.compile(
    r"^v?(?:er(?:sion)?\.?\s*)?(\d+[\d.]*[a-zA-Z]?(?:\s*(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?)?)$",
    re.I,
)
_CHAPTER_VERSION_RE = re.compile(
    r"^(Ch(?:apter|\.)?\s*\d+(?:\.\d+)?(?:\s*v[\d.]+[a-zA-Z]?)?|Ep(?:isode|\.)?\s*\d+(?:\.\d+)?|S\d+\s*E\d+|Part\s*\d+)",
    re.I,
)

# ponytail: global lock serializes all F95 traffic; use a per-host token bucket
# if we ever add another host. Re-entrant because _fetch_with_fallback holds it
# across the paced request so a queued caller chooses its transport after the
# request in front of it has finished, and _f95_get takes it again from there.
_F95_REQUEST_LOCK = threading.RLock()
_F95_PRIORITY_LOCK = threading.Lock()
_f95_foreground_waiters = 0
_f95_last_request_finished: float | None = None
# Background cover downloads wait one interval after a foreground request, so a
# bulk check or import that sends its next request right away keeps its turn.
_f95_last_foreground_finished: float | None = None
# After F95Zone answers 429, no request is sent until this time.monotonic().
_f95_cooldown_until: float = 0.0
RATE_LIMIT_COOLDOWN_SECONDS = 60.0
# Extension-first window: set only by a plain-HTTP `blocked` result, kept in
# memory only, 15 minutes. While active and an eligible extension is connected,
# F95 requests go straight to the extension without trying plain HTTP first.
_prefer_extension_until: float | None = None
_PREFER_EXTENSION_WINDOW_SECONDS = 15 * 60


def get_request_interval_seconds() -> int:
    try:
        value = int(os.environ.get("WLIB_UPDATE_CHECK_DELAY_SECONDS", "2"))
    except ValueError:
        value = 2
    return max(1, min(value, 30))


# Version token plus an optional space-separated suffix ("1.0 Beta"); attached
# suffixes ("1.0.0-beta", "0.5_public") stay in the token. Mirrored in
# extension/content.js.
_POST_VERSION_RE = re.compile(
    r"\d[^\s,;<]*(?:\s+(?:beta|alpha|final|fix|hotfix)(?:\s*\d+(?:\.\d+)*)?\b)?", re.I
)


def _trim_post_version(token: str) -> str:
    """Drop sentence punctuation after a post version ("1.0." -> "1.0").

    A closing bracket stays when the token opened it ("0.5(fix)"). Mirrored in
    extension/content.js.
    """
    value = token.strip()
    while value and value[-1] in ".:!?)]":
        opener = {")": "(", "]": "["}.get(value[-1])
        if opener and value.count(opener) >= value.count(value[-1]):
            break
        value = value[:-1]
    return value


def _background_may_start() -> bool:
    with _F95_PRIORITY_LOCK:
        if _f95_foreground_waiters:
            return False
    last = _f95_last_foreground_finished
    return last is None or time.monotonic() - last >= get_request_interval_seconds()


@contextmanager
def _f95_request_slot(*, background: bool = False) -> Generator[None]:
    global _f95_foreground_waiters
    if not background:
        with _F95_PRIORITY_LOCK:
            _f95_foreground_waiters += 1
        try:
            _ = _F95_REQUEST_LOCK.acquire()
        finally:
            with _F95_PRIORITY_LOCK:
                _f95_foreground_waiters -= 1
    else:
        while True:
            if _background_may_start() and _F95_REQUEST_LOCK.acquire(blocking=False):
                if _background_may_start():
                    break
                _F95_REQUEST_LOCK.release()
            time.sleep(0.05)
    try:
        yield
    finally:
        _F95_REQUEST_LOCK.release()


def _run_paced_f95_request[T](
    transport: Callable[[], T],
    *,
    background: bool = False,
) -> T:
    """Run one F95 transport inside the global lock and minimum interval.

    Both plain HTTP and extension fetches go through here, so a urllib
    request followed by an extension request never overlap and stay spaced.
    """
    global _f95_last_request_finished, _f95_last_foreground_finished
    global _f95_cooldown_until
    with _f95_request_slot(background=background):
        wait = _f95_cooldown_until - time.monotonic()
        if wait > 0:
            # Every further request would be refused too and extends the ban.
            raise _F95RequestError(
                "rate_limited",
                msg(
                    "updates.message.rate_limited_by_f95zone_seconds",
                    seconds=int(wait) + 1,
                ),
            )
        if _f95_last_request_finished is not None:
            remaining = get_request_interval_seconds() - (
                time.monotonic() - _f95_last_request_finished
            )
            if remaining > 0:
                time.sleep(remaining)
        try:
            return transport()
        except HTTPError as exc:
            if exc.code == 429:
                _f95_cooldown_until = time.monotonic() + RATE_LIMIT_COOLDOWN_SECONDS
            raise
        finally:
            _f95_last_request_finished = time.monotonic()
            if not background:
                _f95_last_foreground_finished = _f95_last_request_finished


# Public names for F95 readers outside this module (the account list reader).
F95RequestError = _F95RequestError


def run_paced_f95_request[T](transport: Callable[[], T]) -> T:
    """Run one F95 request in the shared F95 slot, cooldown and pacing.

    Raises ``F95RequestError("rate_limited", ...)`` during a 429 cooldown."""
    return _run_paced_f95_request(transport)


def note_f95_status(status: int) -> None:
    """Start the shared 429 cooldown when a response says so."""
    _note_rate_limit(status)


def classify_f95_page_issue(status: int, html: str) -> dict[str, str] | None:
    """The scraper's page issue check (``blocked``, ``login_required``, ...)."""
    scraper = Scraper()
    return scraper._classify_page_issue(status, scraper._page_title(html), html)  # pyright: ignore[reportPrivateUsage]


def xenforo_signed_in(html: str) -> bool | None:
    """XenForo's ``data-logged-in`` flag; ``None`` for non-page bodies."""
    return _xenforo_signed_in(html)


def _decode_body(body: bytes, charset: str | None) -> str:
    """Decode a response, falling back to UTF-8 for an unknown charset."""
    try:
        return body.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def _urllib_f95_get(url: str) -> tuple[int, str]:
    try:
        assert_network_allowed(site="f95", url=url)
    except NetworkPolicyBlockedError as exc:
        raise _F95RequestError(exc.code, exc.message) from exc
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with cast(
            HTTPResponse,
            urlopen(request, timeout=30, context=ssl.create_default_context()),
        ) as response:
            return response.status, _decode_body(
                response.read(), response.headers.get_content_charset()
            )
    except HTTPError as exc:
        with exc:
            try:
                body = exc.read()
            except (HTTPException, OSError):
                # A cut-off error page still carries its status; one bad
                # response must not abort the whole update check.
                body = b""
            return exc.code, _decode_body(body, exc.headers.get_content_charset())
    except TimeoutError as exc:
        raise _F95RequestError(
            "navigation_timeout", msg("updates.message.f95zone_request_timed_out")
        ) from exc
    except URLError as exc:
        code = (
            "navigation_timeout"
            if isinstance(exc.reason, TimeoutError)
            else "scraper_error"
        )
        raise _F95RequestError(code, str(exc.reason)) from exc
    except (HTTPException, OSError, ValueError) as exc:
        raise _F95RequestError("scraper_error", str(exc)) from exc


def _note_rate_limit(status: int) -> None:
    global _f95_cooldown_until
    if status == 429:
        _f95_cooldown_until = time.monotonic() + RATE_LIMIT_COOLDOWN_SECONDS


def f95_cooldown_remaining() -> float:
    """Seconds left in the shared F95 429 cooldown, or 0.0 when inactive."""
    remaining = _f95_cooldown_until - time.monotonic()
    return remaining if remaining > 0 else 0.0


def _f95_get(url: str) -> tuple[int, str]:
    def _transport() -> tuple[int, str]:
        status, body = _urllib_f95_get(url)
        # Inside the slot, so the next queued request sees the cooldown.
        _note_rate_limit(status)
        return status, body

    return _run_paced_f95_request(_transport)


def _f95_get_via_extension(url: str) -> tuple[int, str]:
    """Fetch one F95 URL through the connected extension, paced like HTTP."""

    def _transport() -> tuple[int, str]:
        try:
            assert_network_allowed(site="f95", url=url)
        except NetworkPolicyBlockedError as exc:
            raise _F95RequestError(exc.code, exc.message) from exc
        try:
            response = extension_bridge.fetch(url, timeout=30)
        except extension_bridge.BridgeFailed as exc:
            extension_bridge.record_fetch_outcome(None, None, str(exc))
            raise
        signed_in = _xenforo_signed_in(response.body)
        extension_bridge.record_fetch_outcome(
            response.status,
            signed_in,
            "Cloudflare challenge"  # i18n-ignore: for the log
            if signed_in is None
            and _CLOUDFLARE_CHALLENGE_RE.search(response.body[:65536])
            else "",
            via=response.via,
            tab_retry=response.tab_retry,
        )
        # Inside the slot, so the next queued request sees the cooldown.
        _note_rate_limit(response.status)
        return response.status, response.body

    return _run_paced_f95_request(_transport)


# A managed challenge loads /h/ scripts; rendered pages only carry the passive
# /scripts/jsd/ probe.
_CLOUDFLARE_CHALLENGE_RE = re.compile(
    r"<title>\s*Just a moment|/cdn-cgi/challenge-platform/h/", re.I
)


def _xenforo_signed_in(html: str) -> bool | None:
    """Read XenForo's ``data-logged-in`` flag; ``None`` for non-page bodies."""
    match = re.search(r"\bdata-logged-in=[\"'](true|false)[\"']", html[:4096])
    return match.group(1) == "true" if match else None


class _StoreHeaderParser(HTMLParser):
    """Read bold labelled header lines while skipping entire spoiler trees."""

    _VOID: frozenset[str] = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: dict[tuple[str, str], StoreLink] = {}
        # Spoilers are skipped by counting only their own tag, so an unclosed
        # inline tag inside one cannot hide the rest of the post.
        self._hidden_depth: int = 0
        self._hidden_tag: str = ""
        self._text: str = ""
        self._bold_depth: int = 0
        self._bold_text: str = ""
        self._labels: list[str] = []
        self._urls: list[str] = []

    def _finish_line(self) -> None:
        match = re.match(r"\s*(Developer|Publisher|Stores?)\s*:", self._text, re.I)
        if match and match[1].lower() in self._labels:
            for url in self._urls:
                link = parse_store_link(url)
                if link:
                    _ = self.links.setdefault((link["source"], link["id"]), link)
        self._text = ""
        self._labels = []
        self._urls = []

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if self._hidden_depth:
            if tag == self._hidden_tag:
                self._hidden_depth += 1
            return
        classes = (attributes.get("class") or "").split()
        if any(
            name.startswith("bbCodeSpoiler") or name == "bbCodeBlock--spoiler"
            for name in classes
        ):
            self._finish_line()
            if tag not in self._VOID:
                self._hidden_depth = 1
                self._hidden_tag = tag
            return
        if tag in {"br", "div", "p", "hr"}:
            self._finish_line()
        if tag in {"b", "strong"}:
            if not self._bold_depth:
                self._bold_text = ""
            self._bold_depth += 1
        if tag == "a" and (url := attributes.get("href")):
            self._urls.append(url)

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID:
            self.handle_endtag(tag)

    @override
    def handle_endtag(self, tag: str) -> None:
        if self._hidden_depth:
            if tag == self._hidden_tag:
                self._hidden_depth -= 1
            return
        if tag in {"b", "strong"} and self._bold_depth:
            self._bold_depth -= 1
            if not self._bold_depth:
                label = self._bold_text.strip().rstrip(":").strip().lower()
                self._labels.append(label)
        if tag in {"div", "p"}:
            self._finish_line()

    @override
    def handle_data(self, data: str) -> None:
        if not self._hidden_depth:
            self._text += data
            if self._bold_depth:
                self._bold_text += data

    def collect(self, html: str) -> list[StoreLink]:
        self.feed(html)
        self._finish_line()
        return list(self.links.values())


class Scraper:
    def _extract_version_from_title(self, title: object) -> str:
        # Keep these rules aligned with extractGameInfo() in extension/content.js.
        if not isinstance(title, str):
            return "Unknown"  # i18n-ignore: no version
        stripped = title.strip()
        while True:
            leading = re.match(r"^\[([^\]]+)\]\s*", stripped)
            if not leading:
                break
            inner = leading.group(1).strip()
            if _BRACKETED_VERSION_RE.match(inner) or _CHAPTER_VERSION_RE.match(inner):
                break
            stripped = stripped[leading.end() :]
        title = stripped
        brackets = cast(list[str], re.findall(r"\[([^\]]*)\]", title))
        for bracket in brackets:
            inner = bracket.strip()
            match = _BRACKETED_VERSION_RE.match(inner)
            if match:
                return match.group(1).strip()
            if _CHAPTER_VERSION_RE.match(inner):
                return inner
        if bare := bare_title_version(title):
            return bare[0]
        if len(brackets) >= 2:
            return brackets[0].strip() or "Unknown"  # i18n-ignore: no version
        return "Unknown"  # i18n-ignore: no version

    def _normalize_checker_version(self, raw: object) -> str:
        if not isinstance(raw, str):
            return "Unknown"  # i18n-ignore: no version
        return self._extract_version_from_title(f"_ [{raw.strip()}] [_]")

    def _extract_version_from_post(self, html: str) -> str:
        html_patterns = [
            r"<b>\s*(?:Current\s+)?Version\s*</b>\s*:?\s*v?([^<\n]+)",
            r"<b>\s*Ver(?:\.|sion)?\s*</b>\s*:?\s*v?([^<\n]+)",
        ]
        for pattern in html_patterns:
            match = re.search(pattern, html, re.I)
            if match:
                version = _POST_VERSION_RE.match(unescape(match.group(1)).strip())
                if version:
                    return _trim_post_version(version.group())
        version_re = _POST_VERSION_RE.pattern
        text_patterns = [
            # Word-bounded: "Over 18" or "Conversion 2" is not a version.
            rf"\b(?:Current\s+)?Version(?![a-z])\s*:?\s*v?({version_re})",
            rf"\bVer(?:sion)?(?![a-z])\.?\s*:?\s*v?({version_re})",
            # A bare year ("Release 2024", "Release: 2024.") is a date, not a version.
            r"\bRelease(?![a-z])\s*:?\s*v?(?!(?:19|20)\d\d(?!\d|\.\d))(\d[\d.]*[a-zA-Z]?)",
        ]
        for pattern in text_patterns:
            match = re.search(pattern, _text(html), re.I)
            if match:
                return _trim_post_version(match.group(1))
        return "Unknown"  # i18n-ignore: no version

    def _normalize_cover_image_url(self, url: object) -> str:
        if not isinstance(url, str):
            return ""
        normalized = url.strip()
        if "attachments.f95zone.to/" in normalized:
            while "/thumb/" in normalized:
                normalized = normalized.replace("/thumb/", "/", 1)
        return normalized

    def _collect_screenshots(self, wrapper: str, normalized_cover: str) -> list[str]:
        """Collect starter-post screenshot URLs in post order.

        Scans the starter ``bbWrapper`` for lbContainer-zoomer data-src values,
        bbImage data-src/src values, and hrefs of anchors wrapping a bbImage
        that point at attachments.f95zone.to. Each value is normalized like the
        cover, the cover is dropped, duplicates collapse keeping first-seen
        order, and at most 20 URLs are kept.
        """
        if not wrapper:
            return []
        candidates: list[tuple[int, str]] = []
        for match in re.finditer(r"<[^/!][^>]*>", wrapper):
            opening = match.group()
            classes = _attribute(opening, "class").split()
            if "lbContainer-zoomer" in classes:
                value = _attribute(opening, "data-src")
                if value:
                    candidates.append((match.start(), value))
            tag_name = re.match(r"<\s*([a-zA-Z0-9]+)", opening)
            if tag_name and tag_name.group(1).lower() == "img" and "bbImage" in classes:
                value = _attribute(opening, "data-src") or _attribute(opening, "src")
                if value:
                    candidates.append((match.start(), value))
        for match in re.finditer(r"<a\b[^>]*>.*?</a>", wrapper, re.I | re.S):
            opening_end = match.group().find(">")
            opening = match.group()[: opening_end + 1] if opening_end != -1 else ""
            href = _attribute(opening, "href")
            if not href or "attachments.f95zone.to" not in href:
                continue
            inner = match.group()[opening_end + 1 :] if opening_end != -1 else ""
            has_bb_image = False
            for img_match in re.finditer(r"<img\b[^>]*>", inner, re.I):
                if "bbImage" in _attribute(img_match.group(), "class").split():
                    has_bb_image = True
                    break
            if has_bb_image:
                candidates.append((match.start(), href))
        candidates.sort(key=lambda item: item[0])
        seen: set[str] = set()
        screenshots: list[str] = []
        if normalized_cover:
            seen.add(normalized_cover)
        for _, raw in candidates:
            normalized = self._normalize_cover_image_url(raw)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            screenshots.append(normalized)
            if len(screenshots) >= 20:
                break
        return screenshots

    def _error(
        self,
        code: str,
        message: str,
        browser_fallback: str | None = None,
        *,
        http_status: int | None = None,
    ) -> ScraperResult:
        result: ScraperResultDict = {
            "success": False,
            "code": code,
            "error": message,
        }
        if browser_fallback in ("unavailable", "failed", "logged_out"):
            result["browser_fallback"] = browser_fallback
        if http_status is not None:
            result["http_status"] = http_status
        return result

    def _fetch_with_fallback(self, url: str) -> tuple[int, str, str | None]:
        """Fetch one F95 URL with a single extension retry.

        Holds the shared F95 lock across the transport choice and the request,
        so a caller that waited for its turn sees a challenge that another
        caller hit and goes straight to the extension instead of trying plain
        HTTP once more.

        Returns ``(status, body, browser_fallback)`` where the flag is
        ``None`` on success or when no fallback applied, ``"unavailable"``
        when a blocked/login page had no eligible extension, ``"logged_out"``
        when the extension returned F95's login page, and ``"failed"`` when
        the extension was tried but did not recover the page otherwise. Only
        plain-HTTP ``blocked`` opens the 15-minute extension-first window.
        Timeouts and network errors propagate without fallback.
        """
        with _f95_request_slot():
            return self._fetch_with_fallback_locked(url)

    def _fetch_with_fallback_locked(self, url: str) -> tuple[int, str, str | None]:
        global _prefer_extension_until
        now = time.monotonic()
        prefer_until = _prefer_extension_until
        if prefer_until is not None and now < prefer_until:
            try:
                window_available = extension_bridge.is_available()
            except Exception:
                window_available = False
            if window_available:
                try:
                    ext_status, ext_body = _f95_get_via_extension(url)
                except (
                    extension_bridge.BridgeUnavailable,
                    extension_bridge.BridgeFailed,
                ):
                    pass
                else:
                    ext_issue = self._classify_page_issue(
                        ext_status, self._page_title(ext_body), ext_body
                    )
                    return (
                        ext_status,
                        ext_body,
                        self._extension_fallback_flag(ext_issue),
                    )
                # Extension failed inside the window: use plain HTTP once,
                # without a second fallback attempt.
                try:
                    status, body = _f95_get(url)
                except _F95RequestError:
                    raise
                issue = self._classify_page_issue(status, self._page_title(body), body)
                if issue and issue["code"] == "blocked":
                    _prefer_extension_until = (
                        time.monotonic() + _PREFER_EXTENSION_WINDOW_SECONDS
                    )
                    return (status, body, "failed")
                if issue and issue["code"] == "login_required":
                    return (status, body, "failed")
                return (status, body, None)
            # No eligible extension: fall through to the normal path.

        try:
            status, body = _f95_get(url)
        except _F95RequestError:
            raise
        issue = self._classify_page_issue(status, self._page_title(body), body)
        if issue and issue["code"] == "blocked":
            _prefer_extension_until = (
                time.monotonic() + _PREFER_EXTENSION_WINDOW_SECONDS
            )
        if not issue or issue["code"] not in ("blocked", "login_required"):
            return (status, body, None)
        try:
            window_available = extension_bridge.is_available()
        except Exception:
            window_available = False
        if not window_available:
            return (status, body, "unavailable")
        try:
            ext_status, ext_body = _f95_get_via_extension(url)
        except extension_bridge.BridgeUnavailable:
            return (status, body, "unavailable")
        except extension_bridge.BridgeFailed:
            return (status, body, "failed")
        ext_issue = self._classify_page_issue(
            ext_status, self._page_title(ext_body), ext_body
        )
        return (ext_status, ext_body, self._extension_fallback_flag(ext_issue))

    def _extension_fallback_flag(self, ext_issue: dict[str, str] | None) -> str | None:
        """Fallback flag for a page the extension did return."""
        if not ext_issue:
            return None
        if ext_issue["code"] == "login_required":
            # The browser answered, but F95 saw no login on its request.
            return "logged_out"
        if ext_issue["code"] == "blocked":
            return "failed"
        return None

    def _is_non_actionable_version(self, version: object) -> bool:
        return str(version or "").strip().lower() in (
            "",
            "unknown",
            "n/a",
            "na",
            "none",
            "null",
        )

    def _classify_page_issue(
        self, status: int, title: str, html: str
    ) -> dict[str, str] | None:
        page_title = title.lower()
        # Guest threads include Cloudflare's passive JS detection script even
        # after the server has delivered the complete page.
        page_html = re.sub(
            r"/cdn-cgi/challenge-platform/scripts/jsd/[^\s\"'<>]+",
            "",
            html.lower(),
        )
        # A real thread page always has its title heading. Words such as
        # "login" or "just a moment" in a game title must not classify it.
        has_thread_heading = bool(
            _text(next(_blocks(html, "h1", "p-title-value"), ("", ""))[1])
        )
        # Check body markers separately from the thread title and heading.
        page_html = re.sub(r"<title\b[^>]*>.*?</title>", "", page_html, flags=re.S)
        page_html = re.sub(
            r"<h1\b[^>]*\bp-title-value\b[^>]*>.*?</h1>",
            "",
            page_html,
            flags=re.S,
        )
        combined = f"{page_title}\n{page_html}"
        if status == 429:
            return {
                "code": "rate_limited",
                "error": msg("updates.message.rate_limited_by_f95zone"),
            }
        # A reply can quote XenForo's "not found" text; only a page without
        # the thread heading is the error page itself.
        if (
            status == 404
            or (
                not has_thread_heading
                and any(
                    marker in combined
                    for marker in (
                        "requested thread could not be found",  # i18n-ignore: words of the pages
                        "requested page could not be found",  # i18n-ignore: words of the pages
                    )
                )
            )
        ):
            return {
                "code": "not_found",
                "error": "Thread not found; it may have been deleted or moved",  # i18n-ignore: words of the pages
            }
        challenge_markers = (
            "just a moment",  # i18n-ignore: words of the pages
            "checking your browser",  # i18n-ignore: words of the pages
            "verify you are human",  # i18n-ignore: words of the pages
            "attention required",  # i18n-ignore: words of the pages
            "cf-challenge",
            "challenge-platform",
        )
        # Challenge pages replace the whole forum page. Once XenForo rendered
        # the thread heading, the game title also repeats in og:title and
        # JSON-LD, and post text may use the same phrases.
        if not has_thread_heading and any(
            marker in combined for marker in challenge_markers
        ):
            return {
                "code": "blocked",
                "error": "Blocked by anti-bot challenge while loading thread",  # i18n-ignore: words of the pages
            }
        login_title_markers = (
            "log in",
            "login",
            "sign in",
        )  # i18n-ignore: words of the pages
        login_body_markers = (
            "you must be logged-in",  # i18n-ignore: words of the pages
            "you must be logged in",  # i18n-ignore: words of the pages
            'action="/login/login"',
        )
        # Login walls render outside the posts, and their page shell can carry
        # an h1.p-title-value. Rendered posts, though, may mention a login
        # requirement (download notes, or a reply asking about dead links)
        # without gating the page; ignore phrases that only occur in the head
        # or inside the starter post and replies.
        login_scope = re.sub(r"<head\b[^>]*>.*?</head>", "", page_html, flags=re.S)
        for post_class in ("message", "message-threadStarterPost"):
            post_bodies = [
                body for _, body in _blocks(login_scope, "article", post_class)
            ]
            for body in post_bodies:
                if body:
                    login_scope = login_scope.replace(body, "", 1)
        if any(marker in login_scope for marker in login_body_markers) or (
            not has_thread_heading
            and any(
                marker in page_title
                for marker in (*login_title_markers, *login_body_markers)
            )
        ):
            return {
                "code": "login_required",
                "error": msg("updates.message.login_required_to_access_thread"),
            }
        return None

    def _page_title(self, html: str) -> str:
        return _text(next(_blocks(html, "title"), ("", ""))[1])

    def _extract_page(self, html: str) -> ScraperResult:
        h1 = next(_blocks(html, "h1", "p-title-value"), ("", ""))[1]
        labels = [_text(content) for _, content in _blocks(h1, "a", "labelLink")]
        appended_labels = [
            _text(content) for _, content in _blocks(h1, "span", "label-append")
        ]
        engine = next(
            (
                label
                for label in labels
                if normalize_prefix_label(label) not in NON_ENGINE_PREFIXES
            ),
            "",
        )
        flags = thread_prefix_flags((*labels, *appended_labels))
        thread_completed = flags.completed
        title = self._thread_title(h1, html)
        if not title:
            return self._error(
                "title_not_found", msg("updates.message.could_not_find_thread_title")
            )
        starter, wrapper = self._starter_post(html)
        version = self._extract_version_from_title(title)
        if self._is_non_actionable_version(version):
            version = self._extract_version_from_post(wrapper)
        tags: list[str] = []
        for tag in ("a", "span"):
            for _, content in _blocks(html, tag, "tagItem"):
                value = _text(content)
                if value and value not in tags:
                    tags.append(value)
        cover = ""
        for match in re.finditer(r"<[^/!][^>]*>", wrapper):
            opening = match.group()
            if "lbContainer-zoomer" in _attribute(opening, "class").split():
                cover = _attribute(opening, "data-src")
                if cover:
                    break
        if not cover:
            for match in re.finditer(r"<img\b[^>]*>", wrapper, re.I):
                opening = match.group()
                if "bbImage" in _attribute(opening, "class").split():
                    cover = _attribute(opening, "data-src") or _attribute(
                        opening, "src"
                    )
                    if cover:
                        break
        normalized_cover = self._normalize_cover_image_url(cover)
        screenshots = self._collect_screenshots(wrapper, normalized_cover)
        last_edit = ""
        for tag in ("div", "span"):
            edit = next(_blocks(starter, tag, "message-lastEdit"), ("", ""))[1]
            edit_time = re.search(r"<time\b[^>]*>", edit, re.I)
            if edit_time:
                last_edit = _attribute(edit_time.group(), "datetime")
                break
        result: ScraperResultDict = {
            "success": True,
            "title": title,
            "version": version,
            "engine": engine,
            "thread_completed": thread_completed,
            "thread_onhold": flags.onhold,
            "thread_abandoned": flags.abandoned,
            "tags": tags,
            "cover_image": normalized_cover,
            "screenshots": screenshots,
            "store_links": _StoreHeaderParser().collect(wrapper),
            "thread_main_post_last_edit_at": last_edit,
            "thread_main_post_checked_at": datetime.now().astimezone().isoformat(),
        }
        rating, rating_count = extract_f95_rating(html)
        if rating > 0:
            result["rating"] = rating
            result["rating_count"] = rating_count
        return result

    def _starter_post(self, html: str) -> tuple[str, str]:
        """The starter post and its body (bbWrapper)."""
        starter = next(_blocks(html, "article", "message-threadStarterPost"), ("", ""))[
            1
        ]
        if not starter:
            starter = next(_blocks(html, "article", "message--post"), ("", ""))[1]
        return starter, next(_blocks(starter, "div", "bbWrapper"), ("", ""))[1]

    def _thread_title(self, h1: str, html: str) -> str:
        """The thread title without its prefix labels (the page title as a fallback)."""
        clean_h1 = re.sub(
            r'<a\b[^>]*class=["\'][^"\']*\blabelLink\b[^"\']*["\'][^>]*>.*?</a>',
            "",
            h1,
            flags=re.I | re.S,
        )
        clean_h1 = re.sub(
            r'<span\b[^>]*class=["\'][^"\']*\blabel-append\b[^"\']*["\'][^>]*>.*?</span>',
            "",
            clean_h1,
            flags=re.I | re.S,
        )
        return re.sub(r"\s+", " ", _text(clean_h1)) or self._page_title(html)

    def _thread_version(self, html: str) -> str:
        """The version a thread read stores: the title's, else the starter post's."""
        h1 = next(_blocks(html, "h1", "p-title-value"), ("", ""))[1]
        version = self._extract_version_from_title(self._thread_title(h1, html))
        if self._is_non_actionable_version(version):
            version = self._extract_version_from_post(self._starter_post(html)[1])
        return version

    def _starter_hides_attachments(self, html: str) -> bool:
        """True when the starter post hides attachments from guests."""
        starter = next(_blocks(html, "article", "message-threadStarterPost"), ("", ""))[
            1
        ]
        return "messageHide--attach" in starter

    def _starter_hides_links(self, html: str) -> bool:
        starter = next(_blocks(html, "article", "message-threadStarterPost"), ("", ""))[
            1
        ]
        return "messageHide--link" in starter

    def _reload_signed_in(self, url: str, guest_html: str) -> str:
        """Re-fetch a guest page through the extension to reveal links and attachments.

        Plain HTTP is always a guest session, so screenshots posted as
        attachments are replaced by a login prompt. The extension runs with
        the browser's F95 login. Any failure keeps the guest page.
        """
        try:
            assert_network_allowed(site="f95", url=url)
            if not extension_bridge.is_available():
                return guest_html
            ext_status, ext_body = _f95_get_via_extension(url)
        except Exception:
            return guest_html
        if ext_status != 200 or self._classify_page_issue(
            ext_status, self._page_title(ext_body), ext_body
        ):
            return guest_html
        return ext_body

    def _get_page(self, thread_id: str) -> ScraperResult:
        try:
            status, html, fallback = self._fetch_with_fallback(
                f"https://f95zone.to/threads/{thread_id}/"
            )
            issue = self._classify_page_issue(status, self._page_title(html), html)
            if issue:
                return self._error(
                    issue["code"],
                    issue["error"],
                    browser_fallback=fallback,
                    http_status=status if status >= 400 else None,
                )
            if status != 200:
                return self._error(
                    "scraper_error",
                    msg("updates.message.f95zone_returned_http", status=status),
                    http_status=status,
                )
            from core.game_lookup import f95_thread_cover

            catalog_cover: str | None = None
            if fallback is None and (
                self._starter_hides_links(html)
                or (
                    self._starter_hides_attachments(html)
                    and not (catalog_cover := f95_thread_cover(thread_id))
                )
            ):
                html = self._reload_signed_in(
                    f"https://f95zone.to/threads/{thread_id}/", html
                )
            result = self._extract_page(html)
            if result.get("success") and not result.get("cover_image"):
                return {
                    **result,
                    "cover_image": catalog_cover
                    if catalog_cover is not None
                    else f95_thread_cover(thread_id),
                }
            return result
        except _F95RequestError as exc:
            return self._error(exc.code, str(exc))
        except Exception as exc:
            return self._error("scraper_error", str(exc))

    def _check_chunk(self, ids: list[str]) -> dict[str, ScraperResult | None]:
        versions: dict[str, object] = {}
        # Whether the checker gave a usable answer; a login page is handled
        # above it, because thread pages can still be readable signed out.
        answered = False
        login_page = False
        try:
            status, text, fallback = self._fetch_with_fallback(
                f"https://f95zone.to/sam/checker.php?threads={','.join(ids)}"
            )
            issue = self._classify_page_issue(status, self._page_title(text), text)
            # Falling back to 100 page requests would only hammer F95 harder.
            if issue and issue["code"] == "blocked":
                return {
                    thread_id: self._error(
                        issue["code"], issue["error"], browser_fallback=fallback
                    )
                    for thread_id in ids
                }
            if issue and issue["code"] == "rate_limited":
                return {
                    thread_id: self._error(
                        issue["code"], issue["error"], http_status=429
                    )
                    for thread_id in ids
                }
            if issue and issue["code"] == "login_required" and fallback is not None:
                # Extension was tried for the batch and still shows login:
                # fail directly instead of fanning out to 100 page requests.
                return {
                    thread_id: self._error(
                        issue["code"], issue["error"], browser_fallback=fallback
                    )
                    for thread_id in ids
                }
            if status >= 500 and len(ids) > 1:
                # A struggling server would only get slower under a fan-out
                # of page requests; report the batch and let the user retry.
                # A single check still tries its one page.
                return {
                    thread_id: self._error(
                        "server_error",
                        msg(
                            "updates.message.f95zones_version_checker_returned_http",
                            status=status,
                        ),
                        http_status=status,
                    )
                    for thread_id in ids
                }
            login_page = bool(issue and issue["code"] == "login_required")
            if status == 200:
                payload = cast(object, json.loads(text))
                if isinstance(payload, dict):
                    data = cast(dict[str, object], payload)
                    if data.get("status") == "ok" and isinstance(data.get("msg"), dict):
                        versions = cast(dict[str, object], data["msg"])
                        answered = True
        except _F95RequestError as exc:
            # Timeouts and network failures hit every page request the same
            # way; only a single check is worth its one page request.
            if len(ids) > 1:
                return {thread_id: self._error(exc.code, str(exc)) for thread_id in ids}
        except ValueError:
            pass
        if not answered and not login_page and len(ids) > 1:
            # An unexpected reply (bad JSON, an error status, a 4xx) would
            # otherwise fan out to one page request per thread.
            return {
                thread_id: self._error(
                    "scraper_error",
                    msg(
                        "updates.message.f95zones_version_checker_gave_unexpected_reply"
                    ),
                )
                for thread_id in ids
            }
        results: dict[str, ScraperResult | None] = {}
        for thread_id in ids:
            version = self._normalize_checker_version(versions.get(thread_id))
            if self._is_non_actionable_version(version):
                results[thread_id] = None
            else:
                results[thread_id] = {"success": True, "version": version}
        return results

    def check_versions(
        self, urls: Sequence[str], callback: BatchResultCallback | None = None
    ) -> dict[str, ScraperResult]:
        ids = list(
            dict.fromkeys(
                thread_id for url in urls if (thread_id := extract_thread_id(url))
            )
        )
        chunk_by_id: dict[str, list[str]] = {}
        for offset in range(0, len(ids), 100):
            chunk = ids[offset : offset + 100]
            for thread_id in chunk:
                chunk_by_id[thread_id] = chunk
        by_id: dict[str, ScraperResult | None] = {}
        results: dict[str, ScraperResult] = {}
        for url in urls:
            thread_id = extract_thread_id(url)
            if not thread_id:
                result = self._error(
                    "invalid_url",
                    msg("updates.message.valid_f95zone_thread_url_required"),
                )
            else:
                if thread_id not in by_id:
                    by_id.update(self._check_chunk(chunk_by_id[thread_id]))
                page_result = by_id[thread_id]
                if page_result is None:
                    page_result = self._get_page(thread_id)
                    if page_result.get("success") and self._is_non_actionable_version(
                        page_result.get("version")
                    ):
                        # The page itself was read, so its Completed flag,
                        # screenshots, links and edit metadata are still valid
                        # even though no version could be extracted.
                        page_result = {
                            **page_result,
                            "success": False,
                            "code": "extract_failed",
                            "error": msg(
                                "updates.message.could_not_extract_version_from_thread"
                            ),
                            "version": "",
                        }
                    by_id[thread_id] = page_result
                result = page_result
            results[url] = result
            if callback is not None and callback(url, result) is False:
                break
        return results

    def get_thread_version(
        self, url: str, include_metadata: bool = False
    ) -> ScraperResult:
        result = self.check_versions([url])[url]
        if include_metadata and result.get("success"):
            # A page fallback already has metadata; do not request it twice.
            if "thread_main_post_checked_at" not in result:
                metadata = self.get_thread_metadata(url)
                if not metadata.get("success"):
                    return metadata
                result = {**metadata, **result}
        return result

    def get_thread_metadata(self, url: str) -> ScraperResult:
        thread_id = extract_thread_id(url)
        if not thread_id:
            return self._error(
                "invalid_url", msg("updates.message.valid_f95zone_thread_url_required")
            )
        return self._get_page(thread_id)


def f95_get_bytes(url: str, max_bytes: int) -> bytes:
    def transport() -> bytes:
        assert_network_allowed(url=url)
        logging.getLogger(__name__).info("Downloading cover image")
        request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with cast(
            HTTPResponse,
            urlopen(request, timeout=30, context=ssl.create_default_context()),
        ) as response:
            if response.status != 200:
                raise ValueError(
                    msg("updates.message.cover_request_did_not_return_http")
                )
            data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(msg("game.screenshots.image_is_larger_than_20"))
            length = str(response.headers.get("Content-Length") or "")
            if length.isdigit() and int(length) != len(data):
                raise ValueError(msg("common.message.cover_download_cut_off"))
            return data

    return _run_paced_f95_request(transport, background=True)


@dataclass(frozen=True)
class _ThreadPageRead:
    ok: bool
    thread_id: str = ""
    status: int = 0
    html: str = ""
    error: dict[str, object] | None = None


def _read_thread_page(url: str, site: lewdcorner.Site = "f95") -> _ThreadPageRead:
    """Read a thread's HTML through the extension under the site's network rules."""
    if site == "lc":
        thread = lewdcorner.normalize_thread_url(url)
        if not thread:
            return _ThreadPageRead(
                ok=False,
                error={
                    "success": False,
                    "code": "invalid_url",
                    "error": msg("updates.message.invalid_lewdcorner_thread_url"),
                },
            )
        thread_id = lewdcorner.extract_thread_id(thread)
        try:
            assert_network_allowed(site="lc", url=thread)
            response = extension_bridge.fetch(thread, site="lc")
        except NetworkPolicyBlockedError as exc:
            return _ThreadPageRead(
                ok=False,
                error={"success": False, "code": exc.code, "error": exc.message},
            )
        except (extension_bridge.BridgeFailed, extension_bridge.BridgeUnavailable):
            return _ThreadPageRead(
                ok=False,
                error={
                    "success": False,
                    "code": "lc_extension_unavailable",
                    "error": msg("common.message.open_browser_with_wlib_extension"),
                },
            )
        from core import lewdcorner_plus

        lewdcorner_plus.note_thread_page(thread_id, response.body, response.status)
        return _ThreadPageRead(
            ok=True, thread_id=thread_id, status=response.status, html=response.body
        )

    thread_id = extract_thread_id(url)
    if not thread_id:
        return _ThreadPageRead(
            ok=False,
            error={
                "success": False,
                "code": "invalid_url",
                "error": msg("updates.message.invalid_f95zone_thread_url"),
            },
        )
    try:
        assert_network_allowed(site="f95", url=url)
    except NetworkPolicyBlockedError as exc:
        return _ThreadPageRead(
            ok=False,
            error={"success": False, "code": exc.code, "error": exc.message},
        )
    if not extension_bridge.is_available():
        return _ThreadPageRead(
            ok=False,
            error={
                "success": False,
                "code": "extension_unavailable",
                "error": msg("updates.message.open_browser_with_wlib_extension"),
            },
        )
    try:
        status, html = _f95_get_via_extension(
            f"https://f95zone.to/threads/{thread_id}/"
        )
    except (extension_bridge.BridgeFailed, extension_bridge.BridgeUnavailable):
        return _ThreadPageRead(
            ok=False,
            error={
                "success": False,
                "code": "extension_unavailable",
                "error": msg(
                    "updates.message.open_browser_with_wlib_extension_and_try_again"
                ),
            },
        )
    except _F95RequestError as exc:
        # The 429 cooldown refuses the request before the extension sees it.
        return _ThreadPageRead(
            ok=False,
            error={"success": False, "code": exc.code, "error": str(exc)},
        )
    scraper = Scraper()
    issue = scraper._classify_page_issue(status, scraper._page_title(html), html)  # pyright: ignore[reportPrivateUsage]
    if issue:
        return _ThreadPageRead(ok=False, error={"success": False, **issue})
    if status != 200:
        return _ThreadPageRead(
            ok=False,
            error={
                "success": False,
                "code": "scraper_error",
                "error": msg("updates.message.f95zone_returned_http", status=status),
            },
        )
    return _ThreadPageRead(ok=True, thread_id=thread_id, status=status, html=html)


def _parse_changelog_safe(
    html: str, site: lewdcorner.Site, thread_id: str
) -> tuple[bool, object]:
    """Parse a thread's changelog; return ``(ok, ParsedChangelog | None)``.

    Never logs post HTML or text on error.
    """
    from core.changelog import parse_changelog

    try:
        return True, parse_changelog(html, site=site)
    except Exception as exc:
        logging.getLogger("wlib.scraper").warning(
            "Thread %s (%s): changelog parse failed (%s)",
            thread_id,
            site,
            type(exc).__name__,
        )
        return False, None


def _fetch_lc_thread_download_links(url: str) -> dict[str, object]:
    from core.changelog import ParsedChangelog
    from core.download_links import parse_download_links

    page_read = _read_thread_page(url, site="lc")
    if not page_read.ok:
        return dict(
            page_read.error
            or {"success": False, "error": msg("updates.message.could_not_read_thread")}
        )
    login = msg("downloads.picker.sign_in_to_lewdcorner")
    try:
        page = lewdcorner.parse_thread_page(
            page_read.html, page_read.status, for_downloads=True
        )
    except lewdcorner.LcUpdateError as exc:
        message = {
            "lc_login_required": login,
            "lc_plus_required": msg("downloads.picker.this_is_an_lc_plus"),
            "lc_extract_failed": msg("updates.message.could_not_read_download_links"),
        }.get(exc.code, str(exc))
        return {"success": False, "code": exc.code, "error": message}
    result = parse_download_links(page_read.html, "lc", page_version=page.version)
    if not result["signed_in"]:
        return {"success": False, "code": "lc_login_required", "error": login}
    payload: dict[str, object] = {"success": True, **result}
    cl_ok, parsed = _parse_changelog_safe(page_read.html, "lc", page_read.thread_id)
    if cl_ok:
        payload["changelog"] = (
            parsed
            if isinstance(parsed, ParsedChangelog) and not parsed.signed_out
            else None
        )
    return payload


def fetch_thread_download_links(
    f95_url: str, site: lewdcorner.Site = "f95"
) -> dict[str, object]:
    """Fetch fresh download links through the signed-in browser session."""
    if site == "lc":
        return _fetch_lc_thread_download_links(f95_url)

    from core.changelog import ParsedChangelog
    from core.download_links import parse_download_links

    page_read = _read_thread_page(f95_url, site="f95")
    if not page_read.ok:
        return dict(
            page_read.error
            or {"success": False, "error": msg("updates.message.could_not_read_thread")}
        )
    html = page_read.html
    thread_id = page_read.thread_id
    scraper = Scraper()
    result = parse_download_links(html)
    # True when the release comes from the thread read's rules, not from a
    # bracketed title version: a download saved as "Unknown" before those rules
    # existed still relinks to it.
    version_fallback = False
    if result["version"] == "Unknown":
        # The download parser found no bracketed title version. Take the
        # version a thread read stores (a bare title version, else the starter
        # post): a saved download relinks only to its own release.
        thread_version = scraper._thread_version(html)  # pyright: ignore[reportPrivateUsage]
        if not scraper._is_non_actionable_version(thread_version):  # pyright: ignore[reportPrivateUsage]
            result = parse_download_links(html, page_version=thread_version)
            version_fallback = True
    if not result["signed_in"]:
        return {
            "success": False,
            "code": "login_required",
            "error": msg("updates.message.sign_in_to_f95zone_in_browser"),
        }
    builds = result["builds"]
    count = sum(len(build["mirrors"]) for build in builds)
    logging.getLogger("wlib.scraper").info(
        "Thread %s: found %d download links", thread_id, count
    )
    payload: dict[str, object] = {
        "success": True,
        **result,
        "version_fallback": version_fallback,
    }
    cl_ok, parsed = _parse_changelog_safe(html, "f95", thread_id)
    if cl_ok:
        payload["changelog"] = (
            parsed
            if isinstance(parsed, ParsedChangelog) and not parsed.signed_out
            else None
        )
    return payload


def fetch_thread_changelog(
    url: str, site: lewdcorner.Site = "f95"
) -> dict[str, object]:
    """Fetch and parse a thread's changelog through the browser extension."""
    from core.changelog import ParsedChangelog

    page_read = _read_thread_page(url, site=site)
    if not page_read.ok:
        return dict(
            page_read.error
            or {"success": False, "error": msg("updates.message.could_not_read_thread")}
        )

    if site == "lc":
        login = msg("downloads.picker.sign_in_to_lewdcorner")
        signed_out_readable = False
        try:
            _ = lewdcorner.parse_thread_page(
                page_read.html, page_read.status, for_downloads=True
            )
        except lewdcorner.LcUpdateError as exc:
            if exc.code == "lc_login_required" and page_read.status == 200:
                try:
                    _ = lewdcorner.parse_thread_page(
                        page_read.html, page_read.status, for_downloads=False
                    )
                    signed_out_readable = True
                except lewdcorner.LcUpdateError:
                    return {
                        "success": False,
                        "code": "lc_login_required",
                        "error": login,
                    }
            else:
                message = {
                    "lc_login_required": login,
                    "lc_plus_required": msg("downloads.picker.this_is_an_lc_plus"),
                    "lc_extract_failed": msg(
                        "updates.message.could_not_read_changelog_from_lewdcorner"
                    ),
                }.get(exc.code, str(exc))
                return {"success": False, "code": exc.code, "error": message}
        cl_ok, parsed = _parse_changelog_safe(page_read.html, "lc", page_read.thread_id)
        if not cl_ok:
            return {
                "success": False,
                "code": "lc_extract_failed",
                "error": msg(
                    "updates.message.could_not_read_changelog_from_lewdcorner"
                ),
            }
        if isinstance(parsed, ParsedChangelog) and parsed.signed_out:
            return {"success": False, "code": "lc_login_required", "error": login}
        if signed_out_readable and parsed is None:
            return {"success": False, "code": "lc_login_required", "error": login}
        return {"success": True, "changelog": parsed}

    if _xenforo_signed_in(page_read.html) is False:
        return {
            "success": False,
            "code": "login_required",
            "error": msg("updates.message.sign_in_to_f95zone_in_browser"),
        }
    cl_ok, parsed = _parse_changelog_safe(page_read.html, "f95", page_read.thread_id)
    if not cl_ok:
        return {
            "success": False,
            "code": "scraper_error",
            "error": msg("updates.message.could_not_read_changelog_from_f95zone"),
        }
    if isinstance(parsed, ParsedChangelog) and parsed.signed_out:
        return {
            "success": False,
            "code": "login_required",
            "error": msg("updates.message.sign_in_to_f95zone_in_browser"),
        }
    return {"success": True, "changelog": parsed}


def resolve_download_link(
    url: str,
    host: str,
    on_progress: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    *,
    site: lewdcorner.Site = "f95",
) -> dict[str, object]:
    """Pace only the start of a browser resolve, not its user interaction."""
    assert_network_allowed(site=site, url=url)
    return extension_bridge.resolve(
        url,
        host,
        on_progress=on_progress,
        start=_run_paced_f95_request,
        cancel=cancel,
        site=site,
    )
