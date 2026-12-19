# SPDX-License-Identifier: GPL-3.0-or-later
"""The short description (`intro_s`) of DLsite works, from each work's `product.json`.

One request per work, on its own pacer key (`dlsite_details`), apart from the
DLsite listing. The fresh check reads every work first seen in the last days;
background steps then read the backlog one work at a time, newest release
first. Only works whose game group has no F95, LC, VNDB or Ryuugames entry
are read: those sources already give the game an overview.

The legacy description is stored as plain text, and only when it is
English: most descriptions are Japanese, which is no use to wLib's users.
Other text is kept with its language in the builder's state
(`provider_texts`), out of the published core. A read work is not read
again, also when it had no description. A failed read stores nothing, so
the work stays in the queue; it is skipped for a day, so a work that always
fails does not hold up the works behind it.

The same read keeps the work's detail evidence (credited roles, platforms,
editions, listing and file dates, file facts) and its sample image
references (staged for the optional gallery package). A separate, resumable
enrichment queue reads placed works that the description queue skips or
read before details were kept. It shares the `dlsite_details` budget and
the background lane: the two queues take turns, the fresh check always goes
first, and no extra allowance exists for images or languages.
"""

import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from html import unescape
from typing import cast

from core.catalog_format import (
    GALLERY_ROLE_SCREENSHOT,
    MAX_GALLERY_IMAGES,
    gallery_url_allowed,
)

from ..net import HttpStatusError
from ..store import QUEUE_BACKFILL, QUEUE_CHANGED
from .base import SourceContext, cap_description
from .dlsite import JAPANESE_RE, PRODUCT_JSON_URL, language_names, option_codes

QUEUE_CHUNK = 50
# product.json answers the same for any site folder; the work URL gives one.
DEFAULT_SITE = "maniax"
# kv row: product ID -> time of its last failed read. Such a work is skipped
# until `RETRY_FAILED_AFTER` has passed.
FAILED_KEY = "failed_reads"
RETRY_FAILED_AFTER = timedelta(days=1)
# kv row: which background queue had the last turn ("ordinary" or "enrichment").
TURN_KEY = "background_turn"
PROVIDER = "dlsite"
_KANA_RE = re.compile(r"[぀-ヿｦ-ﾟ]")
_HAN_RE = re.compile(r"[㐀-鿿]")
_ROLE_RE = re.compile(r"^([a-z]{2,20})_by$")
_PLATFORM_RE = re.compile(r"^[a-z0-9_]{2,20}$")
_DATE_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}:\d{2})?$")
_EDITION_ID_RE = re.compile(r"^(?:RJ|VJ|BJ|RE)\d{6,8}$")
MAX_CREDITS_PER_ROLE = 20
MAX_EDITIONS = 20

_SITE_RE = re.compile(r"^https?://www\.dlsite\.com/(\w+)/")
_BREAK_RE = re.compile(
    r"<br\s*/?>|</?(?:p|div|li|ul|ol|dl|dt|dd|blockquote|table|tr|h[1-6])\b[^>]*>",
    re.I,
)
_TAG_RE = re.compile(r"<[^>]*>")
_LATIN_RE = re.compile(r"[A-Za-z]")
# Korean (Hangul) descriptions also have Latin letters, such as "RPG".
_HANGUL_RE = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def clean_description(raw: str) -> str:
    """`intro_s` as plain text: line breaks kept, tags removed, entities
    unescaped, at most one blank line in a row, cut to the shared length."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = _BREAK_RE.sub("\n", text)
    text = unescape(_TAG_RE.sub("", text)).replace("\xa0", " ")
    lines = [line.strip() for line in text.split("\n")]
    return cap_description(_BLANK_LINES_RE.sub("\n\n", "\n".join(lines)))


def is_english(text: str) -> bool:
    """No kana, kanji, half-width katakana or Hangul, and at least one Latin letter."""
    return (
        JAPANESE_RE.search(text) is None
        and _HANGUL_RE.search(text) is None
        and _LATIN_RE.search(text) is not None
    )


def _parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def parse_description(payload: object, product_id: str) -> str | None:
    """The stored description from a product.json answer: the cleaned English
    `intro_s`, or None for an empty, missing or non-English one.

    An empty list (DLsite has no such work) counts as an empty description.
    Any other shape is a failed read and raises ValueError."""
    if not isinstance(payload, list):
        raise ValueError(f"DLsite product.json for {product_id} is not a list")
    items = cast(list[object], payload)
    if not items:
        return None
    work = items[0]
    if not isinstance(work, dict):
        raise ValueError(f"DLsite product.json for {product_id} has no work")
    fields = cast(dict[str, object], work)
    workno = fields.get("workno") or fields.get("product_id")
    if workno is not None and str(workno) != product_id:
        raise ValueError(f"DLsite product.json for {product_id} answered {workno}")
    raw = fields.get("intro_s")
    if not isinstance(raw, str):
        return None
    text = clean_description(raw)
    return text if text and is_english(text) else None


def text_language(text: str) -> str:
    """'en' for text the legacy column keeps, 'ja' with kana, 'ko' with
    Hangul, else 'und': kanji alone can be Japanese or Chinese."""
    if is_english(text):
        return "en"
    if _KANA_RE.search(text):
        return "ja"
    if _HANGUL_RE.search(text):
        return "ko"
    return "und"


def _date_time(value: object) -> str | None:
    text = str(value or "").strip()
    if not _DATE_TIME_RE.fullmatch(text):
        return None
    try:
        _ = datetime.fromisoformat(text)
    except ValueError:
        return None
    return text


def _dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [
        cast(dict[str, object], item)
        for item in cast(list[object], value)
        if isinstance(item, dict)
    ]


def _creators(raw: object) -> dict[str, list[str]] | None:
    """`creaters` ({"voice_by": [{"name": ...}]}) as {"voice": [names]}."""
    if not isinstance(raw, dict):
        return None
    credits: dict[str, list[str]] = {}
    for key, entries in cast(dict[object, object], raw).items():
        match = _ROLE_RE.fullmatch(str(key))
        if not match:
            continue
        names = list(
            dict.fromkeys(
                name
                for entry in _dicts(entries)
                if (name := unescape(str(entry.get("name") or "")).strip())
            )
        )[:MAX_CREDITS_PER_ROLE]
        if names:
            credits[match.group(1)] = names
    return credits


def _platforms(raw: object) -> list[str] | None:
    if not isinstance(raw, list):
        return None
    return list(
        dict.fromkeys(
            name
            for item in cast(list[object], raw)
            if _PLATFORM_RE.fullmatch(name := str(item).strip().lower())
        )
    )


def _editions(raw: object) -> list[dict[str, object]] | None:
    """The product numbers of one edition group, in DLsite's order. Each
    stays its own work: an edition is never a purchase of another."""
    if not isinstance(raw, list):
        return None
    editions: list[dict[str, object]] = []
    for entry in _dicts(cast(object, raw)):
        workno = str(entry.get("workno") or "").strip().upper()
        if not _EDITION_ID_RE.fullmatch(workno):
            continue
        order = entry.get("display_order")
        editions.append(
            {
                "product_id": workno,
                "label": unescape(str(entry.get("label") or "")).strip() or None,
                "languages": language_names(option_codes(entry.get("lang"))),
                "order": order
                if isinstance(order, int) and not isinstance(order, bool)
                else None,
            }
        )
    return editions[:MAX_EDITIONS]


def _file_date(fields: Mapping[str, object]) -> str | None:
    """The content file's own date: `file_date`, else the newest content
    file's `update_date`. `update_date` of the work is a listing edit."""
    stated = _date_time(fields.get("file_date"))
    if stated:
        return stated
    dates = [
        date
        for entry in _dicts(fields.get("contents"))
        if (date := _date_time(entry.get("update_date")))
    ]
    return max(dates) if dates else None


def _samples(raw: object, product_id: str) -> list[tuple[str, str]]:
    """Sample image references in DLsite's order, as the answer gives them
    (`url`), on DLsite's image host only. No URL is built from a pattern."""
    found: list[tuple[str, str]] = []
    for entry in _dicts(raw):
        if (
            entry.get("workno", product_id) != product_id
            or entry.get("type", "image_sample") != "image_sample"
        ):
            continue
        url = str(entry.get("url") or "").strip()
        if url.startswith("//"):
            url = "https:" + url
        if any(url == kept for _role, kept in found) or not gallery_url_allowed(
            PROVIDER, url
        ):
            continue
        found.append((GALLERY_ROLE_SCREENSHOT, url))
        if len(found) >= MAX_GALLERY_IMAGES:
            break
    return found


def parse_details(payload: object, product_id: str) -> dict[str, object]:
    """Everything one product.json answer gives: `description` (the legacy
    English text, else None), `text` and `description_language` (the cleaned
    text in any language), detail evidence and `samples`.

    A key the answer lacks is left out (None). An empty list (no such work)
    gives an empty read. Any other shape raises ValueError like
    `parse_description`."""
    description = parse_description(payload, product_id)
    items = cast(list[object], payload)
    if not items:
        return {"description": None, "samples": []}
    fields = cast(dict[str, object], items[0])
    raw = fields.get("intro_s")
    text = clean_description(raw) if isinstance(raw, str) else ""
    file_size = fields.get("contents_file_size")
    if not isinstance(file_size, int) or isinstance(file_size, bool):
        file_size = None
    file_type = str(fields.get("file_type") or "").strip().upper()
    return {
        "description": description,
        "text": text or None,
        "description_language": text_language(text) if text else None,
        "creators": _creators(fields.get("creaters")),
        "platforms": _platforms(fields.get("platform")),
        "editions": _editions(fields.get("editions")),
        "listing_updated_at": _date_time(fields.get("update_date")),
        "file_date": _file_date(fields),
        "file_type": file_type if re.fullmatch(r"[A-Z0-9_]{2,12}", file_type) else None,
        "file_size": file_size if file_size and file_size > 0 else None,
        "samples": _samples(fields.get("image_samples"), product_id),
    }


def product_json_url(product_id: str, work_url: str) -> str:
    match = _SITE_RE.match(work_url)
    site = match.group(1) if match else DEFAULT_SITE
    return PRODUCT_JSON_URL.format(site=site, product_id=product_id)


class DlsiteDetailsSource:
    """Fills `dlsite_works.description` with its own pacer budget (`dlsite_details`)."""

    name: str = "dlsite_details"

    def _failures(self, ctx: SourceContext) -> dict[str, str]:
        """Works whose last read failed less than `RETRY_FAILED_AFTER` ago."""
        raw = ctx.state.get(self.name, FAILED_KEY, {})
        if not isinstance(raw, dict):
            return {}
        now = _parse_time(ctx.now())
        return {
            str(product_id): str(at)
            for product_id, at in cast(dict[object, object], raw).items()
            if now - _parse_time(str(at)) < RETRY_FAILED_AFTER
        }

    def _queue(
        self, ctx: SourceContext, kind: str, limit: int
    ) -> list[tuple[str, str]]:
        skip = self._failures(ctx)
        queue = ctx.catalog.dlsite_details_queue(kind, limit + len(skip), now=ctx.now())
        return [row for row in queue if row[0] not in skip][:limit]

    def _read(self, ctx: SourceContext, product_id: str, work_url: str) -> None:
        try:
            response = ctx.pacer.request(
                self.name, product_json_url(product_id, work_url)
            )
            details = parse_details(response.json(), product_id)
        except (HttpStatusError, ConnectionError, ValueError):
            ctx.state.put(
                self.name, FAILED_KEY, self._failures(ctx) | {product_id: ctx.now()}
            )
            raise
        now = ctx.now()
        text = details.get("text")
        language = details.get("description_language")
        if isinstance(text, str) and isinstance(language, str) and language != "en":
            ctx.state.put_provider_text(PROVIDER, product_id, language, text, now)
        samples = cast(list[tuple[str, str]], details.get("samples") or [])
        # The read time is the revision: the core keeps it as
        # `details_checked_at`, so a reader can tell the samples still match.
        ctx.state.put_provider_gallery(PROVIDER, product_id, now, samples, now)
        # Only mark the work complete after staging succeeds. Interrupted
        # writes stay eligible for retry, and stale revisions cannot publish.
        ctx.rows += ctx.catalog.set_dlsite_details(product_id, details, now)
        failures = self._failures(ctx)
        if product_id in failures:
            del failures[product_id]
            ctx.state.put(self.name, FAILED_KEY, failures)

    def _enrichment_queue(
        self, ctx: SourceContext, limit: int
    ) -> list[tuple[str, str]]:
        skip = self._failures(ctx)
        queue = ctx.catalog.dlsite_enrichment_queue(limit + len(skip))
        return [row for row in queue if row[0] not in skip][:limit]

    def incremental(self, ctx: SourceContext) -> None:
        """Read every new work that was not read yet."""
        while queue := self._queue(ctx, QUEUE_CHANGED, QUEUE_CHUNK):
            for product_id, work_url in queue:
                self._read(ctx, product_id, work_url)
                ctx.checkpoint()

    def backfill_due(self, ctx: SourceContext) -> bool:
        return bool(
            self._queue(ctx, QUEUE_BACKFILL, 1) or self._enrichment_queue(ctx, 1)
        )

    def backfill_step(self, ctx: SourceContext) -> bool:
        """Read one background work; True when both queues are empty.

        The description backlog and the enrichment queue take turns, so
        neither waits for the other to drain. Both count against the same
        `dlsite_details` background cap, and each turn is stored, so a
        restart goes on with the queue whose turn it is."""
        ordinary = self._queue(ctx, QUEUE_BACKFILL, 1)
        enrichment = self._enrichment_queue(ctx, 1)
        if not ordinary and not enrichment:
            return True
        last = ctx.state.get(self.name, TURN_KEY)
        use_enrichment = bool(enrichment) and (not ordinary or last != "enrichment")
        product_id, work_url = (enrichment if use_enrichment else ordinary)[0]
        ctx.state.put(
            self.name, TURN_KEY, "enrichment" if use_enrichment else "ordinary"
        )
        self._read(ctx, product_id, work_url)
        return False

    def sweep_due(self, ctx: SourceContext) -> bool:
        del ctx
        return False

    def sweep_step(self, ctx: SourceContext) -> bool:
        del ctx
        return True

    def reset_sweep(self, ctx: SourceContext) -> None:
        del ctx
