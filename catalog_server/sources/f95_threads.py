# SPDX-License-Identifier: GPL-3.0-or-later
"""Details from the first post of F95 threads: overview, original title,
aliases, language (as written and as a list of names), the developer's
external IDs with their links, and the optional labels: OS (as written and
normalized), release date, thread update date, censorship, translator, a
translation hint and the time of the post's last edit.

The three dates stay apart: "Release Date" is what the post states,
"Thread Updated" is the label the uploader sets, and the edit time is when
the post was last changed. None of them is a version or a release event.

Threads whose feed `ts` is newer than their stored details are read in the
fresh check, newest first. Background steps then fill in threads that were
never read, one per step and most viewed first, along with older details
needing a count backfill.
Only logged-in pages are used: F95 hides links from guests.
"""

import logging
import re
from html.parser import HTMLParser
from typing import override
from urllib.parse import urlsplit

from core.f95_rating import extract_f95_review_count

from ..net import RateLimited, Response
from ..store import QUEUE_BACKFILL, QUEUE_CHANGED
from .base import SourceContext
from .forum_fields import (
    censorship,
    iso_date,
    normalize_platforms,
    split_platforms,
    translation_hint,
    utc_time,
)
from .post_ids import SECTION_LABELS, external_ids, parse_languages

log = logging.getLogger(__name__)

# Run reports look for this text to flag a lost F95 login.
NO_LOGIN = "F95 sees no login; check the cookie with check-f95-login"
# F95's /quick-check/ thread gate lasts 24 hours once triggered.
QUICK_CHECK_PAUSE_SECONDS = 24 * 60 * 60
QUICK_CHECK_REASON = "F95 redirected thread reads to /quick-check/"

THREAD_URL = "https://f95zone.to/threads/{thread_id}/"
# Statuses kept for a thread page that does not exist (any more) or is closed to us.
MISSING_STATUSES = (403, 404)
OVERVIEW_MAX_CHARS = 10_000
QUEUE_CHUNK = 50
# State key, set once the threads read without a review count went back in the queue.
COUNT_REREAD_KEY = "count_reread"

_LOGGED_IN_RE = re.compile(r'<html[^>]*\sdata-logged-in="(true|false)"')
_FIRST_POST_RE = re.compile(r"<article\b[^>]*\bmessage--post\b[^>]*>", re.S)
_LABEL_RE = re.compile(r"^([A-Za-z][A-Za-z ]{0,30}?)\s*:\s*(.*)$")

_ORIGINAL_TITLE_LABELS = frozenset(
    {"original title", "original name", "japanese title", "native title"}
)
_ALIAS_LABELS = frozenset(
    {
        "aliases",
        "alias",
        "also known as",
        "aka",
        "alternative title",
        "alternative titles",
    }
)
_LANGUAGE_LABELS = frozenset({"language", "languages"})
_OS_LABELS = frozenset({"os", "platform", "platforms"})
_CENSORED_LABELS = frozenset({"censored", "censorship"})
_TRANSLATOR_LABELS = frozenset({"translator", "translators"})
# The first post's own "Last edited" time (XenForo `message-lastEdit`).
_LAST_EDIT_RE = re.compile(
    r'<div class="message-lastEdit"[^>]*>.*?<time\b[^>]*\bdatetime="([^"]+)"', re.S
)
# Lines whose links belong to the game or its developer, not to a translator.
_ID_LINK_LABELS = frozenset({"developer", "developers", "publisher", "store", "stores"})
_ALIAS_SPLIT_RE = re.compile(r"\s*(?:,|;|\||\s/\s)\s*")

_SKIP_TAGS = frozenset({"noscript", "script", "style", "button", "iframe", "template"})
_BLOCK_TAGS = frozenset(
    {"div", "p", "li", "ul", "ol", "blockquote", "table", "tr", "h1", "h2", "h3", "h4"}
)


class _PostText(HTMLParser):
    """Text lines of one post, with the links found on each line."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.line: int = 0
        self.links: list[tuple[int, str]] = []
        self._skip: int = 0

    def _newline(self) -> None:
        self.parts.append("\n")
        self.line += 1

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif self._skip:
            return
        elif tag == "br" or tag in _BLOCK_TAGS:
            self._newline()
        elif tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append((self.line, href))

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and not self._skip:
            self._newline()

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif not self._skip and tag in _BLOCK_TAGS:
            self._newline()

    @override
    def handle_data(self, data: str) -> None:
        if not self._skip:
            text = data.replace("​", "").replace("\xa0", " ")
            # Source line breaks are not post line breaks; <br> makes those.
            self.parts.append(re.sub(r"\s+", " ", text))


def is_quick_check(response: Response) -> bool:
    """True when F95 redirected the thread request to its /quick-check/ gate."""
    return urlsplit(response.url).path.startswith("/quick-check")


def first_post_html(page: str) -> str:
    match = _FIRST_POST_RE.search(page)
    if match is None:
        raise ValueError("F95 thread page has no post")
    start = page.find('<div class="bbWrapper">', match.end())
    end = page.find("</article>", match.end())
    if start < 0 or end < 0 or start > end:
        raise ValueError("F95 thread page has no first post body")
    return page[start:end]


def _label(line: str) -> tuple[str, str] | None:
    match = _LABEL_RE.match(line)
    if match is None:
        return None
    return match.group(1).strip().lower(), match.group(2).strip()


def _tidy(lines: list[str]) -> str:
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(text) > OVERVIEW_MAX_CHARS:
        text = text[:OVERVIEW_MAX_CHARS].rstrip() + "…"
    return text


def parse_first_post(post_html: str) -> dict[str, object]:
    parser = _PostText()
    parser.feed(post_html)
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).split("\n")]
    links: dict[int, list[str]] = {}
    for line, href in parser.links:
        links.setdefault(line, []).append(href)

    overview: list[str] = []
    in_overview = False
    original_title: str | None = None
    aliases: list[str] = []
    language: str | None = None
    labels: dict[str, str] = {}
    id_urls: list[str] = []
    seen: set[str] = set()
    for index, line in enumerate(lines):
        labelled = _label(line)
        name, value = labelled if labelled else ("", "")
        if in_overview:
            if name not in SECTION_LABELS:
                overview.append(line)
                continue
            in_overview = False
        # The first of each label counts; later ones are in changelogs or notes.
        if not name or name in seen:
            continue
        seen.add(name)
        if name == "overview":
            in_overview = True
            overview.append(value)
        elif name in _ORIGINAL_TITLE_LABELS and value and original_title is None:
            original_title = value
        elif name in _ALIAS_LABELS and value and not aliases:
            aliases = [alias for alias in _ALIAS_SPLIT_RE.split(value) if alias]
        elif name in _LANGUAGE_LABELS and value and language is None:
            language = value
        elif value:
            for key, names in (
                ("os", _OS_LABELS),
                ("release", frozenset({"release date"})),
                ("updated", frozenset({"thread updated"})),
                ("censored", _CENSORED_LABELS),
                ("translator", _TRANSLATOR_LABELS),
            ):
                if name in names:
                    _ = labels.setdefault(key, value)
        if name in _ID_LINK_LABELS:
            id_urls.extend(links.get(index, []))

    os_text = labels.get("os")
    edited = _LAST_EDIT_RE.search(post_html)
    return {
        "overview": _tidy(overview) or None,
        "original_title": original_title,
        "aliases": aliases,
        "language": language,
        "languages": parse_languages(language),
        "external_ids": external_ids(id_urls),
        "os_text": os_text,
        "platforms": normalize_platforms(split_platforms(os_text)),
        "release_text": labels.get("release"),
        "released_at": iso_date(labels.get("release")),
        "thread_updated_text": labels.get("updated"),
        "thread_updated_at": iso_date(labels.get("updated")),
        "edited_at": utc_time(edited.group(1)) if edited else None,
        "censored_text": labels.get("censored"),
        "censored": censorship(labels.get("censored")),
        "translator": labels.get("translator"),
        "translation_hint": translation_hint(language, labels.get("translator")),
    }


class F95ThreadsSource:
    """Reads first posts with its own pacer budget (`f95_threads`)."""

    name: str = "f95_threads"

    def _since(self, ctx: SourceContext) -> int:
        """Threads changed after this feed `ts` count as changed; set on the first run."""
        since = ctx.state.get(self.name, "since_ts")
        if isinstance(since, int):
            return since
        newest = ctx.catalog.f95_newest_ts() or 0
        ctx.state.put(self.name, "since_ts", newest)
        return newest

    def _queue_since(self, ctx: SourceContext) -> int:
        """`_since`, after the one-time count re-read is set up."""
        if ctx.state.get(self.name, COUNT_REREAD_KEY) is None:
            # Pages read before the parser knew F95's "N ratings · a score
            # shows from 5 ratings" banner stored no count: read them once more.
            requeued = ctx.catalog.requeue_f95_missing_counts()
            ctx.state.put(self.name, COUNT_REREAD_KEY, 1)
            log.info(
                "f95_threads: %d threads without a review count are read again",
                requeued,
            )
        return self._since(ctx)

    def _fetch_and_store(
        self, ctx: SourceContext, thread_id: int, thread_ts: int
    ) -> bool:
        """Read and store one thread page. False when F95 redirected to /quick-check/."""
        response = ctx.pacer.request(
            self.name,
            THREAD_URL.format(thread_id=thread_id),
            ok_statuses=MISSING_STATUSES,
        )
        if is_quick_check(response):
            return False
        login = _LOGGED_IN_RE.search(response.text())
        if login is None:
            # Not an F95 page at all, e.g. a Cloudflare challenge: stop, store nothing.
            raise ValueError(
                f"F95 answered HTTP {response.status} without its own page"
            )
        if login.group(1) != "true":
            # Without the login F95 hides the links; never store such a page.
            raise ValueError(NO_LOGIN)
        if response.status in MISSING_STATUSES:
            # F95's own "not found" or "no permission" page.
            details: dict[str, object] = {"status": "missing"}
        else:
            try:
                details = {
                    "status": "ok",
                    **parse_first_post(first_post_html(response.text())),
                }
                details["rating_count"] = extract_f95_review_count(response.text())
            except ValueError:
                # Kept so one odd page does not block the queue; read again when it changes.
                log.warning("f95_threads: no first post on thread %s", thread_id)
                details = {"status": "unreadable"}
        ctx.rows += ctx.catalog.upsert_f95_details(
            thread_id, thread_ts, ctx.now(), details
        )
        return True

    def _read(
        self,
        ctx: SourceContext,
        thread_id: int,
        thread_ts: int,
        *,
        probe: tuple[int, int] | None = None,
    ) -> bool:
        """Read one thread; on /quick-check/ test one more page, then pause 24 hours.

        Returns True when a distinct `probe` thread was read and stored instead
        of `thread_id`.
        """
        if self._fetch_and_store(ctx, thread_id, thread_ts):
            return False
        probe_id, probe_ts = probe if probe is not None else (thread_id, thread_ts)
        log.warning(
            "f95_threads: thread %s redirected to /quick-check/; checking thread %s",
            thread_id,
            probe_id,
        )
        if not self._fetch_and_store(ctx, probe_id, probe_ts):
            ctx.pacer.pause(
                self.name, QUICK_CHECK_REASON, duration=QUICK_CHECK_PAUSE_SECONDS
            )
            raise RateLimited(self.name, QUICK_CHECK_REASON)
        return probe is not None and probe_id != thread_id

    def _check_pause(self, ctx: SourceContext) -> None:
        if (paused := ctx.pacer.paused.get(self.name)) is not None:
            raise RateLimited(self.name, paused)
        if (paused := ctx.pacer.paused.get("f95")) is not None:
            # F95 rate-limited the feed; leave it alone until the pause ends.
            raise RateLimited(self.name, f"f95 is paused: {paused}")

    def incremental(self, ctx: SourceContext) -> None:
        """Read every thread whose page changed since it was read."""
        self._check_pause(ctx)
        since = self._queue_since(ctx)
        skipped: set[int] = set()
        while queue := [
            item
            for item in ctx.catalog.f95_details_queue(since, QUEUE_CHUNK, QUEUE_CHANGED)
            if item[0] not in skipped
        ]:
            index = 0
            while index < len(queue):
                thread_id, thread_ts = queue[index]
                next_item = queue[index + 1] if index + 1 < len(queue) else None
                if self._read(ctx, thread_id, thread_ts, probe=next_item):
                    # One-off /quick-check/ on `thread_id` while `next_item`
                    # succeeded: skip `thread_id` for the rest of this check.
                    skipped.add(thread_id)
                    index += 2
                else:
                    index += 1
                ctx.checkpoint()

    def backfill_due(self, ctx: SourceContext) -> bool:
        return bool(
            ctx.catalog.f95_details_queue(self._queue_since(ctx), 1, QUEUE_BACKFILL)
        )

    def backfill_step(self, ctx: SourceContext) -> bool:
        """Read the first backfill thread; True when the backfill is empty."""
        self._check_pause(ctx)
        queue = ctx.catalog.f95_details_queue(self._queue_since(ctx), 2, QUEUE_BACKFILL)
        if not queue:
            return True
        thread_id, thread_ts = queue[0]
        probe = queue[1] if len(queue) > 1 else None
        _ = self._read(ctx, thread_id, thread_ts, probe=probe)
        return False

    def sweep_due(self, ctx: SourceContext) -> bool:
        del ctx
        return False

    def sweep_step(self, ctx: SourceContext) -> bool:
        del ctx
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        del ctx
