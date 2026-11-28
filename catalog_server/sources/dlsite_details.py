# SPDX-License-Identifier: GPL-3.0-or-later
"""The short description (`intro_s`) of DLsite works, from each work's `product.json`.

One request per work, on its own pacer key (`dlsite_details`), apart from the
DLsite listing. The fresh check reads every work first seen in the last days;
background steps then read the backlog one work at a time, newest release
first. Only works whose game group has no F95, LC, VNDB or Ryuugames entry
are read: those sources already give the game an overview.

The text is stored as plain text, and only when it is English: most
descriptions are Japanese, which is no use to wLib's users. A read work is
not read again, also when it had no description. A failed read stores
nothing, so the work stays in the queue; it is skipped for a day, so a
work that always fails does not hold up the works behind it.
"""

import re
from datetime import datetime, timedelta
from html import unescape
from typing import cast

from ..net import HttpStatusError
from ..store import QUEUE_BACKFILL, QUEUE_CHANGED
from .base import SourceContext, cap_description
from .dlsite import JAPANESE_RE, PRODUCT_JSON_URL

QUEUE_CHUNK = 50
# product.json answers the same for any site folder; the work URL gives one.
DEFAULT_SITE = "maniax"
# kv row: product ID -> time of its last failed read. Such a work is skipped
# until `RETRY_FAILED_AFTER` has passed.
FAILED_KEY = "failed_reads"
RETRY_FAILED_AFTER = timedelta(days=1)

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
            description = parse_description(response.json(), product_id)
        except (HttpStatusError, ConnectionError, ValueError):
            ctx.state.put(
                self.name, FAILED_KEY, self._failures(ctx) | {product_id: ctx.now()}
            )
            raise
        ctx.rows += ctx.catalog.set_dlsite_description(
            product_id, description, ctx.now()
        )
        failures = self._failures(ctx)
        if product_id in failures:
            del failures[product_id]
            ctx.state.put(self.name, FAILED_KEY, failures)

    def incremental(self, ctx: SourceContext) -> None:
        """Read every new work that was not read yet."""
        while queue := self._queue(ctx, QUEUE_CHANGED, QUEUE_CHUNK):
            for product_id, work_url in queue:
                self._read(ctx, product_id, work_url)
                ctx.checkpoint()

    def backfill_due(self, ctx: SourceContext) -> bool:
        return bool(self._queue(ctx, QUEUE_BACKFILL, 1))

    def backfill_step(self, ctx: SourceContext) -> bool:
        """Read the newest backlog work; True when the backlog is empty."""
        queue = self._queue(ctx, QUEUE_BACKFILL, 1)
        if not queue:
            return True
        product_id, work_url = queue[0]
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
