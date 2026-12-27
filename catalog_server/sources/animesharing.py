# SPDX-License-Identifier: GPL-3.0-or-later
"""Anime-Sharing: release threads of the "Hentai Games" forum (design D14).

Only the forum's list pages are read, never a thread page, so the builder
never sees a download link. A thread is kept only when its title holds a
DLsite code (RJ, VJ, BJ) or a FANZA code (`d 849347` or `d_849347`);
other threads (collections, lists, uploads without a code) are skipped.

From each title: the codes, the maker (the bracket after the date), the
date (`YYMMDD`), the version text and the clean title. The language comes
from the thread's prefix labels. No post text, image or link is stored.

Versions need an explicit marker: `(Ver1.4)`, `(Ver.1.3)`, `[v1.4 …]`,
`【Ver.1.2】` or an unbracketed `Ver1.2`/`Ver.1.2`. The marker text stays in
`version_text` and its number in `version`. A date or a bare number (`[261125]`,
`Survive3`, `…勝てない！2`) is never a version, and edition words (`製品版`,
`完全版`) are not either. Language words in the title (`[English ver.]`,
`JP/CN/KR/EN`, `英語版`) are kept apart in `title_languages`: the uploader's
prefix label stays `language`, and neither changes how threads are placed.

List preview images stay off. `parse_list_page` sees each thread's list
thumbnail and larger preview (deduplicated, by variant), but nothing is
stored unless `PREVIEW_QUALIFICATION` holds a record that passed the
documented check (docs/catalog.md, "Anime-Sharing preview qualification")
and every hop of a reference is on an approved host
(`core.catalog_format.PREVIEW_HOSTS`). Qualified references go to the
separate `listing_previews` table, never to `animesharing_threads`. No
preview image is ever requested by the builder.

The builder does not solve or get around a Cloudflare challenge: a challenge
page, 403 or 429 pauses the source for 6 hours. Any other 503 is an outage of
the site: the step fails and the next hourly check tries again.

The weekly sweep reads every list page (newest activity first). The fresh
lane reads pages until it reaches threads whose last post is older than its
last run. A thread missing from two complete sweeps is marked removed.
"""

import hashlib
import html
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import cast

from core.catalog_format import (
    PREVIEW_HOSTS,
    PREVIEW_VARIANT_PREVIEW,
    PREVIEW_VARIANT_THUMBNAIL,
    preview_url_allowed,
)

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
_IMG_SRC_RE = re.compile(r'<img\b[^>]*\bsrc="([^"]+)"', re.S)
# The list thumbnail and the tooltip preview of the thread's image.
_PREVIEW_VARIANT_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (PREVIEW_VARIANT_THUMBNAIL, re.compile(r"^https://[^/]+/_thumbnail/")),
    (PREVIEW_VARIANT_PREVIEW, re.compile(r"^https://[^/]+/_preview/")),
)

# --- Preview qualification ----------------------------------------------------

# The check needs a second look at the same sample this many days later.
PREVIEW_REPEAT_DAYS = 30
# Threads per age stratum, and the strata (age of the last post, in days).
PREVIEW_SAMPLE_PER_STRATUM = 10
PREVIEW_STRATA_DAYS: tuple[tuple[int, int | None], ...] = (
    (0, 30),
    (30, 365),
    (365, 3 * 365),
    (3 * 365, None),
)


@dataclass(frozen=True)
class PreviewQualification:
    """The recorded outcome of the documented preview check.

    `first_check` and `repeat_check` are the dates of the two looks at one
    age-stratified sample; the booleans are the reviewed results; `hosts` are
    the hosts every hop of an accepted reference may use. A record is a
    qualification only when every condition holds."""

    first_check: date
    repeat_check: date
    sample_size: int
    stable: bool
    cover_role: bool
    rights_reviewed: bool
    hosts: tuple[str, ...]

    def unmet(self) -> list[str]:
        """The conditions this record does not meet (empty when qualified)."""
        missing: list[str] = []
        if (self.repeat_check - self.first_check).days < PREVIEW_REPEAT_DAYS:
            missing.append(f"no repeat check {PREVIEW_REPEAT_DAYS} days later")
        if self.sample_size < PREVIEW_SAMPLE_PER_STRATUM * len(PREVIEW_STRATA_DAYS):
            missing.append("sample too small")
        if not self.stable:
            missing.append("references not stable")
        if not self.cover_role:
            missing.append("images not consistently the cover")
        if not self.rights_reviewed:
            missing.append("use not reviewed")
        if not self.hosts:
            missing.append("no approved host")
        return missing


# No record yet: the 2026-12-10 look found signed proxy URLs (`hash=`) whose
# final hop is a third-party image host, and no repeat check exists, so
# preview collection stays off. See docs/catalog.md.
PREVIEW_QUALIFICATION: PreviewQualification | None = None


def preview_hosts(qualification: PreviewQualification | None) -> tuple[str, ...]:
    """The hosts previews may use under `qualification`: none unless the record
    is qualified, and only hosts the app also approves (`PREVIEW_HOSTS`)."""
    if qualification is None or qualification.unmet():
        return ()
    approved = PREVIEW_HOSTS.get(SITE, ())
    return tuple(host for host in qualification.hosts if host in approved)


def _thread_previews(block: str) -> list[dict[str, str]]:
    """The list thumbnail and preview of one thread block: one entry per
    variant (the first image of each), duplicates in the markup dropped."""
    found: dict[str, str] = {}
    for raw in cast(list[str], _IMG_SRC_RE.findall(block)):
        url = html.unescape(raw)
        for variant, pattern in _PREVIEW_VARIANT_RES:
            if pattern.match(url) and variant not in found:
                found[variant] = url
    return [{"variant": variant, "url": url} for variant, url in found.items()]


def preview_rows(
    threads: Iterable[Mapping[str, object]],
    stored: Iterable[int],
    hosts: tuple[str, ...],
) -> list[dict[str, object]]:
    """Preview references of stored threads that pass `preview_url_allowed`
    with `hosts`: (thread ID, variant, URL). Nothing without hosts."""
    if not hosts:
        return []
    kept = set(stored)
    rows: list[dict[str, object]] = []
    seen: set[tuple[int, str]] = set()
    for thread in threads:
        thread_id = thread.get("thread_id")
        previews = thread.get("previews")
        if not isinstance(thread_id, int) or thread_id not in kept:
            continue
        if not isinstance(previews, list):
            continue
        for item in cast(list[object], previews):
            if not isinstance(item, dict):
                continue
            entry = cast(dict[str, object], item)
            variant, url = entry.get("variant"), entry.get("url")
            if not isinstance(variant, str) or not isinstance(url, str):
                continue
            if (thread_id, variant) in seen:
                continue
            if preview_url_allowed(SITE, url, hosts):
                seen.add((thread_id, variant))
                rows.append({"id": str(thread_id), "variant": variant, "url": url})
    return rows


def _age_days(last_post_at: object, now: datetime) -> int | None:
    if not isinstance(last_post_at, str):
        return None
    try:
        when = datetime.strptime(last_post_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return max(0, (now - when).days)


def preview_sample(
    threads: Iterable[Mapping[str, object]],
    now: datetime,
    *,
    seed: str = "",
    per_stratum: int = PREVIEW_SAMPLE_PER_STRATUM,
) -> list[int]:
    """A reproducible age-stratified sample of thread IDs: per stratum of
    last-post age (`PREVIEW_STRATA_DAYS`), the `per_stratum` threads with the
    lowest SHA-256 of `seed:thread_id`. The same input, seed and `now` give
    the same sample."""
    strata: list[list[int]] = [[] for _ in PREVIEW_STRATA_DAYS]
    for thread in threads:
        thread_id = thread.get("thread_id")
        age = _age_days(thread.get("last_post_at"), now)
        if not isinstance(thread_id, int) or age is None or thread.get("sticky"):
            continue
        for index, (low, high) in enumerate(PREVIEW_STRATA_DAYS):
            if age >= low and (high is None or age < high):
                strata[index].append(thread_id)
                break

    def rank(thread_id: int) -> str:
        return hashlib.sha256(f"{seed}:{thread_id}".encode()).hexdigest()

    sample: list[int] = []
    for members in strata:
        sample.extend(sorted(set(members), key=rank)[:per_stratum])
    return sample


def compare_preview_checks(
    sample: Sequence[int],
    first: Mapping[int, Sequence[Mapping[str, str]]],
    second: Mapping[int, Sequence[Mapping[str, str]]],
    hosts: tuple[str, ...],
) -> dict[str, object]:
    """The offline report of two looks at one sample: how many threads had
    the same references both times (`stable`), had both variants (`paired`),
    and had a reference refused by `preview_url_allowed` (`refused`, with the
    thread IDs). Cover role and rights are reviewed by a person."""
    stable = paired = 0
    refused: list[int] = []
    for thread_id in sample:
        before = {item["variant"]: item["url"] for item in first.get(thread_id, ())}
        after = {item["variant"]: item["url"] for item in second.get(thread_id, ())}
        if before and before == after:
            stable += 1
        if {PREVIEW_VARIANT_PREVIEW, PREVIEW_VARIANT_THUMBNAIL} <= set(after):
            paired += 1
        urls = [*before.values(), *after.values()]
        if any(not preview_url_allowed(SITE, url, hosts) for url in urls):
            refused.append(thread_id)
    return {
        "sampled": len(sample),
        "stable": stable,
        "paired": paired,
        "refused": len(refused),
        "refused_ids": refused,
    }


_DLSITE_RE = re.compile(r"(?<![A-Za-z0-9])((?:RJ|VJ|BJ)\d{6,8})(?![0-9])")
_FANZA_RE = re.compile(r"(?<![A-Za-z0-9])d[ _](\d{5,8})(?![0-9])")
_DATE = r"\[(\d{6})\]"
_LEAD_RE = re.compile(rf"^[^\[]*?(?={_DATE})")
_DATES_RE = re.compile(rf"^(?:\s*{_DATE})+")
_BRACKET_RE = re.compile(r"^\s*\[([^\[\]]+)\]")
_VERSION_RE = re.compile(
    r"\(\s*(ver\.?\s*[0-9][^()]*?)\s*\)"
    + r"|\[\s*(v(?:er)?\.?\s*[0-9][^\[\]]*?)\s*\]"
    + r"|【\s*(ver\.?\s*[0-9][^【】]*?)\s*】"
    + r"|(?<![A-Za-z0-9])(ver\.?\s?[0-9]+(?:\.[0-9]+)*[a-z]?)(?![\w.])",
    re.I,
)
_VERSION_NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)*[a-z]?", re.I)
# Language words in a title, apart from the uploader's prefix label.
_TITLE_LANGUAGE_CODES = {
    "JP": "Japanese",
    "JPN": "Japanese",
    "EN": "English",
    "ENG": "English",
    "CN": "Chinese",
    "CHN": "Chinese",
    "TW": "Chinese",
    "KR": "Korean",
    "KOR": "Korean",
}
_CODE_LIST_RE = re.compile(
    r"(?<![A-Za-z])((?:JPN?|ENG?|CHN|CN|TW|KR|KOR)(?:\s*/\s*(?:JPN?|ENG?|CHN|CN|TW|KR|KOR))+)(?![A-Za-z])"
)
_LANGUAGE_WORD_RE = re.compile(
    r"[\[(【]\s*(english|japanese|chinese|korean)(?:\s+(?:ver(?:sion)?\.?|edition|translation))?\s*[\])】]",
    re.I,
)
_CJK_LANGUAGE_WORDS = (
    ("英語", "English"),
    ("日本語", "Japanese"),
    ("中文", "Chinese"),
    ("中国語", "Chinese"),
    ("韓国語", "Korean"),
    ("한국어", "Korean"),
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


def title_languages(raw: str) -> list[str]:
    """Languages a title names (`[English ver.]`, `JP/CN/KR/EN`, `英語版`),
    in title order, each once."""
    found: list[tuple[int, str]] = []
    for match in _CODE_LIST_RE.finditer(raw):
        offset = match.start()
        for code in re.split(r"\s*/\s*", match.group(1)):
            found.append((offset, _TITLE_LANGUAGE_CODES[code]))
            offset += 1
    for match in _LANGUAGE_WORD_RE.finditer(raw):
        found.append((match.start(), match.group(1).capitalize()))
    for word, name in _CJK_LANGUAGE_WORDS:
        index = raw.find(word)
        if index >= 0:
            found.append((index, name))
    return list(dict.fromkeys(name for _offset, name in sorted(found)))


def version_number(text: str | None) -> str | None:
    """`Ver.1.3` → `1.3`; `v1.4 JP/CN/KR/EN` → `1.4`."""
    match = _VERSION_NUMBER_RE.search(text or "")
    return match.group(0) if match else None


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
        if _VERSION_RE.fullmatch(bracket.group(0).strip()):
            break
        if maker is None and dates:
            maker = html.unescape(inner)
            rest = rest[bracket.end() :]
        break
    version: str | None = None
    found = _VERSION_RE.search(rest)
    if found:
        version = next(group for group in found.groups() if group).strip()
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
        "version": version_number(version),
        "title_languages": title_languages(raw),
    }


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", fragment)).split())


def is_challenge(response: Response) -> bool:
    """A Cloudflare challenge or a refusal (not the `challenge-platform`
    script that normal pages carry). A plain 503 is an outage, not a refusal."""
    if response.status in (403, 429) or response.header("cf-mitigated") == "challenge":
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
                "previews": _thread_previews(block),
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

    def __init__(
        self, qualification: PreviewQualification | None = PREVIEW_QUALIFICATION
    ) -> None:
        self.preview_hosts: tuple[str, ...] = preview_hosts(qualification)

    def _page(self, ctx: SourceContext, page: int) -> list[dict[str, object]]:
        response = ctx.pacer.request(SITE, page_url(page), is_rate_limited=is_challenge)
        threads = parse_list_page(response.text())
        if not threads:
            raise ValueError(f"Anime-Sharing list page {page} has no threads")
        rows = thread_rows(threads)
        ctx.upsert("animesharing_threads", "thread_id", rows)
        if self.preview_hosts:
            stored = [cast(int, row["thread_id"]) for row in rows]
            ctx.rows += ctx.catalog.replace_listing_previews(
                SITE,
                [str(thread_id) for thread_id in stored],
                preview_rows(threads, stored, self.preview_hosts),
                ctx.now(),
            )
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
