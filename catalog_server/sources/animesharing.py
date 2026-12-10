# SPDX-License-Identifier: GPL-3.0-or-later
"""Anime-Sharing: release threads of the "Hentai Games" forum (design D14).

Only the forum's list pages are read, never a thread page, so the builder
never sees a download link. A thread is kept only when its title holds a
DLsite code (RJ, VJ, BJ) or a FANZA code (`d 849347` or `d_849347`);
other threads (collections, lists, uploads without a code) are skipped.

From each title: the codes, the maker (the bracket after the date), the
date (`YYMMDD`), the version text and the clean title. The language comes
from the thread's prefix labels. No post text, image or link is stored.

The builder does not solve or get around a Cloudflare challenge: a challenge
page, 403, 429 or 503 pauses the source for 6 hours.

The weekly sweep reads every list page (newest activity first). The fresh
lane reads pages until it reaches threads whose last post is older than its
last run. A thread missing from two complete sweeps is marked removed.
"""

import html
import re
from datetime import UTC, datetime, timedelta
from typing import cast

from ..net import Response
from .base import SourceContext, periodic_sweep_due

SITE = "animesharing"
FORUM_URL = "https://www.anime-sharing.com/forums/hentai-games.38/"
SWEEP_INTERVAL = timedelta(days=7)
FRESH_MAX_PAGES = 20

_BLOCK_RE = re.compile(
    r'<div class="structItem structItem--thread[^"]*js-threadListItem-(\d+)"'
)
_TITLE_DIV_RE = re.compile(r'<div class="structItem-title"[^>]*>(.*?)</div>', re.S)
_TITLE_LINK_RE = re.compile(
    r'<a href="/threads/[^"]*?\.(\d+)/"[^>]*data-tp-primary="on"[^>]*>(.*?)</a>', re.S
)
_LABEL_RE = re.compile(r'<span class="label[^"]*"[^>]*>(.*?)</span>', re.S)
_LATEST_RE = re.compile(
    r'class="structItem-latestDate[^"]*"[^>]*data-timestamp="(\d+)"', re.S
)
_TAG_RE = re.compile(r"<[^>]*>")

_DLSITE_RE = re.compile(r"(?<![A-Za-z0-9])((?:RJ|VJ|BJ)\d{6,8})(?![0-9])")
_FANZA_RE = re.compile(r"(?<![A-Za-z0-9])d[ _](\d{5,8})(?![0-9])")
_DATE = r"\[(\d{6})\]"
_LEAD_RE = re.compile(rf"^[^\[]*?(?={_DATE})")
_DATES_RE = re.compile(rf"^(?:\s*{_DATE})+")
_BRACKET_RE = re.compile(r"^\s*\[([^\[\]]+)\]")
_VERSION_RE = re.compile(
    r"\((ver\s*[0-9][^()]*)\)|\[(v(?:er)?\s*[0-9][^\[\]]*)\]", re.I
)
_CODE_BRACKET_RE = re.compile(r"\[\s*(?:(?:RJ|VJ|BJ)\d{6,8}|d[ _]\d{5,8})\s*\]", re.I)
_EDGE_BRACKET_RE = re.compile(
    r"^\s*[\[(][^\[\]()]*[\])]\s*|\s*[\[(][^\[\]()]*[\])]\s*$"
)
_LANGUAGES = {
    "japanese": "Japanese",
    "english": "English",
    "chinese": "Chinese",
    "korean": "Korean",
    "other": "Other",
}


def _codes(text: str) -> tuple[list[str], list[str]]:
    dlsite = list(
        dict.fromkeys(match.group(1).upper() for match in _DLSITE_RE.finditer(text))
    )
    fanza = list(
        dict.fromkeys(f"d_{match.group(1)}" for match in _FANZA_RE.finditer(text))
    )
    return dlsite, fanza


def _posted_on(value: str) -> str | None:
    try:
        parsed = datetime.strptime(value, "%y%m%d")
    except ValueError:
        return None
    return parsed.strftime("%Y-%m-%d")


def _is_code(text: str) -> bool:
    return bool(_CODE_BRACKET_RE.fullmatch(f"[{text}]"))


def parse_title(raw: str, labels: list[str] | None = None) -> dict[str, object] | None:
    """The stored fields of a thread title; None without a DLsite or FANZA code."""
    raw = " ".join(raw.split())
    dlsite, fanza = _codes(raw)
    if not dlsite and not fanza:
        return None
    rest = raw
    # Uploader marks before the date (✨Shine✨, *Own Bought*, (同人ゲーム)).
    lead = _LEAD_RE.match(rest)
    if lead:
        rest = rest[lead.end() :]
    posted_on: str | None = None
    dates = _DATES_RE.match(rest)
    if dates:
        # With two dates ([261130][260925]) the last one is the release date
        # (the same game is listed elsewhere with only [260925]).
        posted_on = _posted_on(dates.group(1))
        rest = rest[dates.end() :]
    maker: str | None = None
    while (bracket := _BRACKET_RE.match(rest)) is not None:
        inner = bracket.group(1).strip()
        if _is_code(inner):
            rest = rest[bracket.end() :]
            continue
        if maker is None and dates:
            maker = html.unescape(inner)
            rest = rest[bracket.end() :]
        break
    version: str | None = None
    found = _VERSION_RE.search(rest)
    if found:
        version = (found.group(1) or found.group(2)).strip()
        rest = rest[: found.start()] + " " + rest[found.end() :]
    rest = _CODE_BRACKET_RE.sub(" ", rest)
    rest = " ".join(rest.split())
    while True:
        trimmed = _EDGE_BRACKET_RE.sub("", rest).strip()
        if trimmed == rest or not trimmed:
            break
        rest = trimmed
    title = html.unescape(rest).strip()
    if not title:
        return None
    languages = [
        _LANGUAGES[key]
        for label in labels or []
        if (key := label.strip("[] ").casefold()) in _LANGUAGES
    ]
    return {
        "title": title,
        "maker": maker,
        "posted_on": posted_on,
        "language": ", ".join(dict.fromkeys(languages)) or None,
        "dlsite_codes": dlsite,
        "fanza_codes": fanza,
        "version_text": version,
    }


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", fragment)).split())


def is_challenge(response: Response) -> bool:
    """A Cloudflare challenge or a refusal (not the `challenge-platform`
    script that normal pages carry)."""
    if response.status in (403, 429, 503):
        return True
    head = response.body[:65536]
    return b"<title>Just a moment...</title>" in head or b"cf-chl-" in head


def parse_list_page(body: str) -> list[dict[str, object]]:
    """Every thread block of a list page (sticky and normal): thread ID, raw
    title, labels and last post time, in page order."""
    threads: list[dict[str, object]] = []
    # Sticky threads (page 1 only) come before the normal thread list.
    normal_start = body.find("structItemContainer-group js-threadList")
    starts = [
        (match.start(), int(match.group(1))) for match in _BLOCK_RE.finditer(body)
    ]
    for index, (start, thread_id) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(body)
        block = body[start:end]
        title_div = _TITLE_DIV_RE.search(block)
        if title_div is None:
            continue
        link = _TITLE_LINK_RE.search(title_div.group(1))
        if link is None or int(link.group(1)) != thread_id:
            continue
        latest = _LATEST_RE.search(block)
        threads.append(
            {
                "thread_id": thread_id,
                "sticky": 0 <= start < normal_start,
                "raw_title": _text(link.group(2)),
                "labels": [
                    _text(match.group(1))
                    for match in _LABEL_RE.finditer(title_div.group(1))
                ],
                "last_post_at": datetime.fromtimestamp(
                    int(latest.group(1)), UTC
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                if latest
                else None,
            }
        )
    return threads


def thread_rows(threads: list[dict[str, object]]) -> list[dict[str, object]]:
    """The stored rows of the coded threads."""
    rows: list[dict[str, object]] = []
    seen: set[int] = set()
    for thread in threads:
        thread_id = thread["thread_id"]
        assert isinstance(thread_id, int)
        if thread_id in seen:
            continue
        labels = thread["labels"]
        parsed = parse_title(
            str(thread["raw_title"]),
            [str(label) for label in cast(list[object], labels)]
            if isinstance(labels, list)
            else [],
        )
        if parsed is None:
            continue
        seen.add(thread_id)
        rows.append(
            {
                "thread_id": thread_id,
                "raw_title": thread["raw_title"],
                **parsed,
                "last_post_at": thread["last_post_at"],
                "url": f"https://www.anime-sharing.com/threads/{thread_id}/",
            }
        )
    return rows


def page_url(page: int) -> str:
    return FORUM_URL if page <= 1 else f"{FORUM_URL}page-{page}"


class AnimeSharingSource:
    name: str = SITE

    def _page(self, ctx: SourceContext, page: int) -> list[dict[str, object]]:
        response = ctx.pacer.request(SITE, page_url(page), is_rate_limited=is_challenge)
        threads = parse_list_page(response.text())
        if not threads:
            raise ValueError(f"Anime-Sharing list page {page} has no threads")
        ctx.upsert("animesharing_threads", "thread_id", thread_rows(threads))
        return threads

    def incremental(self, ctx: SourceContext) -> None:
        since = ctx.state.get(SITE, "posted_since")
        if not isinstance(since, str):
            return
        started = ctx.now()
        for page in range(1, FRESH_MAX_PAGES + 1):
            threads = self._page(ctx, page)
            # Sticky threads stay on page 1 whatever their age; the list after
            # them is newest activity first.
            times = [
                str(t["last_post_at"])
                for t in threads
                if t["last_post_at"] and not t["sticky"]
            ]
            if not times or min(times) < since:
                break
            ctx.checkpoint()
        ctx.state.put(SITE, "posted_since", started)

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, SITE, SWEEP_INTERVAL)

    def sweep_step(self, ctx: SourceContext) -> bool:
        page = ctx.state.get(SITE, "sweep_page", 1)
        page = page if isinstance(page, int) and page > 0 else 1
        if page == 1:
            ctx.state.put(SITE, "sweep_posted_since", ctx.now())
        threads = self._page(ctx, page)
        ids = [int(str(t["thread_id"])) for t in threads if not t["sticky"]]
        # Past the last page XenForo shows the last page again.
        if ids == ctx.state.get(SITE, "sweep_last_ids"):
            return True
        ctx.state.put(SITE, "sweep_last_ids", ids)
        ctx.state.put(SITE, "sweep_page", page + 1)
        ctx.checkpoint()
        return False

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(SITE, "sweep_page", None)
        ctx.state.put(SITE, "sweep_last_ids", None)
        since = ctx.state.get(SITE, "sweep_posted_since")
        if isinstance(since, str) and ctx.state.get(SITE, "posted_since") is None:
            ctx.state.put(SITE, "posted_since", since)
        ctx.state.put(SITE, "sweep_posted_since", None)
