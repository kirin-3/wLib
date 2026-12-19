# SPDX-License-Identifier: GPL-3.0-or-later
"""Ryuugames through the WordPress REST API.

Post bodies supply store IDs, developer, original title, language and the
description section. The full body and download links are never stored.

Allowlisted observations (enrich-community-provider-metadata): only the
INFO lines `Title` (aliases), `Language` (an "official" marker names the
original language, never an official translation), `Released date` and the
store links before the download section are read. Everything from the
"LINK DOWNLOAD" heading on is cut off first, and description lines that look
like a password are dropped.

A post without a body cover gets its WordPress featured image: the media
items are asked for in bounded batches and kept only when WordPress says
the item is an image attached to that post and its file is on Ryuugames'
own upload path. The result goes to `featured_cover_url`; the body cover in
`cover_url` always wins.
"""

import logging
import re
from datetime import date, timedelta
from html import unescape
from typing import cast
from urllib.parse import quote

from core.catalog_format import ryuu_cover_allowed

from ..net import Response
from .base import SourceContext, cap_description, periodic_sweep_due

log = logging.getLogger(__name__)

# A full re-crawl reads every post body; `modified_after` covers the rest.
SWEEP_INTERVAL = timedelta(days=7)

POSTS_URL = (
    "https://www.ryuugames.com/wp-json/wp/v2/posts?per_page=100&page={page}"
    + "&orderby={orderby}&order={order}"
    + "&_fields=id,date_gmt,modified_gmt,link,title,content,categories,featured_media"
)
# Media items for the featured images, at most MEDIA_BATCH IDs a request.
MEDIA_URL = (
    "https://www.ryuugames.com/wp-json/wp/v2/media?include={ids}"
    + "&per_page={count}&_fields=id,post,media_type,source_url"
)
MEDIA_BATCH = 50
# Media requests in one fresh check; the rest waits for the next check.
MEDIA_BATCHES_PER_CHECK = 2
CATEGORY_NAMES: dict[int, str] = {
    903: "English",
    123: "Japanese RAW",
    22377: "MTL",
}
TUTORIAL_CATEGORY = 9041

_RJ_RE = re.compile(r"\b((?:RJ|VJ)\d{6,8})\b")
_STEAM_RE = re.compile(r"https?://store\.steampowered\.com/app/(\d+)\b")
_VNDB_RE = re.compile(r"https?://(?:www\.)?vndb\.org/(v\d+)\b")
_DEVELOPER_RE = re.compile(r"Developer\s*:\s*([^\n]+)")
_IMG_RE = re.compile(
    r'<img [^>]*src="(https://www\.ryuugames\.com/wp-content/uploads/[^"]+)"'
)
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(
    r"</?(?:br|div|p|h[1-6]|ul|ol|li|blockquote|table|tr|section)\b[^>]*>", re.I
)
_HEADING_RE = re.compile(r"^[A-Z][A-Z ]*$|^LINK[^\S\n]+DOWNLOAD\b", re.M)
_INFO_FIELD_RE = re.compile(
    r"^(original title|language|title|released date|release date)[ \t]*:[ \t]*(.*)$",
    re.I | re.M,
)
# Store links before the download section; the IDs only, never the links.
_GETCHU_RE = re.compile(r"https?://(?:www\.)?getchu\.com/soft\.phtml\?id=(\d+)\b")
_DOWNLOAD_HEADING_RE = re.compile(
    r"<(?:h\d|p|div|strong|b)\b[^>]*>(?:\s|&nbsp;|<[^>]+>)*(?:LINK(?:\s|&nbsp;)+DOWNLOAD|DOWNLOAD(?:\s|&nbsp;)+LINKS?)\b",
    re.I,
)
_SECRET_LINE_RE = re.compile(
    r"\bpass(?:word|wd)?\b|\bpwd\b|\b(?:https?|ftp|magnet):|www\.|<[^>]+>|解凍|パスワード|密码|密碼",
    re.I,
)
_OFFICIAL_RE = re.compile(r"\(\s*official\s*\)", re.I)
_MTL_RE = re.compile(r"\bMTL\b|machine[ -]?trans", re.I)
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_LANGUAGE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z -]{1,24}$")
MAX_ALIASES = 5
ALIAS_MAX_CHARS = 200
_VERSION_RE = re.compile(r"\((V[^)]*)\)", re.I)
_LANG_PREFIX_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")
_TITLE_NOISE_RE = re.compile(
    r"\((?:V[^)]*|RJ\d+|VJ\d+|Official|Chapter[^)]*)\)|\bUncensored\b|\bFree Download\b",
    re.I,
)


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def clean_title(raw: str) -> tuple[str, str | None]:
    """Split a post title into (game title, first version)."""
    version_match = _VERSION_RE.search(raw)
    title = _TITLE_NOISE_RE.sub("", _LANG_PREFIX_RE.sub("", raw))
    title = re.sub(r"\s{2,}", " ", title).strip(" -")
    return title or raw.strip(), version_match.group(1) if version_match else None


def _post_section(text: str, name: str) -> str:
    start = re.search(rf"^{name}$", text, re.M)
    if start is None:
        return ""
    after_heading = text[start.end() :]
    next_heading = _HEADING_RE.search(after_heading)
    return after_heading[: next_heading.start() if next_heading else None].strip()


def _before_downloads(html: str) -> str:
    """The body up to the "LINK DOWNLOAD" heading: links, buttons and notes
    after it are never read."""
    heading = _DOWNLOAD_HEADING_RE.search(html)
    return html[: heading.start()] if heading else html


def _without_secrets(text: str) -> str:
    return "\n".join(
        line for line in text.split("\n") if not _SECRET_LINE_RE.search(line)
    )


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _aliases(title_line: str | None, *known: str | None) -> list[str]:
    """Other names from the INFO `Title` line: the parts after `, ` that are
    not the post's title or original title. A line with a one-word part is
    one name (a comma inside a title), not a list."""
    line = " ".join((title_line or "").split())
    if not line or line in {"–", "-"}:
        return []
    parts = [part.strip() for part in line.split(", ") if part.strip()]
    if len(parts) > 1 and any(len(part.split()) < 2 for part in parts):
        parts = [line]
    skip = {_norm(name) for name in known if name}
    aliases: list[str] = []
    for part in parts:
        if _norm(part) in skip or len(part) > ALIAS_MAX_CHARS:
            continue
        if part not in aliases:
            aliases.append(part)
    return aliases[:MAX_ALIASES]


def _languages(text: str) -> list[str]:
    names: list[str] = []
    for part in re.split(r",|/|&|\band\b", _OFFICIAL_RE.sub("", text)):
        name = " ".join(part.split()).strip(" .")
        if name.casefold() == "etc" or not _LANGUAGE_NAME_RE.match(name):
            continue
        names.append(name[:1].upper() + name[1:])
    return list(dict.fromkeys(names))


def _language_evidence(
    language: str | None, categories: list[str], raw_title: str
) -> dict[str, object]:
    """Original language, official languages and a translation hint.

    One language marked official is the original language; several are the
    official languages as stated. Neither claims an official translation.
    `machine` comes from the MTL category or an MTL marker."""
    text = language or ""
    official = bool(_OFFICIAL_RE.search(text))
    names = _languages(text) if official else []
    machine = "MTL" in categories or bool(_MTL_RE.search(f"{text} {raw_title}"))
    return {
        "original_language": names[0] if len(names) == 1 else None,
        "official_languages": names if len(names) > 1 else [],
        "translation": "machine" if machine else None,
    }


def _stated_date(text: str | None) -> str | None:
    match = _ISO_DATE_RE.search(text or "")
    if match is None:
        return None
    try:
        return date(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        ).isoformat()
    except ValueError:
        return None


def featured_media_url(item: object, post_id: int) -> str | None:
    """The `source_url` of a media item that is an image attached to
    `post_id` on Ryuugames' own upload path, else None."""
    if not isinstance(item, dict):
        return None
    media = cast(dict[str, object], item)
    url = media.get("source_url")
    if (
        media.get("post") != post_id
        or media.get("media_type") != "image"
        or not isinstance(url, str)
        or not ryuu_cover_allowed(url)
    ):
        return None
    return url


def parse_post(post: dict[str, object]) -> dict[str, object] | None:
    post_id = post.get("id")
    if not isinstance(post_id, int):
        return None
    categories = [
        item
        for item in cast(list[object], post.get("categories") or [])
        if isinstance(item, int)
    ]
    if TUTORIAL_CATEGORY in categories:
        return None
    title_obj = post.get("title")
    content_obj = post.get("content")
    raw_title = unescape(
        str(cast(dict[str, object], title_obj).get("rendered") or "")
        if isinstance(title_obj, dict)
        else ""
    )
    html = _before_downloads(
        str(cast(dict[str, object], content_obj).get("rendered") or "")
        if isinstance(content_obj, dict)
        else ""
    )
    section_text = unescape(
        _TAG_RE.sub("", _BLOCK_TAG_RE.sub("\n", re.sub(r"\s+", " ", html)))
    )
    section_text = "\n".join(line.strip() for line in section_text.splitlines())
    section_text = _without_secrets(section_text)
    developer = _DEVELOPER_RE.search(section_text)
    info = {
        match.group(1).lower(): match.group(2)
        for match in _INFO_FIELD_RE.finditer(_post_section(section_text, "INFO"))
    }
    original_title = info.get("original title") or None
    if original_title in {"–", "-"}:
        original_title = None
    description = re.sub(
        r"\n{3,}",
        "\n\n",
        _post_section(section_text, "DESCRIPTION"),
    )
    # Only the lead image is a cover. A screenshot or banner further
    # down the post must not suppress the featured media lookup.
    cover = _IMG_RE.match(
        re.sub(r"^(?:\s|<(?:p|div|a|figure|center)\b[^>]*>)*", "", html, flags=re.I)
    )
    title, version = clean_title(raw_title)
    category_names = [
        CATEGORY_NAMES[item] for item in categories if item in CATEGORY_NAMES
    ]
    released = info.get("released date") or info.get("release date") or None
    featured = post.get("featured_media")
    return {
        "post_id": post_id,
        "title": title,
        "raw_title": raw_title,
        "developer": developer.group(1).strip() if developer else None,
        "original_title": original_title,
        "language": info.get("language") or None,
        "description": cap_description(description) or None,
        "version": version,
        "categories": category_names,
        "rj_codes": _unique(_RJ_RE.findall(raw_title + "\n" + html)),
        "steam_ids": _unique(_STEAM_RE.findall(html)),
        "vndb_ids": _unique(_VNDB_RE.findall(html)),
        "getchu_ids": _unique(_GETCHU_RE.findall(html)),
        "aliases": _aliases(info.get("title"), title, original_title),
        "release_text": released[:100] if released else None,
        "released_at": _stated_date(released),
        **_language_evidence(info.get("language"), category_names, raw_title),
        "featured_media": featured
        if isinstance(featured, int) and not isinstance(featured, bool) and featured > 0
        else None,
        "published_at": _gmt(post.get("date_gmt")),
        "updated_at": _gmt(post.get("modified_gmt")),
        "cover_url": cover.group(1)
        if cover and ryuu_cover_allowed(cover.group(1))
        else None,
        "url": str(post.get("link") or f"https://www.ryuugames.com/?p={post_id}"),
    }


def _gmt(value: object) -> str | None:
    return f"{value}Z" if isinstance(value, str) and value else None


def parse_posts(response: Response) -> tuple[list[dict[str, object]], int, int]:
    """Return the stored rows, the total page count and how many posts the page held."""
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError("Ryuugames response is not a list")
    posts = [
        cast(dict[str, object], item)
        for item in cast(list[object], payload)
        if isinstance(item, dict)
    ]
    rows = [row for post in posts if (row := parse_post(post)) is not None]
    total = (response.header("X-WP-TotalPages") or "").strip()
    if not total.isdecimal():
        # Without a page count the end of the list is unknown. Reading this as
        # zero pages would complete the sweep and retire the unread posts.
        raise ValueError("Ryuugames response has no valid page count")
    return rows, int(total), len(posts)


class RyuugamesSource:
    name: str = "ryuugames"

    def _fetch(self, ctx: SourceContext, url: str, *, page: int) -> int:
        # WordPress answers 400 for a page past the end.
        response = ctx.pacer.request(self.name, url, ok_statuses=frozenset({400}))
        if response.status == 400:
            if page == 1 and ctx.catalog.count(self.name) > 0:
                # The first page always exists on a working site. A 400 here
                # is a failed request, not an empty catalog to publish.
                raise ValueError("Ryuugames answered 400 for the first page")
            return 0
        rows, total, post_count = parse_posts(response)
        if not post_count and total >= page:
            # The site says this page exists but sent no posts. Treat it as a
            # failed request so the sweep is not completed with unread pages.
            raise ValueError(f"Ryuugames returned an empty page {page} of {total}")
        ctx.upsert("ryuu_posts", "post_id", rows)
        return total

    def incremental(self, ctx: SourceContext) -> None:
        since = ctx.state.get(self.name, "modified_since")
        if not isinstance(since, str):
            return
        started = ctx.now()
        page = 1
        while True:
            url = POSTS_URL.format(page=page, orderby="modified", order="asc")
            url += "&modified_after=" + quote(since)
            total = self._fetch(ctx, url, page=page)
            if page >= total:
                break
            ctx.checkpoint()
            page += 1
        ctx.state.put(self.name, "modified_since", started)
        _ = self.fill_featured_covers(ctx)

    def fill_featured_covers(
        self, ctx: SourceContext, batches: int = MEDIA_BATCHES_PER_CHECK
    ) -> int:
        """Look up featured images for posts without a body cover, at most
        `batches` requests of `MEDIA_BATCH` IDs. Returns how many covers were
        kept. A failed request stores nothing for its batch, so those posts
        are asked again later."""
        kept = 0
        for _ in range(batches):
            queue = ctx.catalog.ryuu_featured_queue(MEDIA_BATCH)
            if not queue:
                break
            by_media = {media_id for _, media_id in queue}
            owners = set(queue)
            ids = ",".join(str(media_id) for media_id in sorted(by_media))
            response = ctx.pacer.request(
                self.name, MEDIA_URL.format(ids=ids, count=len(by_media))
            )
            payload = response.json()
            if not isinstance(payload, list):
                raise ValueError("Ryuugames media response is not a list")
            urls: dict[int, str] = {}
            for item in cast(list[object], payload):
                media_id = (
                    cast(dict[str, object], item).get("id")
                    if isinstance(item, dict)
                    else None
                )
                if not isinstance(media_id, int) or media_id not in by_media:
                    continue
                owner = cast(dict[str, object], item).get("post")
                if type(owner) is not int or (owner, media_id) not in owners:
                    continue
                url = featured_media_url(cast(object, item), owner)
                if url is not None:
                    urls[owner] = url
            kept += ctx.catalog.set_ryuu_featured_covers(queue, urls, ctx.now())
            if len(urls) < len(queue):
                log.info(
                    "ryuugames: %d featured images were not usable",
                    len(queue) - len(urls),
                )
            ctx.checkpoint()
        return kept

    def sweep_due(self, ctx: SourceContext) -> bool:
        return periodic_sweep_due(ctx, self.name, SWEEP_INTERVAL)

    def sweep_step(self, ctx: SourceContext) -> bool:
        page = ctx.state.get(self.name, "sweep_page", 1)
        page = page if isinstance(page, int) and page > 0 else 1
        if page == 1:
            ctx.state.put(self.name, "sweep_modified_since", ctx.now())
        # Newest first: posts added mid-sweep shift entries later, never skip them.
        total = self._fetch(
            ctx,
            POSTS_URL.format(page=page, orderby="id", order="desc"),
            page=page,
        )
        if page >= total:
            return True
        ctx.state.put(self.name, "sweep_page", page + 1)
        ctx.checkpoint()
        return False

    def reset_sweep(self, ctx: SourceContext) -> None:
        ctx.state.put(self.name, "sweep_page", None)
        since = ctx.state.get(self.name, "sweep_modified_since")
        if (
            isinstance(since, str)
            and ctx.state.get(self.name, "modified_since") is None
        ):
            ctx.state.put(self.name, "modified_since", since)
