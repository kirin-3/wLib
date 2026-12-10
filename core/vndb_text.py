# SPDX-License-Identifier: GPL-3.0-or-later
"""VNDB text rules shared by the catalog builder and the app.

`catalog_server/sources/vndb.py` and `core/vndb.py` both use these, so live
VNDB values look the same as catalog values. Like `core/catalog_format.py`
this module imports no other app code.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

# Tags at or above this score, without spoilers, without the "lie" flag and
# not technical, are kept by ID for the tag map.
MIN_TAG_ID_RATING = 2.0
# The catalog's description length (`catalog_server/config.py`).
DESCRIPTION_MAX_CHARS = 1500

_DESCRIPTION_MARKUP = re.compile(
    r"\[(/?)(spoiler|url|quote|code|raw|b|i|u|s)(?:=[^\]\r\n]*)?\]|</?[a-z][^<>]*>",
    re.IGNORECASE,
)
# Removed spoilers and codes can leave doubled spaces and empty paragraphs.
_SPACE_RUN_RE = re.compile(r"[ \t]{2,}")
_LINE_EDGE_RE = re.compile(r"[ \t]*\n[ \t]*")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_TAG_ID_RE = re.compile(r"g[0-9]+")


def cap_text(text: str, limit: int = DESCRIPTION_MAX_CHARS) -> str:
    """Cut `text` to `limit` characters, before the last whole word when a cut splits one."""
    text = text.strip()
    if len(text) <= limit:
        return text
    prefix = text[:limit]
    if not (text[limit].isspace() or prefix[-1].isspace()):
        words = prefix.rsplit(maxsplit=1)
        if len(words) == 2:
            prefix = words[0]
    return prefix.rstrip()


def clean_vndb_description(
    value: object, limit: int = DESCRIPTION_MAX_CHARS
) -> str | None:
    """Remove formatting and spoiler contents while preserving paragraph breaks."""
    if not isinstance(value, str):
        return None
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    parts: list[str] = []
    cursor = 0
    spoiler_depth = 0
    for match in _DESCRIPTION_MARKUP.finditer(text):
        if spoiler_depth == 0:
            parts.append(text[cursor : match.start()])
        if (match.group(2) or "").lower() == "spoiler":
            spoiler_depth = (
                max(0, spoiler_depth - 1) if match.group(1) else spoiler_depth + 1
            )
        cursor = match.end()
    if spoiler_depth == 0:
        parts.append(text[cursor:])
    description = _SPACE_RUN_RE.sub(" ", "".join(parts))
    description = _BLANK_LINES_RE.sub("\n\n", _LINE_EDGE_RE.sub("\n", description))
    return cap_text(description, limit) or None


def vndb_tag_ids(tags: Sequence[Mapping[str, object]]) -> list[str]:
    """IDs of the tags that clearly apply, highest level first, then by ID."""
    kept: list[tuple[float, int, str]] = []
    for tag in tags:
        rating = tag.get("rating")
        tag_id = tag.get("id")
        if (
            isinstance(rating, (int, float))
            and rating >= MIN_TAG_ID_RATING
            and tag.get("spoiler") == 0
            and tag.get("lie") is not True
            and tag.get("category") != "tech"
            and isinstance(tag_id, str)
            and _TAG_ID_RE.fullmatch(tag_id)
        ):
            kept.append((-float(rating), int(tag_id[1:]), tag_id))
    return [tag_id for *_, tag_id in sorted(kept)]
