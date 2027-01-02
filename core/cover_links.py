# SPDX-License-Identifier: GPL-3.0-or-later
"""What the cover link of a game (`games.cover_image_path`) may hold.

Older versions of wLib stored any text there, so a stored value can still be a
path. New values are empty or a web link."""

from __future__ import annotations

from urllib.parse import urlsplit


def web_cover_link(value: object) -> str | None:
    """`value` as a cover link: "", or an address with a lower-case scheme.

    None for text that is no web link, such as a path."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return ""
    scheme, separator, rest = text.partition("://")
    scheme = scheme.lower()
    if not separator or scheme not in ("http", "https"):
        return None
    link = f"{scheme}://{rest}"
    try:
        host = urlsplit(link).hostname
    except ValueError:
        return None
    return link if host else None
