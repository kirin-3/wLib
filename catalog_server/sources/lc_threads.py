# SPDX-License-Identifier: GPL-3.0-or-later
"""Details from the first post of LewdCorner threads: the developer, the
developer links and their IDs, the release date, the languages, the OS list
and the overview.

LC keeps most of these in XenForo custom fields (`dl[data-field]`) above the
post body, so only the overview comes from free text. The queue is the same
as F95's: the fresh check reads threads changed since their details were read,
newest first; background steps read threads never read, one per step and most
viewed first. Pages are read as a guest, with no
login cookie. A page must be LC's own guest page (`data-logged-in="false"`);
anything else, such as a Cloudflare challenge or a page with a login, stops
LC for the pause and stores nothing.

Optional fields (enrich-community-provider-metadata): the OS list's known
platform names, the "Latest Update" date (`dateversionrelease`), the
`warning` custom field as shown (its label and value; fixtures label it
"Allow others to update?") and a translation hint from the language text.
A field the page does not show stays unknown.

For a Plus (`Premium`) thread this step also stores the page's Version field,
tags and first-post images: without a Plus account no feed gives them. A page
without a version or tags keeps the stored ones.

The feed has no full-size images since 2026-12-02. So a `Free` thread without
a cover gets the first attachment image of its first post, and one without
screenshots gets the others. Stored images of a `Free` thread are never
replaced. Threads stored without a cover are read once more for this.
"""

import logging
import re
from datetime import datetime
from html.parser import HTMLParser
from typing import cast, override

from ..net import RateLimited
from ..store import QUEUE_BACKFILL, QUEUE_CHANGED
from .base import SourceContext
from .lc import lc_pause
from .forum_fields import normalize_platforms, translation_hint
from .post_ids import SECTION_LABELS, external_ids, parse_languages

log = logging.getLogger(__name__)

THREAD_URL = "https://lewdcorner.com/threads/{thread_id}/"
# LC answers "no permission" with 403 and its own page; an unknown thread
# gets nginx's plain 404 page, which has no LC markup.
MISSING_STATUSES = (403, 404)
OVERVIEW_MAX_CHARS = 10_000
QUEUE_CHUNK = 50
MAX_SCREENSHOTS = 20

_LC_PAGE_RE = re.compile(r'<html[^>]*\sdata-logged-in="(?:true|false)"')
_GUEST_PAGE_RE = re.compile(r'<html[^>]*\sdata-logged-in="false"')
_TAG_LIST_RE = re.compile(r'<dl\b[^>]*\bclass="tagList\b.*?</dl>', re.S)
_TAG_SLUG_RE = re.compile(r'\bclass="tagItem tagItem--tag_([^"\s]+)')
_FIRST_POST_RE = re.compile(r"<article\b[^>]*\bmessage--post\b[^>]*>", re.S)
_FIELD_RE = re.compile(r'<dl\b[^>]*\bdata-field="([^"]+)"[^>]*>(.*?)</dl>', re.S)
_DD_RE = re.compile(r"<dd\b[^>]*>(.*)</dd>", re.S)
_DT_RE = re.compile(r"<dt\b[^>]*>(.*?)</dt>", re.S)
_LI_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.S)
_BODY_RE = re.compile(r"<article\b[^>]*\bmessage-body\b[^>]*>", re.S)
_HREF_RE = re.compile(r'<a\b[^>]*\shref="([^"]+)"', re.S)
_LINK_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S)
_IMG_RE = re.compile(r"<img\b", re.I)
# Full LC attachments, not `/data/attachments/` thumbnails or `/proxy.php`
# images. The same rule as `_IMAGE_URL` in core/lewdcorner.py and
# `LC_IMAGE_RE` in extension/background.js; the builder imports no app code.
_ATTACHMENT_URL_RE = re.compile(r"https://lewdcorner\.com/attachments/[^/?#\s]+\.\d+/")

_SKIP_TAGS = frozenset({"noscript", "script", "style", "button", "iframe", "template"})
_BLOCK_TAGS = frozenset(
    {"div", "p", "li", "ul", "ol", "blockquote", "table", "tr", "h1", "h2", "h3", "h4"}
)


class _Text(HTMLParser):
    """Text lines of a fragment. Spoiler blocks are left out: on LC they hold
    the genre, changelog and notes, not the overview."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip: int = 0
        # Depth of open <div>s inside a skipped spoiler, so its end is found.
        self._spoiler_divs: int = 0

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._spoiler_divs:
            if tag == "div":
                self._spoiler_divs += 1
            return
        if tag == "div" and "bbCodeSpoiler" in (dict(attrs).get("class") or "").split():
            self._spoiler_divs = 1
            self.parts.append("\n")
            return
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif not self._skip and (tag == "br" or tag in _BLOCK_TAGS):
            self.parts.append("\n")

    @override
    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and not self._skip and not self._spoiler_divs:
            self.parts.append("\n")

    @override
    def handle_endtag(self, tag: str) -> None:
        if self._spoiler_divs:
            if tag == "div":
                self._spoiler_divs -= 1
            return
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif not self._skip and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    @override
    def handle_data(self, data: str) -> None:
        if not self._skip and not self._spoiler_divs:
            text = data.replace("​", "").replace("\xa0", " ")
            self.parts.append(re.sub(r"\s+", " ", text))


def _lines(fragment: str) -> list[str]:
    parser = _Text()
    parser.feed(fragment)
    parser.close()
    return [line.strip() for line in "".join(parser.parts).split("\n")]


def _text(fragment: str) -> str:
    return " ".join(line for line in _lines(fragment) if line)


def first_post_html(page: str) -> str:
    match = _FIRST_POST_RE.search(page)
    if match is None:
        raise ValueError("LC thread page has no post")
    return page[match.end() :]


def _field_blocks(post: str) -> list[tuple[str, str]]:
    """(`data-field` name, inner HTML of its <dl>) above the post body."""
    start = post.find("message-fields--before")
    body = _BODY_RE.search(post)
    if start < 0:
        return []
    end = body.start() if body is not None and body.start() > start else len(post)
    return cast(list[tuple[str, str]], _FIELD_RE.findall(post[start:end]))


def _fields(post: str) -> dict[str, str]:
    """`data-field` name to the inner HTML of its <dd>; the first of each counts."""
    found: dict[str, str] = {}
    for name, block in _field_blocks(post):
        dd = _DD_RE.search(block)
        if dd is not None and name not in found:
            found[name] = dd.group(1)
    return found


def _field_label(post: str, name: str) -> str | None:
    """The <dt> text of the first `name` field."""
    for field, block in _field_blocks(post):
        if field == name:
            dt = _DT_RE.search(block)
            return (_text(dt.group(1)) or None) if dt is not None else None
    return None


def _release_date(text: str | None) -> str | None:
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def _section_label(line: str) -> str:
    return line.rstrip(" :").strip().lower()


def _message_body(post: str) -> str | None:
    """The first post's message text as HTML, or None when there is none."""
    body = _BODY_RE.search(post)
    if body is None:
        return None
    end = post.find("</article>", body.end())
    return post[body.end() : end if end >= 0 else len(post)]


def _overview(post: str) -> str | None:
    body = _message_body(post)
    if body is None:
        return None
    lines = _lines(body)
    # Text after an "Overview:" label, or the whole text when there is none.
    start = 0
    for index, line in enumerate(lines):
        if _section_label(line.split(":", 1)[0]) == "overview" and ":" in line:
            lines[index] = line.split(":", 1)[1].strip()
            start = index
            break
    kept: list[str] = []
    for line in lines[start:]:
        label = (
            _section_label(line.split(":", 1)[0])
            if ":" in line
            else _section_label(line)
        )
        if label in SECTION_LABELS:
            break
        kept.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if len(text) > OVERVIEW_MAX_CHARS:
        text = text[:OVERVIEW_MAX_CHARS].rstrip() + "…"
    return text or None


def page_tags(page: str) -> list[str]:
    """The thread's tag slugs, the feed's spelling (`tagItem--tag_<slug>`)."""
    found = _TAG_LIST_RE.search(page)
    if found is None:
        return []
    tags: list[str] = []
    for slug in cast(list[str], _TAG_SLUG_RE.findall(found.group(0))):
        if slug not in tags:
            tags.append(slug)
    return tags


def page_screenshots(
    post: str, cover_url: str | None, limit: int = MAX_SCREENSHOTS
) -> list[str]:
    """Full attachment links that wrap an image in the first post's message,
    in page order, each once, at most `limit`, without the cover."""
    body = _message_body(post)
    if body is None:
        return []
    urls: list[str] = []
    for attrs, inner in cast(list[tuple[str, str]], _LINK_RE.findall(body)):
        href = _HREF_RE.match(f"<a {attrs}>")
        if href is None or _IMG_RE.search(inner) is None:
            continue
        url = href.group(1)
        if _ATTACHMENT_URL_RE.fullmatch(url) and url != cover_url and url not in urls:
            urls.append(url)
            if len(urls) >= limit:
                break
    return urls


def page_images(post: str, cover_url: str | None) -> tuple[str | None, list[str]]:
    """The cover and the screenshots the first post gives a thread that has
    `cover_url`; without one, the first image is the cover."""
    if cover_url:
        return None, page_screenshots(post, cover_url)
    images = page_screenshots(post, None, MAX_SCREENSHOTS + 1)
    return (images[0] if images else None), images[1:]


def page_version(post: str) -> str | None:
    """The first post's Version field."""
    field = _fields(post).get("version")
    return (_text(field) or None) if field is not None else None


def parse_first_post(post: str) -> dict[str, object]:
    fields = _fields(post)
    developer = _text(fields["Developer"]) if "Developer" in fields else ""
    release_text = (
        _text(fields["dategamerelease"]) if "dategamerelease" in fields else ""
    )
    language = _text(fields["Language"]) if "Language" in fields else ""
    os_list = [
        _text(item) for item in cast(list[str], _LI_RE.findall(fields.get("OS", "")))
    ]
    links = [
        href.replace("&amp;", "&")
        for href in cast(list[str], _HREF_RE.findall(fields.get("donations", "")))
    ]
    version_date_text = (
        _text(fields["dateversionrelease"]) if "dateversionrelease" in fields else ""
    )
    warning = fields.get("warning")
    warning_items = (
        [_text(item) for item in cast(list[str], _LI_RE.findall(warning))]
        if warning is not None
        else []
    )
    warning_text = ", ".join(item for item in warning_items if item) or (
        _text(warning) if warning is not None else ""
    )
    os_names = [name for name in os_list if name]
    return {
        "overview": _overview(post),
        "developer": developer or None,
        "release_text": release_text or None,
        "released_at": _release_date(release_text),
        "language": language or None,
        "languages": parse_languages(language),
        "os": os_names,
        "external_ids": external_ids(links),
        "platforms": normalize_platforms(os_names),
        "version_date_text": version_date_text or None,
        "version_date": _release_date(version_date_text),
        "warning_label": _field_label(post, "warning") if warning_text else None,
        "warning_text": warning_text or None,
        "translation_hint": translation_hint(language),
    }


class LcThreadsSource:
    """Reads LC first posts with its own pacer budget (`lc_threads`)."""

    name: str = "lc_threads"

    def _since(self, ctx: SourceContext) -> int:
        """Threads changed after this feed `ts` count as changed; set on the first run."""
        since = ctx.state.get(self.name, "since_ts")
        if isinstance(since, int):
            return since
        newest = ctx.catalog.lc_newest_ts() or 0
        ctx.state.put(self.name, "since_ts", newest)
        return newest

    def _stop(self, ctx: SourceContext, reason: str) -> ValueError:
        """Pause LC (no guest step goes on) and return the error to raise."""
        ctx.pacer.pause(self.name, reason)
        return ValueError(reason)

    def _read(
        self,
        ctx: SourceContext,
        thread_id: int,
        thread_ts: int,
        premium: bool,
        cover_url: str | None = None,
    ) -> bool:
        """Read and store one thread page. True for a Plus page read with
        status `ok` that gave no attachment images."""
        response = ctx.pacer.request(
            self.name,
            THREAD_URL.format(thread_id=thread_id),
            ok_statuses=MISSING_STATUSES,
        )
        html = response.text()
        post: str | None = None
        if response.status == 404:
            details: dict[str, object] = {"status": "missing"}
        elif _LC_PAGE_RE.search(html) is None:
            # Not an LC page, e.g. a Cloudflare challenge: stop, store nothing.
            raise self._stop(
                ctx, f"LC answered HTTP {response.status} without its own page"
            )
        elif _GUEST_PAGE_RE.search(html) is None:
            # A login on a guest request means a cookie was sent; store nothing.
            raise self._stop(ctx, "LC answered a guest request with a logged-in page")
        elif response.status in MISSING_STATUSES:
            # LC's "no permission" page.
            details = {"status": "missing"}
        else:
            try:
                post = first_post_html(html)
                details = {"status": "ok", **parse_first_post(post)}
            except ValueError:
                # Kept so one odd page does not block the queue; read again when it changes.
                log.warning("lc_threads: no first post on thread %s", thread_id)
                details = {"status": "unreadable"}
        if not premium:
            cover, others = (
                page_images(post, cover_url) if post is not None else (None, [])
            )
            ctx.rows += ctx.catalog.upsert_lc_details(
                thread_id, thread_ts, ctx.now(), details, cover, others
            )
            return False
        screens = page_screenshots(post, cover_url) if post is not None else []
        ctx.rows += ctx.catalog.upsert_lc_premium_details(
            thread_id,
            thread_ts,
            ctx.now(),
            details,
            page_version(post) if post is not None else None,
            page_tags(html) if post is not None else [],
            screens,
        )
        return details["status"] == "ok" and not screens

    def _log_without_images(self, count: int) -> None:
        if count:
            # A sudden jump means LC changed its post markup.
            log.info("lc_threads: %d Plus pages gave no attachment images", count)

    def _check_pause(self, ctx: SourceContext) -> None:
        if (paused := lc_pause(ctx.pacer)) is not None:
            # An LC step was rate-limited or challenged; wait for the pause to end.
            raise RateLimited(self.name, paused)

    def incremental(self, ctx: SourceContext) -> None:
        """Read every thread whose page changed since it was read, then the
        Plus threads and the threads without a cover whose images were never
        taken from their page."""
        self._check_pause(ctx)
        since = self._since(ctx)
        without_images = 0
        try:
            while queue := ctx.catalog.lc_details_queue(
                since, QUEUE_CHUNK, QUEUE_CHANGED
            ):
                targets = ctx.catalog.lc_page_targets(
                    thread_id for thread_id, _ts in queue
                )
                for thread_id, thread_ts in queue:
                    if self._read(ctx, thread_id, thread_ts, *targets[thread_id]):
                        without_images += 1
                    ctx.checkpoint()
        finally:
            # Also when the budget ends the step.
            self._log_without_images(without_images)

    def backfill_due(self, ctx: SourceContext) -> bool:
        return bool(ctx.catalog.lc_details_queue(self._since(ctx), 1, QUEUE_BACKFILL))

    def backfill_step(self, ctx: SourceContext) -> bool:
        """Read the first backfill thread; True when the backfill is empty."""
        self._check_pause(ctx)
        queue = ctx.catalog.lc_details_queue(self._since(ctx), 1, QUEUE_BACKFILL)
        if not queue:
            return True
        thread_id, thread_ts = queue[0]
        targets = ctx.catalog.lc_page_targets([thread_id])
        if self._read(ctx, thread_id, thread_ts, *targets[thread_id]):
            self._log_without_images(1)
        return False

    def sweep_due(self, ctx: SourceContext) -> bool:
        del ctx
        return False

    def sweep_step(self, ctx: SourceContext) -> bool:
        del ctx
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        del ctx
